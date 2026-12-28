"""Role boundary, presentation, loss and fabricated summary controls."""

import copy
from pathlib import Path

import pytest

from cloud.codex.p21 import core, custody, installer, metrics, packet, review


def results():
    rows = []
    for n in packet.LINES:
        for language, kind in packet.PROBES:
            for _ in range(2):
                arm = review.arm(len(rows) % 30)
                hit = int(kind in metrics.POSITIVE)
                rows.append(
                    dict(
                        line=n,
                        lang=language,
                        kind=kind,
                        arm=arm,
                        guided=hit,
                        gcount=hit,
                        handoff=hit,
                        count=hit,
                        route="ENTRY" if hit else "ABSENT",
                        shown=int(bool(hit or arm == "B")),
                        detail=hit,
                        messages=1 + hit,
                        gbytes=120,
                        size=422 if arm == "B" else 120,
                    )
                )
    return rows


def observation():
    tree = {"app/test.py": "def entry(): return 18"}
    sample = {"files": tree, "texts": ["Read me"]}
    part = dict(size=1024, candidates=[[core.sha(b"app/test.py"), 300]], view="1" * 64)
    obs = dict(
        input=core.digest("Read me"),
        arm="G",
        route="ENTRY",
        shown=1,
        messages=2,
        detail=1,
        guided=part.copy(),
        handoff=part.copy(),
    )
    return sample, obs


def test_public_borders():
    assert core.digest(core.load(core.HERE / "seal.json")) == review.SEAL
    assert len(custody.public()) == 76
    assert len(review.version()) == 64
    for role in installer.ROLES:
        outer = list(map(str, installer.mounts(Path("/hub/db"), role)))
        inner = list(map(str, installer.client_sandbox(role)))
        for mode in (outer, inner):
            assert "--unshare-user" in mode and "--unshare-net" in mode
            assert "--clearenv" in mode and "--cap-drop" in mode
            assert not set(mode) & {
                "/reader",
                "/results",
                "/output",
                "/workspace/cairn-progress",
                "/hub",
                "/proof",
                "/scripts",
                "/vault",
                "/run/docker.sock",
            }
            assert "--bind" not in mode
        prefix = inner.index(str(installer.WORK / "venv"))
        assert inner[prefix - 1] == "--ro-bind"
        assert "/uv" not in inner
        assert outer[outer.index("/hub/db") + 1] == "/ipc"
    with pytest.raises(core.Stop):
        installer.client_sandbox("sender")


@pytest.mark.parametrize(
    "key,bad",
    [
        ("input", "0" * 64),
        ("arm", "B"),
        ("route", "UNKNOWN"),
        ("route", "ABSENT"),
        ("detail", True),
        ("detail", 0),
        ("shown", False),
        ("messages", 1),
        ("handoff", {}),
        ("extra", "label"),
    ],
)
def test_invalid_observation(key, bad):
    subject, obs = observation()
    review.valid(obs, subject, 0)
    with pytest.raises(core.Stop):
        review.valid(obs | {key: bad}, subject, 0)


@pytest.mark.parametrize(
    "key,bad",
    [
        ("size", 0),
        ("size", True),
        ("size", 3673),
        ("size", 299),
        ("view", "unsealed"),
        ("candidates", [["2" * 64, 1]]),
        ("candidates", [[core.sha(b"app/test.py"), -2]]),
        ("candidates", [[core.sha(b"app/test.py"), True]]),
        ("candidates", [[core.sha(b"app/test.py"), 18]] * 2),
    ],
)
def test_invalid_evidence(key, bad):
    subject, obs = observation()
    for kind in ("guided", "handoff"):
        original = copy.deepcopy(obs)
        original[kind][key] = bad
        with pytest.raises(core.Stop):
            review.valid(original, subject, 0)


def test_empty_result_retains_minimum():
    subject, obs = observation()
    obs["handoff"]["candidates"] = []
    obs.update(messages=1, detail=0, shown=0, route="AMBIGUOUS")
    review.valid(obs, subject, 0)
    with pytest.raises(core.Stop):
        review.valid(obs | {"arm": "B"}, subject, 1)
    review.valid(obs | {"arm": "B", "shown": 1}, subject, 1)


def test_limited_evidence_never_approves():
    rows = results()
    report = metrics.table(rows)
    assert (
        report["local_threshold"]
        and not report["third_party_approval"]
        and not report["authorized"]
    )
    assert report["messages"] == 288 and report["detail"] == 108
    assert report["groups"]["G"]["handoff"]["total"]["first"] == 54
    assert report["groups"]["B"]["handoff"]["total"]["negatives"] == 36
    # Only one arm loses first answers. The other arm cannot compensate.
    examples = [row for row in rows if row["arm"] == "B" and row["kind"] == "first"]
    for row in examples[:3]:
        row.update(handoff=0)
    assert metrics.table(rows)["local_threshold"]
    examples[3].update(handoff=0)
    assert not metrics.table(rows)["local_threshold"]
    rows = results()
    absent = next(r for r in rows if r["kind"] == "unknown")
    absent.update(count=1, detail=1, shown=1, messages=2, route="MATCH")
    assert not metrics.table(rows)["local_threshold"]


@pytest.mark.parametrize(
    "key,bad",
    [
        ("guided", -1),
        ("gcount", 9),
        ("gcount", True),
        ("lang", "xx"),
        ("kind", "hidden"),
        ("arm", "B"),
        ("detail", 0),
        ("messages", 1),
        ("line", 0),
        ("count", 4),
        ("shown", True),
        ("size", 3673),
        ("gbytes", -1),
        ("route", "ABSENT"),
        ("extra", 0),
    ],
)
def test_table_stops(key, bad):
    rows = results()
    rows[0][key] = bad
    with pytest.raises(core.Stop):
        metrics.table(rows)


def test_unscheduled_and_missing():
    rows = results()
    for attempt in (rows[1:], rows + [rows[0]], [rows[1]] + rows[1:], list(reversed(rows))):
        with pytest.raises(core.Stop):
            metrics.table(attempt)
    rows[1]["size"] = 3161
    with pytest.raises(core.Stop):
        metrics.table(rows)


def test_unknown_roles_are_blocked():
    with pytest.raises(core.Stop):
        review.collect({"files": {}, "texts": [], "answers": {}})
    assert metrics.rank(["z", "a"], None) == 0
    assert metrics.rank(["a", "b"], "b") == 2
    assert metrics.rank([], "b") == 0


def test_wrong_order_on_even_project_is_not_a_permutation():
    rows = results()
    assert rows[30]["arm"] == rows[0]["arm"] == "G"
    rows[30], rows[31] = rows[31], rows[30]
    with pytest.raises(core.Stop):
        metrics.table(rows)


def test_cannot_extend_original_observation_with_new_records():
    marker = dict(code=review.COLLECTOR, chain=review.CHAIN)
    assert review.recorded_version(marker) == review.COLLECTOR != review.version()
    for bad in (dict(marker, chain=core.ZERO), dict(marker, code=core.ZERO)):
        with pytest.raises(core.Stop):
            review.recorded_version(bad)


def test_published_comparison_and_fixed_build():
    verified = metrics.verify()
    evidence = verified["evidence"]
    exact = core.exact
    exact(evidence["code"], "e29f279f69059c963fe4c34c15ad7108821c5e84dbfcf799bb639a27ab7f65d0")
    exact(evidence["build"], review.build_spec())
    stats = verified["results"]
    assert stats["projections"] == 180 and not stats["authorized"]
    assert not stats["third_party_approval"]
    for arm in "GB":
        for mode in ("guided", "handoff"):
            summary = stats["groups"][arm][mode]
            assert summary["total"]["answers"] == 54
            assert summary["total"]["negatives"] == 36
            for lang in packet.LANGUAGES:
                assert summary["by_language"][lang]["answers"] == 18
                assert summary["by_language"][lang]["negatives"] == 12
            for col in summary["total"]:
                assert sum(x[col] for x in summary["by_kind"].values()) == summary["total"][col]
                assert (
                    sum(x[col] for x in summary["by_language"].values())
                    == summary["total"][col]
                )
    assert (
        verified["observations"]
        == "69af394321e8950a0694d10b109a958f9b4d090344645fd8b06c3a0ff432f148"
    )
    assert stats["local_threshold"]
    for arm in "GB":
        assert stats["groups"][arm]["handoff"]["by_kind"]["long"]["omitted"] == 18
        assert stats["groups"][arm]["guided"]["by_kind"]["unknown"]["false_positive"] == 18
