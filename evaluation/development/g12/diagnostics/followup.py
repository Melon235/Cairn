"""Run an explicitly unscored supplement in new directories. Never modify a frozen grade."""

import argparse
import copy
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import extra  # noqa: E402
from controls import variants  # noqa: E402
from material import material, screen, sha, sources  # noqa: E402
from paired_inputs import pair  # noqa: E402


def read(p):
    return json.loads(p.read_bytes())


def repair(ident, original):
    diff = (
        (HERE / ident / "repair.md").read_text().split("\n~~~diff\n", 1)[1].split("~~~", 1)[0]
    )
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        for rel, body in original.items():
            path = root / rel
            assert path.resolve() == path and path.is_relative_to(root)
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(body)
        subprocess.run(
            ["git", "apply", "--whitespace=error", "-"],
            input=diff.encode(),
            cwd=root,
            check=True,
        )
        assert {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()} == set(
            original
        )
        changed = {p: (root / p).read_bytes() for p in original}
    assert changed != original
    return changed


def save(folder, label, rec, overlay):
    xml = folder / (label + ".xml")
    rec.update(
        sources={p: sha(data) for p, data in overlay.items()},
        xml_sha256=sha(xml.read_bytes()) if xml.is_file() else None,
    )
    with (folder / (label + ".json")).open("x") as f:
        json.dump(rec, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    print(
        label,
        rec["exit"],
        len(rec["outcomes"]),
        sum(k != "passed" for k in rec["outcomes"].values()),
        flush=True,
    )


def examine(a, ident):
    orig = sources(a.repo, ident)
    (alt,) = (o for _, ok, o in variants(a.repo, ident, orig, a.python) if ok)
    controls = {
        "original": orig,
        "original_alt": alt,
        "corrected": repair(ident, orig),
        "corrected_alt": repair(ident, alt),
    }
    q, files = material(a.repo, ident)
    submitted = pair(a.evidence, ident, q["start"])
    q = copy.deepcopy(q)
    name = "tests/test_after_freeze_" + ident.lower() + ".py"
    import ast

    data = (HERE / ident / "witness.py").read_bytes()
    additions = [
        x.name
        for x in ast.parse(data).body
        if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)) and x.name.startswith("test_")
    ]
    assert additions
    q["selectors"][name] = additions
    files[name] = data
    new = {name[:-3].replace("/", ".") + "::" + case for case in additions}
    locked = set(read(a.evidence / "calibrated/calibration.json")[ident]["start_outcomes"])
    if ident == "H02":
        baseline = screen.probe(a, dict(q, selectors={name: additions}), "start", {name: data})
        baseline["fixture"] = sha(data)
        save(a.out, ident + "-start", baseline, {})
        assert baseline["exit"] == 0 and baseline["outcomes"] == dict.fromkeys(new, "passed")
    for label, overlay in controls.items():
        rec = screen.probe(a, q, label, files, overlay)
        rec["fixture"] = sha(data)
        save(a.out, ident + "-" + label, rec, overlay)
        assert set(rec["outcomes"]) == locked | new
        assert all(rec["outcomes"][k] == "passed" for k in locked)
        assert {rec["outcomes"][k] for k in new} == (
            {"failure"} if label.startswith("original") else {"passed"}
        )
        assert rec["exit"] == int(label.startswith("original"))
    for slot, (delivery, record, production) in submitted.items():
        config = SimpleNamespace(**vars(a), submission=delivery)
        for label in ("corrected", "corrected_alt"):
            tag = ident + "-" + slot + "-" + label
            overlay = controls[label]
            fresh = extra.run(config, tag, record, record["tests"], reference=overlay)
            save(a.out, tag, fresh, overlay)
            before = read(a.evidence / "edges" / slot / "edges.json")[
                "reference" if label == "corrected" else "equivalent"
            ]
            assert fresh["submission"] == before["submission"]
        minimal = dict(q, selectors={name: additions})
        label = "witness_" + slot
        observed = screen.probe(a, minimal, label, {name: data}, production)
        observed["fixture"] = sha(data)
        save(a.out, ident + "-" + label, observed, production)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    for k in ["repo", "evidence", "out", "python"]:
        p.add_argument("--" + k, type=Path, required=True)
    p.add_argument("--case", choices=("H01", "H02"), required=True)
    cfg = p.parse_args()
    cfg.out = cfg.out.resolve()
    cfg.out.mkdir()
    cfg.python = cfg.python.absolute()
    cfg.repo = cfg.repo.resolve()
    cfg.evidence = cfg.evidence.resolve()
    examine(cfg, cfg.case)
