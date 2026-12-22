"""Keep the interrupted run's timing separate. Never fill its missing rows with a replay."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import check_results  # noqa: E402
import judge  # noqa: E402

PIN = "e1511c751539c9347654510d2d8631c4b4327b10b168b6b100fd7fbdc72ed9c9"


def reconcile(root=ROOT):
    evidence = root / "evidence"
    first = root / "interrupted"
    later = evidence / "sklearn" / "run"
    assert (first / "identity.json").read_bytes() == (later / "identity.json").read_bytes()
    assert check_results.sha((first / "timing.jsonl").read_bytes()) == PIN
    prior, complete = [judge.read_jsonl(f / "timing.jsonl") for f in (first, later)]
    assert len(prior) == 22 and len(complete) == 26
    assert (complete[22]["phase"], complete[22]["id"], complete[22]["mode"]) == (
        "repeat",
        "sklearn-05",
        "atlas-required",
    )
    keys = ("phase", "id", "mode", "position", "head", "revision", "task_hash")
    output = ("view_sha256", "visible", "prompt_bytes", "json_bytes", "locators", "call_sites")
    changed = []
    for old, new in zip(prior, complete[:22], strict=True):
        assert all(old[k] == new[k] for k in keys)
        if any(old[k] != new[k] for k in output):
            changed.append([old[k] for k in keys[:3]])
    rows = [
        row
        for name in ("pytest", "matplotlib")
        for row in judge.read_jsonl(evidence / name / "run/timing.jsonl")
    ] + prior
    timings = {}
    for mode in judge.MODES:
        subset = [r for r in rows if r["mode"] == mode]
        latencies = {}
        for phase in ("direct", "primary", "repeat"):
            data = [r["wall_ms"] for r in subset if r["phase"] == phase]
            latencies[phase] = {"max": max(data), **judge.dist(data)}
        assert [values["n"] for values in latencies.values()] == [3, 18, 16]
        timings[mode] = latencies
    return dict(
        completed=len(rows),
        failed=1,
        not_started=3,
        overlap=len(prior),
        differences=changed,
        wall_ms=timings,
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    check_results.recompute()
    print(json.dumps(reconcile(), sort_keys=True, indent=2))
