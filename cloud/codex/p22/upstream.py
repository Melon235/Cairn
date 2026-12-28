"""After sealing all observations, reconstruct subjects, then install and test Django."""

import sys
import tarfile
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from cloud.codex.p20.blind import acquire, judge, oracle, packet
from cloud.codex.p21.core import digest, directory, disconnected, exact, file, load, need, sha

from . import field, fieldscore, lab, materials, selection

ARCHIVES = Path("/archives")
GRADED = Path("/graded")
LOCATION = "locations.json"
REPRODUCTION = "upstream.json"


def grader():
    return digest(
        [
            judge.identity(),
            {
                p: sha(file(lab.HERE / p))
                for p in ("upstream.py", "upstream.sh", "fieldscore.py")
            },
        ]
    )


def unpack(path, base, dest):
    """Use the new hash-pinned sample. No network, git worktree, links or archive modes."""
    need(len(base) == 40 and all(c in "0123456789abcdef" for c in base))
    acquire.archive(path, base)
    prefix = "django-" + base + "/"
    size = count = 0
    with tarfile.open(path, "r:gz") as tar:
        for item in tar:
            if item.isdir():
                continue
            need(item.name.startswith(prefix))
            name = item.name.removeprefix(prefix)
            if name not in oracle.ROOT_FILES and not name.startswith(("django/", "tests/")):
                continue
            if item.issym() or item.islnk():
                continue
            key = packet.relative(name)
            size += item.size
            count += 1
            need(
                item.isfile()
                and 0 <= item.size <= 8 * 1024**2
                and count < 50000
                and size <= 192 * 1024**2
            )
            target = dest / key
            target.parent.mkdir(parents=True, exist_ok=True)
            need(target.resolve() == target and target.is_relative_to(dest))
            data = tar.extractfile(item).read()
            exact(len(data), item.size)
            with target.open("xb") as output:
                output.write(data)
    need((dest / "tests/runtests.py").is_file())


def locate(marker, records):
    cases = selection.locked(acquire.BASE)
    exact(acquire.checksum(materials.PIN), materials.PIN_SHA)
    locks = load(materials.PIN)
    exact(sorted(locks), sorted(case["base"] for case in cases))
    exact(sorted(p.name for p in ARCHIVES.iterdir()), sorted(k + ".tar.gz" for k in locks))
    rows = []
    for n, (case, collected) in enumerate(zip(cases, records, strict=True), 1):
        base = case["base"]
        archive = ARCHIVES / (base + ".tar.gz")
        exact(acquire.checksum(archive), locks[base])
        files = materials.tree(archive, case["project"], base, case.get("group"))
        expected = dict(
            ordinal=n, project=case["project"], task=case["text"], tree=packet.inventory(files)
        )
        info, data = collected
        exact(info, expected)
        materials.check(field.SUBJECTS / f"{n:02d}", expected, files)
        rows.append(fieldscore.row(n, case, files, data))
    need(sum(len(c["failed"]) for c in cases[:12]) == 15)
    need(sum(len(c["controls"]) for c in cases[:12]) == 24)
    result = dict(seal=marker, grader=grader(), rows=rows, results=fieldscore.summarize(rows))
    return result, cases[:12], locks


def installed(case, expected, fixed):
    need(case["project"] == selection.DJ)
    base = case["base"]
    path = ARCHIVES / (base + ".tar.gz")
    exact(acquire.checksum(path), expected)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        try:
            unpack(path, base, root / "source")
        except Exception:
            return dict(phase="SOURCE")
        # The upstream test patch is applied identically on both sides. Build
        # and execution are separate nested sandboxes with no repository mount.
        return oracle.evaluate(root, case, fixed)


def summarize(rows):
    exact([r["n"] for r in rows], list(range(1, 13)))
    exact([sum(r[k] for r in rows) for k in ("defects", "controls")], [15, 24])
    for r in rows:
        need(type(r["defects"]) is int and r["defects"] > 0 and r["controls"] == 2)
        need(
            r["outcome"]
            in {"INFRA", "INCOMPLETE", "CONTROL", "FIX_FAILED", "NO_REPRODUCTION", "VERIFIED"}
        )
        for side in judge.SIDES:
            phase = r[side + "_phase"]
            need(phase == "RAN" or phase in oracle.PHASES)
            if phase != "RAN":
                exact(r["outcome"], "INFRA")
                continue
            passed, failed, errors = [r[side + "_" + k] for k in ("pass", "fail", "error")]
            need(
                all(type(v) is int and 0 <= v <= r["defects"] for v in (passed, failed, errors))
            )
            need(passed + failed + errors <= r["defects"])
            need(0 <= r[side + "_control_pass"] <= 2)
            if r["outcome"] == "VERIFIED":
                exact([r[side + "_control_pass"], r[side + "_extra"]], [2, 0])
                exact(
                    [passed, failed + errors],
                    [0, r["defects"]] if side == "old" else [r["defects"], 0],
                )
    return dict(
        outcomes=dict(Counter(r["outcome"] for r in rows)),
        sides=sum(r[k + "_phase"] == "RAN" for k in judge.SIDES for r in rows),
        original_fail=sum(r.get("old_fail", 0) for r in rows),
        original_error=sum(r.get("old_error", 0) for r in rows),
        repaired_pass=sum(r.get("fixed_pass", 0) for r in rows),
        controls_pass={
            k: sum(r.get(k + "_control_pass", 0) for r in rows) for k in judge.SIDES
        },
        all_verified=all(r["outcome"] == "VERIFIED" for r in rows),
    )


def compare(name, output, capture):
    path = GRADED / name
    if capture and not path.exists():
        field.commit(path, output)
    exact(field.sealed(path), output)
    if not capture:
        exact(load(lab.HERE / name), output)


def run(mode):
    disconnected()
    need(mode in ("grade", "audit", "rebuild"))
    directory(GRADED)
    directory(ARCHIVES)
    capture = mode == "grade"
    # Load labels only after the full code, inputs and prediction chain were verified.
    marker, records = field.open_chain(Path("/audit"))
    result, cases, locks = locate(marker, records)
    compare(LOCATION, result, capture)
    print("SCORED", len(result["rows"]), digest(result), flush=True)
    link = digest(result)
    rows = []
    names = [LOCATION]
    for n, case in enumerate(cases, 1):
        pair = {}
        for side in judge.SIDES:
            name = f"{n:02d}-{side}.json"
            names.append(name)
            path = GRADED / name
            meta = dict(n=n, side=side, previous=link, source=locks[case["base"]])
            if capture and not path.exists():
                data = installed(case, meta["source"], side == "fixed")
                field.commit(path, dict(meta, record=data))
            packet1 = field.sealed(path)
            data = packet1["record"]
            exact(packet1, dict(meta, record=data))
            judge.validate_side(data, len(case["failed"]) + len(case["controls"]))
            if mode == "rebuild":
                fresh = installed(case, meta["source"], side == "fixed")
                exact(fresh, data, "REBUILD_DRIFT")
            pair[side] = data
            link = digest(packet1)
            if mode != "audit":
                print("BUILT", n, side, data["phase"], flush=True)
        rows.append(judge.summary(SimpleNamespace(ordinal=n, case=case), pair))
    output = dict(locations=digest(result), seal=link, rows=rows, results=summarize(rows))
    compare(REPRODUCTION, output, capture)
    exact(sorted(p.name for p in GRADED.iterdir()), sorted([*names, REPRODUCTION]))
    print("UPSTREAM", len(rows), digest(output), flush=True)


if __name__ == "__main__":
    lab.isolated(lambda: run(*sys.argv[1:]))
