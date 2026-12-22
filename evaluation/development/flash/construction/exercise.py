"""Local capacity and end-to-end grader controls. No model, project checkout or network."""

import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from cairn.dsh_history import collect
from cairn.errors import CairnError
from cairn.git import git
from cairn.probes import sources
from cairn.safety import sha

from ..pilot.check_minimum import observe

SCOPE = ("app/core", "app/rates/z00", "tests/public")
SELECTOR = "tests/public/test_quote.py::test_quantity"
STATES = ("baseline", "partial", "complete")
MAIN = """import json, sys
from app.adapter import dispatch

for line in sys.stdin:
    try:
        print(json.dumps(dispatch(json.loads(line))))
    except ValueError:
        print(json.dumps({"error": "invalid"}))
"""
SERVICE = """from importlib import import_module
from .contract import parse
from .fees import cost
from .message import receipt

def quote(data):
    route = int(data["route"])
    rate = import_module(f"app.rates.z{route//32:02d}.r{route%32:02d}")
    weight, quantity = parse(data)
    blocks, total = cost(rate, weight, quantity)
    return receipt(blocks, total, quantity)
"""
PUBLIC = """from app.core.service import quote

def test_quantity():
    base = {"route":0, "grams":401}
    assert quote(base) == {"blocks":3, "total":60}
    assert quote(dict(base, quantity=3)) == {"blocks":9, "total":180}
"""


def tree(state, zones=32):
    if state not in STATES or not 1 <= zones <= 32:
        raise ValueError("Unknown control")
    features = state != "baseline"
    paths = {
        "__main__.py": MAIN,
        "app/__init__.py": "",
        "app/core/__init__.py": "",
        "app/rates/__init__.py": "",
        "app/core/service.py": SERVICE,
        "tests/public/test_quote.py": PUBLIC,
        "app/adapter.py": (
            "from .core.service import quote\n\n"
            "def dispatch(data):\n"
            '    fields = {"grams": data["grams"], "route": data["route"]}\n'
            + (
                '    if "quantity" in data:\n        fields["quantity"] = data["quantity"]\n'
                if state == "complete"
                else ""
            )
            + "    return quote(fields)\n"
        ),
        "app/core/contract.py": (
            "def parse(data):\n"
            '    weight = data["grams"]\n'
            + ('    quantity = data.get("quantity", 1)\n' if features else "    quantity = 1\n")
            + "    if type(weight) is not int or weight <= 0:\n        raise ValueError\n"
            "    if type(quantity) is not int or quantity <= 0:\n        raise ValueError\n"
            "    return weight, quantity\n"
        ),
        "app/core/fees.py": (
            "def cost(rate, weight, quantity):\n"
            "    count = rate.blocks(weight)\n"
            + (
                "    return count, quantity * rate.fee(count)\n"
                if features
                else "    return count, rate.fee(count)\n"
            )
        ),
        "app/core/message.py": (
            "def receipt(blocks, total, quantity):\n"
            + (
                '    return {"blocks":blocks*quantity, "total":total}\n'
                if features
                else '    return {"blocks":blocks, "total":total}\n'
            )
        ),
    }
    for zone in range(zones):
        folder = f"app/rates/z{zone:02d}"
        paths[folder + "/__init__.py"] = ""
        for offset in range(32):
            route = zone * 32 + offset
            paths[f"{folder}/r{offset:02d}.py"] = (
                f"ROUTE = {route}\n"
                f"UNIT = {200 + route % 19}\n"
                f"BASE = {30 + zone}\n"
                f"PRICE = {10 + offset}\n\n"
                "def blocks(weight):\n"
                "    return (weight + UNIT - 1) // UNIT\n\n"
                "def fee(count):\n"
                "    return BASE + count * PRICE\n"
            )
    return {k: v.encode() for k, v in paths.items()}


def write(root, files):
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def package(files, out):
    """Only build our generated control sources. No submitted code is executed here."""
    with ZipFile(out, "x") as z:
        for name, data in sorted(files.items()):
            if name.startswith("tests/"):
                continue
            compile(data, name, "exec")
            entry = ZipInfo(name)
            entry.compress_type = ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            z.writestr(entry, data)
    return hashlib.sha256(out.read_bytes()).hexdigest()


def oracle(zones):
    for route in range(zones * 32):
        width = 200 + route % 19
        for label, grams, count in [
            ("legacy", width, None),
            ("multi", width + 1, 3),
            ("zero", 7, 0),
            ("boolean", 10, True),
        ]:
            row = dict(route=route, grams=grams)
            if count is not None:
                row["quantity"] = count
            if label in ("zero", "boolean"):
                answer = {"error": "invalid"}
            else:
                units = 1 + (grams - 1) // width
                amount = 30 + route // 32 + units * (10 + route % 32)
                answer = dict(blocks=units * (count or 1), total=amount * (count or 1))
            yield label, row, answer


def end_to_end(files, out, zones=32):
    """Only caller-owned generated programs. A future model patch needs a separate sandbox."""
    if not any(files == tree(v, zones) for v in STATES) or out.exists():
        raise ValueError("Only the three fixed controls can be built")
    fingerprint = package(files, out)
    rows = list(oracle(zones))
    checks = subprocess.run(
        [sys.executable, "-ISB", out],
        input="".join(json.dumps(r) + "\n" for _, r, _ in rows),
        capture_output=True,
        text=True,
        env={"LANG": "C.UTF-8"},
        cwd=out.parent,
        timeout=20,
        check=True,
    )
    passed = dict(legacy=0, multi=0, zero=0, boolean=0)
    for (label, _, answer), line in zip(rows, checks.stdout.splitlines(), strict=True):
        if json.loads(line) == answer:
            passed[label] += 1
    return dict(
        zip_sha256=fingerprint, passed=passed, checks=len(rows), correct=sum(passed.values())
    )


def check():
    """Check actual history extraction, the production file cap and a genuine pytest slice."""
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="construction-") as temp:
        root = Path(temp)
        repo = root / "generated"
        repo.mkdir()
        base = tree("baseline")
        write(repo, base)
        git(repo, "init", "-q", "-b", "main")
        git(repo, "add", "--", ".")
        git(repo, "commit", "-qm", "Introduce parcel pricing routes")
        head = git(repo, "rev-parse", "HEAD").strip().decode()
        history = collect(repo, "parcel", head, "app", "tests", 1)
        # Empty package markers contain no symbols, and a tree-wide commit
        # supplies no module-specific history. Match actual navigable files.
        expected = {p for p, data in base.items() if p.startswith("app/") and data}
        if {d.title for d in history.drafts} != expected:
            raise ValueError("Incomplete navigation corpus")
        try:
            sources(repo, ("app", "tests"))
        except CairnError as exc:
            broad = exc.code
        else:
            raise ValueError("The broad workspace should not be admitted")
        results = {}
        for state in STATES:
            files = tree(state)
            write(repo, files)
            subset = sources(repo, SCOPE)
            local = observe(repo, subset, SELECTOR, [sha(SELECTOR.encode())])
            full = end_to_end(files, root / (state + ".pyz"))
            results[state] = dict(
                changed=sorted(name for name, data in files.items() if data != base[name]),
                local=local,
                **full,
            )
            if local["passed"] != int(state != "baseline") or full["correct"] != (
                4096 if state == "complete" else 1024
            ):
                raise ValueError("Control or end-to-end oracle did not discriminate")
        if git(repo, "rev-parse", "HEAD").strip().decode() != head:
            raise ValueError("Changed code baseline")
        return dict(
            files=len(base),
            lines=sum(len(d.splitlines()) for d in base.values()),
            bytes=sum(map(len, base.values())),
            history_drafts=len(history.drafts),
            empty_markers=sum(not data for data in base.values()),
            parse_omissions=history.parse_omissions,
            routes=1024,
            scope=SCOPE,
            wide_error=broad,
            admitted_files=len(subset),
            states=results,
        )


if __name__ == "__main__":
    print(json.dumps(check(), indent=2, sort_keys=True))
