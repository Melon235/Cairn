"""Check G12 ancestry and exposures before using the unchanged offline G9 test runner."""

import importlib.util
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNNER = HERE.with_name("g9_research") / "screen.py"
spec = importlib.util.spec_from_file_location("cairn_g9_runner", RUNNER)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
probe = runner.probe
git = runner.git
full_id = runner.full_id

# Prior engineering cases and the previously described but unused G9 reserve.
RESERVED = {
    "e8e74c8c0cf87850d8912afd87a0df014f222796",
    "57f3b01f2ab579cb03dba312f4f898467e12519e",
    "6ffab315def59973f47015f742ff4c133af7eec2",
    "deda9190451ad1148e05e34171f3bc50ef80869c",
    "e0b8697c8fd67f150d406787f3f4898d87e22aea",
    "d76681ee08aa886e41e4600fadd5b55ebb4f8185",
    "3a89acb917dfc0f3061aaacc3b2e94bdeaad37ae",
    "09b02ccebc3aaad3bc65b72f4e592902f0378618",
}
SAMPLES = {
    "pilot/tasks.json": ["before"],
    "pilot/oracle.json": ["after"],
    "development/tasks.json": ["start", "checks_at"],
    "development/g9_research/candidates.json": ["start", "reference"],
}


def exposed():
    previous = [
        v
        for stage in ("g10", "g11")
        for v in json.loads((HERE.with_name(stage) / "cases.json").read_bytes())
    ]
    endpoints = {v for row in previous for v in [row["start"], *row["commits"]]}
    return (
        RESERVED
        | endpoints
        | {
            item[k]
            for p, fields in SAMPLES.items()
            for item in json.loads((HERE.parents[1] / p).read_bytes())
            for k in fields
        }
    )


def validate(repo, cases):
    seen = exposed()
    assert len(seen) == 105 and len(cases) == 12
    assert {q["start"] for q in cases} == {"911380c5d349db2e4c52c8393f0a0e6a05fadb8e"}
    assert {q["id"] for q in cases} == {
        f"{group}{i:02d}" for group in "HX" for i in range(1, 7)
    }
    for q in cases:
        start, ref, prior = (q[k] for k in ("start", "reference", "history"))
        assert all(
            re.fullmatch("[0-9a-f]{40}", v) and full_id(repo, v) == v
            for v in (start, ref, prior)
        )
        assert git(repo, "merge-base", start, ref).strip().decode() == start
        assert git(repo, "merge-base", start, prior).strip().decode() == prior
        assert full_id(repo, prior + ":" + q["history_file"]) == q["history_blob"]
        commits = git(repo, "rev-list", "--reverse", start + ".." + ref).decode().splitlines()
        assert commits == q["commits"] and commits[-1] == ref
        assert not seen.intersection([start, *commits])
        assert commits == [ref] and start != prior
        seen.add(ref)
        assert len(q["faults"]) >= 3 and "gap" in q["faults"]
        assert set(q["selectors"]) and all(
            f.startswith("tests/") and f.endswith(".py") and ".." not in Path(f).parts
            for f in q["selectors"]
        )
        changed = git(repo, "diff", "--name-only", start, ref).decode().splitlines()
        files = q["reference_files"]
        assert files and set(files) == set(changed)
        assert all(
            f.startswith(("src/atlasrag/", "benchmarks/")) and f.endswith(".py") for f in files
        )
