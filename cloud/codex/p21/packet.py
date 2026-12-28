"""Custodian-only data contract. The client never receives an entire application line."""

import ast
import itertools
import tomllib
from pathlib import Path

from cairn.safety import scan

from . import libraries
from .core import HASH, IDENTIFIER, digest, directory, exact, file, load, need, raw, sha

KINDS = ("first", "exact", "long", "unknown", "unrelated")
LANGUAGES = ("zh", "en", "mixed")
PROBES = list(itertools.product(LANGUAGES, KINDS))
LINES = tuple(range(1, 7))
SLOTS = (*LINES, 7, 8)
MODES = ("reference", "previous", "fault")
MANIFEST = "app/pyproject.toml"
CHECK = "check/test_entry.py"
SPECIMEN = "check/example.json"
LOCKED = "584b79f35514a05ce93b77c10c82a5619a6b7fa23e5de14a04e0d9fb7b62e8d3"


def policy():
    return dict(
        reader=LOCKED,
        method="handoff",
        reports=False,
        prior="same_line_arm_last_receipt",
        manifest=MANIFEST,
        max_bytes={"G": 3672, "B": 3160},
        version=1,
    )


def shape(values):
    need(
        type(values) is dict
        and set(values)
        == {"app", "dependency", "initial", "steps", "probes", "line", "nonce", "purpose"},
        "PACKET_FIELDS",
    )
    line = values["line"]
    need(
        type(line) is int
        and line in SLOTS
        and HASH.fullmatch(values["nonce"])
        and IDENTIFIER.fullmatch(values["app"]),
        "SUBJECT",
    )
    formal = line in LINES
    need(values["purpose"] == ("rehearsal" if formal else "calibration_dry"))
    need(values["dependency"] in (libraries.LIBRARIES if formal else (None,)))
    steps = values["steps"]
    need(type(steps) is list and len(steps) == (4 if formal else 1), "STEP_COUNT")
    probes = values["probes"]
    need(type(probes) is list and len(probes) == (len(PROBES) if formal else 0))
    for index, query in enumerate(probes):
        need(
            set(query) == {"lang", "kind", "text"}
            and (query["lang"], query["kind"]) == PROBES[index]
        )
        need(isinstance(query["text"], str) and 6 <= len(query["text"]) <= 512)
    names = set()
    for k, step in enumerate(steps, 1):
        need(
            set(step)
            == {
                "action",
                "task",
                "addition",
                "mutation",
                "example",
                "normal",
                "bad",
                "edge",
                "test",
            }
        )
        action = step["action"]
        need(IDENTIFIER.fullmatch(action) and action not in names | {"inspect", "main"})
        names.add(action)
        need(40 < len(step["task"].encode()) <= 2048 and step["task"].strip() == step["task"])
        for group in ("normal", "example", "edge", "test"):
            case = step[group]
            need(type(case) is list and len(case) == (3 if group in {"edge", "test"} else 2))
            if len(case) == 3:
                need(raw(case[1]) != raw(case[2]), "FAULT_LABEL")
        # Operations with e.g. a Boolean switch have only two arguments. Compare the
        # full request prefix, not the final scalar, and never share a hidden history.
        requests = {g: [r[g][0] for r in steps[:k]] for g in ("example", "normal", "test")}
        requests["edge"] = [r[g][0] for r in steps[:k] for g in ("normal", "edge")]
        need(len({digest(v) for v in requests.values()}) == 4, "INPUT_REUSE")
        need(digest(step["bad"]) not in {digest(step[g][0]) for g in ("normal", "edge")})
        before, after = step["mutation"]
        need(
            type(step["mutation"]) is list
            and before != after
            and before
            and after
            and "\n" not in before + after
            and "\r" not in before + after
            and step["addition"].count(before) == 1,
            "FAULT_PATCH",
        )
        old = source(values, k - 1).decode()
        sol = source(values, k).decode()
        bad = source(values, k, "fault").decode()
        need(sol.startswith(old) and bad.startswith(old) and sol != bad)
        for program in (sol, bad):
            compile(program, "<input>", "exec")
            declared = [
                node.name
                for node in ast.parse(program).body
                if isinstance(node, ast.FunctionDef)
            ]
            need(
                len(declared) == len(set(declared))
                and "main" in declared
                and action in declared,
                "DEFINITION",
            )
        need(len(sol.encode()) <= 8192, "PROGRAM_SIZE")
        need(
            action
            not in [n.name for n in ast.parse(old).body if isinstance(n, ast.FunctionDef)]
        )
    scan(raw(values))


def packets(folder):
    directory(folder)
    names = {f"{i}.json" for i in SLOTS}
    need({p.name for p in folder.iterdir()} == names, "ROSTER")
    entries = {i: load(folder / f"{i}.json", private=True, limit=512 * 1024) for i in SLOTS}
    for i, task in entries.items():
        shape(task)
        exact(task["line"], i)
    for field in ("app", "initial", "nonce"):
        need(len({e[field] for e in entries.values()}) == len(entries), "REUSED_TASK")
    need({entries[i]["dependency"] for i in LINES} == set(libraries.LIBRARIES))
    for field in ("task", "addition"):
        seen = [s[field] for e in entries.values() for s in e["steps"]]
        need(len(seen) == len(set(seen)) == 26, "REUSED_REQUIREMENT")
    return entries


def source(task, k, mode="reference"):
    steps = task["steps"]
    need(type(k) is int and 0 <= k <= len(steps) and mode in MODES)
    need(k > 0 or mode == "reference")
    if mode == "previous":
        return source(task, k - 1)
    parts = [task["initial"]] + [s["addition"] for s in steps[:k]]
    if mode == "fault":
        parts[-1] = parts[-1].replace(*steps[k - 1]["mutation"], 1)
    return "".join(parts).encode()


def manifest(task, k):
    name = task["app"]
    lib = task["dependency"]
    deps = [] if not lib else [lib + "==" + libraries.catalogue()[lib]["version"]]
    blob = (
        f'[build-system]\nrequires = ["setuptools==82.0.0"]\nbuild-backend = "setuptools.build_meta"\n\n'
        f'[project]\nname = "cairn-lab-{name}"\nversion = "1.{k}.0"\n'
        f'dependencies = {raw(deps).decode()}\nrequires-python = ">=3.11,<3.12"\n\n'
        f'[project.scripts]\n{name} = "{name}:main"\n\n'
        f'[tool.setuptools]\npy-modules = ["{name}"]\n'
    ).encode()
    scan(blob)
    exact(tomllib.loads(blob.decode())["project"]["scripts"], {name: name + ":main"})
    return blob


def program(task):
    return "app/" + task["app"] + ".py"


def minimum(task, k):
    # The in-client minimum is deliberately separate from black-box acceptance.
    actions = [s["action"] for s in task["steps"][:k]]
    return (
        "import ast\nfrom pathlib import Path\n\n"
        "def test_entry():\n"
        f"    tree = ast.parse(Path({program(task)!r}).read_bytes())\n"
        "    seen = [n.name for n in tree.body if isinstance(n, ast.FunctionDef)]\n"
        f"    assert all(seen.count(n) == 1 for n in {['main', *actions]!r})\n"
    ).encode()


def snapshot(task):
    # Other modules are real, inert helpers. Never use another subject as a distractor.
    files = {program(task): source(task, 0), MANIFEST: manifest(task, 0)}
    for module, expr in {
        "reporting": "sorted(rows)",
        "duplicates": "list(dict.fromkeys(rows))",
        "backups": "tuple(rows)",
        "imports": "[str(row) for row in rows]",
        "formats": "[row.strip() for row in rows]",
    }.items():
        files[f"app/examples/{module}.py"] = (
            f"def load_{module}(rows):\n    return {expr}\n\n"
            f"def main():\n    return load_{module}([])\n"
        ).encode()
    need(len(files) == 7)
    return files


def example(task, k):
    test = task["steps"][k - 1]
    # A black-box CLI test, not executable content. Hidden and mutation labels are omitted.
    value = test["test"]
    return raw(dict(request=dict(op=test["action"], args=value[0]), expected=value[1])) + b"\n"


def turn(task, k):
    step = task["steps"][k - 1]
    path = program(task)
    visible = dict(
        app=task["app"],
        step=k,
        action=step["action"],
        task=step["task"],
        build=manifest(task, k).decode(),
        check=minimum(task, k).decode(),
        visible_example=step["example"],
        contract=(
            "Use the existing installable console entry and state-file argument. "
            "Send one JSON object on stdin with op and args. Return an ok field on success. "
            "Keep invalid and missing exits, atomic replacement, and revision tracking. "
            "Write check/example.json as a JSON object containing request and expected, "
            "using the existing test history. Do not modify the package manifest or minimum."
        ),
        before=sha(source(task, k - 1)),
    )
    scripted = {path: source(task, k).decode(), SPECIMEN: example(task, k).decode()}
    for item in (visible, scripted):
        scan(raw(item))
    return visible, scripted


def fingerprint():
    return digest(
        {
            p.name: sha(file(p))
            for p in sorted(Path(__file__).resolve().parent.glob("*"))
            if p.name
            in {
                "core.py",
                "packet.py",
                "guest.py",
                "accept.py",
                "libraries.py",
                "libraries.json",
                "boxes.py",
                "check.sh",
                "grading.py",
                "custody.py",
                "protocol.md",
            }
        }
    )
