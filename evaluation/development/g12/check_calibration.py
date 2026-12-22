"""Read-only verification of the G12 calibration JSON, source overlays, logs and XML."""

import argparse
import ast
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from grade_evidence import audit_run
from material import CASES, HERE, material, sha, sources


def verify(repo, folder):
    contracts = json.loads((HERE / "calibration.json").read_bytes())
    assert contracts == json.loads((folder / "calibration.json").read_bytes())
    assert contracts.keys() == CASES.keys()
    expected = {"calibration.json"}
    count = outcomes = 0
    for ident, spec in CASES.items():
        data = contracts[ident]
        q, tests = material(repo, ident)
        assert q["selectors"] == data["selectors"]
        assert {path: sha(content) for path, content in tests.items()} == data["tests"]
        assert data["reference"] == q["reference"] and data["start"] == q["start"]
        before = data["start_outcomes"]
        assert set(before.values()) == {"failure", "passed"}
        for suite in ("test_blind_", "test_g12_"):
            assert any(suite in key and v == "failure" for key, v in before.items())
        assert all(
            "test_blind_" in key or "test_g12_" in key or v == "passed"
            for key, v in before.items()
        )
        patched = sources(repo, ident)
        reference = {path: sha(b) for path, b in patched.items()}
        cases = {"start": {}, "reference": {}, "source_only": reference}
        diff = {**spec["faults"], "equivalent": spec["equivalent"]}
        for label, edits in diff.items():
            assert edits and edits.keys() <= reference.keys()
            for path, digest in edits.items():
                changed = (repo.parent / "variants" / ident / label / path).read_bytes()
                assert sha(changed) == digest != reference[path]
                assert ast.dump(ast.parse(changed)) != ast.dump(ast.parse(patched[path]))
            cases[label] = reference | edits
        assert data["controls"].keys() == diff.keys()
        assert not data["controls"]["equivalent"]
        for label, overlay in cases.items():
            key = ident + "-" + label
            expected.update(key + ext for ext in [".json", ".log", ".xml"])
            result, complete = audit_run(folder, key, data, overlay)
            assert complete
            if label == "start":
                assert result == before
            elif label in spec["faults"]:
                misses = sorted(k for k, v in result.items() if v == "failure")
                assert misses and misses == sorted(data["controls"][label])
                assert all("test_blind_" in k or "test_g12_" in k for k in misses)
            else:
                assert set(result.values()) == {"passed"}
            count += 1
            outcomes += len(result)
    assert {f.name for f in folder.iterdir()} == expected
    assert (count, outcomes) == (103, 2565)
    print(
        count,
        "calibrated runs,",
        outcomes,
        "JUnit outcomes, all selectors, sources and logs matched.",
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--folder", type=Path, required=True)
    a = p.parse_args()
    verify(a.repo.resolve(), a.folder.resolve())
