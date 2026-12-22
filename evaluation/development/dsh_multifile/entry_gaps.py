"""Post-score inventory of existing targets outside the index. No retrieval, no checkout."""

import argparse
import ast
import json
from collections import Counter
from pathlib import Path

from cairn.dsh_history import _MAX_SOURCE, _files, _log, _symbols, package_test
from cairn.git import git
from cairn.safety import digest

ROOT = Path(__file__).resolve().parent


def inventory(project, folder):
    name, base = project["project"], project["base"]
    repo = folder / name / "base"
    assert not git(repo, "remote") and git(repo, "rev-parse", "HEAD").decode().strip() == base
    evidence = json.loads((ROOT / "evidence" / (name + ".json")).read_bytes())
    assert evidence["identity"]["head"] == base
    indexed = set(evidence["catalog"])
    targets = Counter(
        path
        for case in project["cases"]
        for path in case["expected"]
        if path not in indexed and path not in case["absent"]
    )
    eligible = _files(repo, base, project["source"])
    previous = Counter(f for _, _, files in _log(repo, base, project["history"]) for f in files)
    records = {}
    for row in git(repo, "ls-tree", "-rlz", base, "--", project["source"]).split(b"\0")[:-1]:
        fields, _, raw = row.partition(b"\t")
        path = raw.decode()
        key = digest([name, path])[:16]
        if key not in targets:
            continue
        mode, kind, oid, size = fields.split()
        assert mode in (b"100644", b"100755") and kind == b"blob" and key not in records
        assert not package_test(path, project["source"])
        entry = dict(size=int(size), targets=targets[key])
        if entry["size"] > _MAX_SOURCE:
            assert path not in eligible
            entry["reason"] = "SOURCE_BYTE_LIMIT"
        else:
            assert eligible[path] == (oid.decode(), int(size))
            blob = git(repo, "cat-file", "blob", oid.decode())
            assert len(blob) == int(size) and previous[path] == 0
            assert _symbols(blob, path) == ([], [])
            tree = ast.parse(blob.decode("utf-8-sig"))
            entry.update(
                reason="NO_LOCATOR_OR_HISTORY",
                statements=dict(Counter(type(n).__name__ for n in tree.body)),
            )
        records[key] = entry
    assert set(records) == set(targets)
    return records


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable verification")
    parser = argparse.ArgumentParser()
    parser.add_argument("sets", type=Path, help="reconstructed, isolated base trees")
    args = parser.parse_args()
    selected = json.loads((ROOT / "selection.json").read_bytes())
    gaps = {p["project"]: inventory(p, args.sets) for p in selected["projects"]}
    print(json.dumps(gaps, sort_keys=True, indent=2))
