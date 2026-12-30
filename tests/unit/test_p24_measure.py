import copy
from itertools import product

import pytest

from cloud.codex.p21.core import Stop, digest, save, sha
from cloud.codex.p23 import common
from cloud.codex.p24 import grade, measure, plan


def row(first, second, third):
    return {
        r: dict(rank=k, files=1 if k == 0 else k, size=350, decoy=0)
        for r, k in zip(plan.READERS, (first, second, third), strict=True)
    } | {"messages": 3, "opened": 1}


@pytest.mark.parametrize("k", [1, 3, 5])
def test_pair_direction_uses_the_same_index_and_cutoff(k):
    vals = [row(*r) for r in product(range(9), repeat=3)]
    for reader in ("guided", "previous"):
        observed = grade.contrast(vals, reader, k)
        assert sum(observed.values()) == 729
        assert observed["gains"] == observed["losses"] == k * (9 - k) * 9
        assert observed["both"] == k * k * 9
    assert grade.compare(vals)["screen"]


def test_abstaining_and_decoy_are_charged_separately():
    views = dict(input=digest("q"), route="ABSENT", messages=1, detail=0)
    for reader, title in zip(plan.READERS, ["target", "other", ""], strict=True):
        views[reader] = dict(size=100, candidates=[[sha(title.encode()), 50]] if title else [])
    value = grade.observation(views, "target", "other")
    result = grade.compare([value])
    assert result["readers"]["guided"]["decoy"] == result["readers"]["guided"]["wrong"] == 1
    assert result["readers"]["candidate"]["empty"] == 1
    assert result["readers"]["candidate"]["wrong"] == 0
    assert result["vs"]["previous"]["first"]["losses"] == 1
    assert not result["screen"]


def test_top_five_and_wrong_lead_gates_are_independent():
    assert not grade.compare([row(4, 7, 0)])["screen"]
    abstain = row(0, 0, 0)
    abstain["previous"].update(files=0)
    assert not grade.compare([abstain])["screen"]
    assert not grade.compare([row(2, 1, 3)])["screen"]
    assert grade.compare([row(3, 3, 1), row(3, 3, 2)])["screen"]


def test_report_cannot_compensate_for_a_losing_scope():
    rows = []
    for p, i, scope, style in plan.long_schedule():
        v = row(1, 1, 2) if scope == "whole" and p == 1 else row(2, 2, 1)
        rows.append(dict(v, project=str(p), case=i, scope=scope, style=style))
    for r in rows:
        if r["scope"] == "whole" and r["project"] != "1":
            r.update(row(1, 1, 1))
    assert grade.compare(rows)["screen"]
    by = grade.describe(rows)
    assert by["limited"]["total"]["screen"] and not by["whole"]["total"]["screen"]
    assert by["whole"]["without"]["1"]["screen"]


def sample():
    key = sha(b"app/main.py")
    m = {"size": 240, "view": digest(1), "candidates": [[key, 65]]}
    return dict(
        input=digest("task"),
        arm="G",
        route="REPORT",
        detail=1,
        messages=3,
        shown=1,
        opened=[[key, sha(b"def run():pass\n"), 1, sha(b"def run():pass")]],
        **{k: copy.deepcopy(m) for k in plan.READERS},
    )


@pytest.mark.parametrize(
    "variant",
    [
        "line",
        "file",
        "content",
        "input",
        "reader",
        "route",
        "bytes",
        "title",
        "extra",
        "messages",
    ],
)
def test_full_projection_and_actual_open_are_bound(variant):
    data = sample()
    files = {"app/main.py": "def run():pass\n"}
    measure.check(data, files, "task", True)
    if variant == "line":
        data["opened"][0][2] = 5
    if variant == "file":
        data["opened"][0][1] = digest(None)
    if variant == "content":
        files["app/main.py"] = "def run(): return 5\n"
    if variant == "input":
        data["input"] = digest("new")
    if variant == "reader":
        data["previous"]["size"] = 7000
    if variant == "route":
        data["route"] = "AMBIGUOUS"
    if variant == "bytes":
        data["candidate"]["size"] = 3673
    if variant == "title":
        data["candidate"]["candidates"][0][0] = digest("unseen")
    if variant == "extra":
        data["guided"]["candidates"] *= 2
    if variant == "messages":
        data["messages"] = 1
    with pytest.raises(Stop):
        measure.check(data, files, "task", True)


def test_unclosed_record_never_starts_another_session(tmp_path, monkeypatch):
    root = tmp_path / "01"
    root.mkdir(mode=0o700)
    job = dict(report=True, texts=["t"] * 3, files={"app/tool.py": "def run():pass"})
    monkeypatch.setattr(common, "OUT", tmp_path)
    monkeypatch.setattr(measure, "identity", lambda: "code")
    monkeypatch.setattr(measure, "batches", lambda _: [((1, "long"), job)])
    monkeypatch.setattr(measure.lab, "session", lambda *_: pytest.fail("reissued"))
    intent = dict(
        mode="old",
        name=[1, "long"],
        index=1,
        code="code",
        job=digest(job),
        previous="0" * 64,
        image="build",
    )
    save(root / "intent", intent)
    with pytest.raises(FileNotFoundError):
        measure.run("old", "build")
    assert [p.name for p in root.iterdir()] == ["intent"]
    with pytest.raises(Stop):
        measure.run("old", "different build")


def test_preobservation_sources_are_still_pinned():
    from cloud.codex.p21.core import file
    from cloud.codex.p24 import lock

    assert measure.source() == lock.READER
    assert measure.identity() == lock.LAB
    assert sha(file(measure.HERE / "grade.py")) == lock.GRADER
    assert plan.manifest() == lock.PLAN
