"""Verify that the local transcript agrees with the client's own fresh, private trace."""

import json


def trace_display(home, arm, included, head_before, revision):
    # An empty lexical search legitimately emits no marker. Require a fresh, complete
    # trace bound to the exact head and revision even when there is nothing to show.
    assert __debug__ and arm in {"B", "G", "N"}
    assert len(included) == (4 if arm == "B" else 3) and all(type(v) is bool for v in included)
    if arm == "N":
        assert not any(included) and not (home / "trace").exists()
        return 0
    (log,) = (home / "trace").glob("cairn-*.jsonl")
    assert log.resolve() == log and log.is_file() and log.stat().st_nlink == 1
    assert log.stat().st_mode & 0o077 == 0
    events = [json.loads(line) for line in log.read_bytes().splitlines()]
    assert all(row["seq"] == i and row["schema"] == 1 for i, row in enumerate(events, 1))
    (first,) = [e for e in events if e["event"] == "recall"]
    (last,) = [e for e in events if e["event"] == "end"]
    assert first == events[0] and first["head"] == head_before and first["revision"] == revision
    assert first["ranking"] == "LOCAL_BM25" and first["degraded"] is False
    assert last == events[-1] and last["complete"] is True and last["terminal"] == "completed"
    sent = [e for e in events if e["event"] == "request"]
    assert [e["request"] for e in sent] == list(range(1, len(included) + 1))
    assert all(e["included"] is present for e, present in zip(sent, included, strict=True))
    assert included and len(set(included)) == 1
    if not included[0]:
        assert (
            arm == "G"
            and first["items"] == []
            and first["minimum"] == {}
            and first["partial"] is False
        )
    if arm == "B":
        assert included[0] and first["minimum"] == {"M1": "NOT_RUN"}
    return int(included[0])
