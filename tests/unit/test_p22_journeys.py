"""Only synthetic records here. Full histories are checked inside the field controller."""

import base64

import pytest

from cloud.codex.p21 import core
from cloud.codex.p22 import chapters as c
from cloud.codex.p22 import journeys, opening


def example():
    result = []
    for name in c.NAMES:
        for i, (_, expected) in enumerate(c.QUESTIONS[name]):
            ordinary = "SYMBOL" if expected else "ABSENT"
            route = {"resume": "PREVIOUS", "topic": "CONTINUATION"}.get(
                c.MODES[name][i], ordinary
            )
            hot = dict(
                outcome="read" if expected else "abstained",
                requests=3 if expected else 1,
                route=route,
            )
            cold = None if not i else dict(hot)
            if ordinary != route:
                cold = dict(outcome="missed", requests=1, route="ABSENT")
            result.append(dict(line=name, step=i + 1, hot=hot, cold=cold))
    return result


def test_count_only_matched_transitions():
    rows = example()
    data = journeys.summary(rows)
    assert (data["helped"], data["harmed"], data["inappropriate"], data["missed_route"]) == (
        5,
        0,
        0,
        0,
    )
    assert data["groups"]["receipt"] == dict(
        read=8, abstained=4, misled=0, missed=0, requests=28
    )
    rows[7]["hot"] = dict(outcome="misled", requests=3, route="PREVIOUS")
    data = journeys.summary(rows)
    assert data["inappropriate"] == data["harmed"] == 1
    assert data["groups"]["receipt"]["misled"] == 1


@pytest.mark.parametrize(
    "problem",
    ["fresh", "line", "order", "query", "empty", "missing", "first", "action", "cost"],
)
def test_comparison_fails_closed(problem):
    rows = example()
    match problem:
        case "fresh":
            rows[1]["cold"]["route"] = "CONTINUATION"
        case "line":
            rows[0]["line"] = "other"
        case "order":
            rows.reverse()
        case "query":
            rows[3]["hot"]["route"] = "accepted"
        case "empty":
            rows[-1]["hot"]["outcome"] = "read"
        case "missing":
            rows.pop()
        case "first":
            rows[0]["cold"] = rows[0]["hot"]
        case "action":
            rows[1]["hot"]["outcome"] = "abstained"
        case "cost":
            rows[1]["hot"]["requests"] = True
    with pytest.raises(core.Stop):
        journeys.summary(rows)


def record():
    tree = {c.RANK: b"def rank(): return 1\n"}
    view = dict(view="b" * 64, size=408, candidates=[[core.sha(c.RANK.encode()), 88]])
    data = dict(
        opened=[opening.receipt(c.RANK, tree[c.RANK], 1)],
        route="SYMBOL",
        detail=1,
        arm="G",
        input=core.digest(c.FIRST),
        shown=1,
        messages=3,
        candidate=view,
        guided=dict(view),
    )
    return data, tree


def test_a_real_open_can_still_be_wrong():
    data, tree = record()
    for expected, category in ((c.RANK, "read"), (None, "misled"), (c.SELECT, "misled")):
        assert journeys.outcome(data, c.FIRST, expected, tree)["outcome"] == category


@pytest.mark.parametrize(
    "field", ["version", "text", "bytes", "hidden", "no_detail", "no_read", "drift"]
)
def test_mismatches_are_not_scored(field):
    data, tree = record()
    match field:
        case "version":
            tree[c.RANK] += b"# newer version\n"
        case "text":
            data["input"] = core.digest("Different")
        case "bytes":
            data["candidate"]["size"] = 3673
        case "hidden":
            data["shown"] = 0
        case "no_detail":
            data["detail"] = 0
        case "no_read":
            data["opened"] = []
        case "drift":
            data["opened"][0][3] = "a" * 64
    with pytest.raises(ValueError):
        journeys.outcome(data, c.FIRST, c.RANK, tree)


def test_file_whitelist_and_current_bytes(monkeypatch):
    tree = {p: p.encode() for p in c.PATHS[:4]}
    dig = core.digest({p: core.sha(body) for p, body in tree.items()})
    monkeypatch.setattr(c, "TREES", [dig])
    packet = journeys.encode(tree)
    assert c.historical(0, packet) == tree
    with pytest.raises(core.Stop):
        c.historical(0, dict(packet, extra=""))
    packet[c.RANK] = base64.b64encode(b"new").decode()
    with pytest.raises(core.Stop):
        c.historical(0, packet)
