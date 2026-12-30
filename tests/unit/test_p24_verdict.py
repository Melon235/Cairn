"""Blinding, independent cold regrade and fail-closed recovery."""

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p21.core import Stop, digest, load, raw
from cloud.codex.p24 import assign, material, modify, verdict


def answer(variant, failed=0):
    return dict(
        wheel=digest(variant), answers=digest([variant, failed]), checks=18, failures=failed
    )


@pytest.mark.parametrize(
    "target,selected,fails",
    [
        ("x", "x", 0),
        ("y", "y", 0),
        ("x", None, 1),
        (None, None, 0),
        ("y", "x", 2),
        (None, "x", 1),
    ],
)
def test_compare_to_execution_and_distinguish_miss_from_collateral(
    monkeypatch, target, selected, fails
):
    monkeypatch.setattr(material, "inventory", lambda _: ({}, {"x": {}, "y": {}}))
    pin = dict(current=answer(None), alternatives=[answer("x"), answer("y")])
    package = dict(files={}, target=target)
    actual = answer(selected, fails)
    assert verdict.validate_result(pin, package, selected, actual) == (fails == 0)
    for wrong in [
        dict(failures=fails + 1),
        dict(answers=42),
        dict(wheel=digest("tampered")),
        dict(checks=17),
        dict(secret=5),
    ]:
        with pytest.raises((Stop, TypeError)):
            verdict.validate_result(pin, package, selected, actual | wrong)


def test_anonymous_package_excludes_prior_trace_and_arm(monkeypatch):
    def data(pins, p, role):
        assert role in ("subjects", "labels")
        if role == "subjects":
            return dict(before={"x": "old"}, delta={"x": "new"}, tasks=["sensitive"])
        return dict(tests=[1, 2], targets=["x"])

    monkeypatch.setattr(assign, "data", data)
    files = {"x": "submitted"}
    sample = dict(
        cell=dict(project=1, kind="continue", reader="candidate"),
        payload=dict(
            delta=files, snapshot=digest(verdict.common.hashes(files)), trace="sensitive"
        ),
    )
    assert verdict.packet_for({}, sample) == dict(files=files, tests=[1, 2], target="x")
    sample["payload"]["delta"] = {}
    with pytest.raises(Stop):
        verdict.packet_for({}, sample)


def test_fresh_order_and_recheck_binding(monkeypatch, tmp_path):
    two = tmp_path / "two"
    one = tmp_path / "one"
    one.mkdir(mode=0o700)
    two.mkdir(mode=0o700)
    repeated = []
    monkeypatch.setattr(verdict, "version", lambda: digest(1))
    rows = [dict(cell=dict(project=1), payload=dict(info={"selected": "x"})) for _ in range(4)]
    monkeypatch.setattr(verdict, "packet_for", lambda *args: dict(files={}, target="x"))
    monkeypatch.setattr(material, "inventory", lambda _: ({}, {"x": {}, "y": {}}))
    monkeypatch.setattr(
        material,
        "installed",
        lambda *, files, target, reverse: repeated.append(reverse) or answer(target),
    )
    ids = iter([f"{v:064x}" for v in (1, 3, 6, 5, 11, 12, 14, 15)])
    monkeypatch.setattr(verdict.secrets, "token_hex", lambda _: next(ids))
    args = (rows, {"1": {"alternatives": [answer("x"), answer("y")]}}, digest(2))
    grade = verdict.judge(one, *args, create=True)
    again = verdict.judge(two, *args, first=grade[0], create=True)
    assert verdict.compare_passes(grade, again) == [answer("x")] * 4
    assert verdict.judge(one, *args, create=True) == grade
    assert verdict.judge(two, *args, first=grade[0]) == again
    assert repeated == [False] * 4 + [True] * 4
    with pytest.raises(Stop):
        verdict.compare_passes(grade, (again[0], grade[1], again[2]))
    with pytest.raises(Stop):
        verdict.compare_passes(grade, (again[0], again[1], again[2][1:]))
    with pytest.raises(Stop):
        verdict.judge(two, *args, first=digest("new"))
    path = one / grade[1][0]
    evidence = load(path, private=True)
    evidence["payload"]["result"]["failures"] = 1
    path.write_bytes(raw(evidence))
    with pytest.raises(InvalidSignature):
        verdict.judge(one, *args, create=True)
    path.rename(tmp_path / "lost")
    with pytest.raises(Stop, match="INCOMPLETE"):
        verdict.judge(one, *args, create=True)
    assert len(repeated) == 8


@pytest.mark.parametrize("damage", ["intent", "witness", "hole", "audit", "empty_intent"])
def test_no_reissue_from_incomplete_or_disagreeing_journals(tmp_path, monkeypatch, damage):
    out = tmp_path / "out"
    counter = tmp_path / "witness"
    out.mkdir(mode=0o700)
    counter.mkdir(mode=0o700)
    monkeypatch.setattr(modify, "OUT", out)
    monkeypatch.setattr(modify, "METER", counter)
    monkeypatch.setattr(modify, "version", lambda: digest(3))
    monkeypatch.setattr(assign, "pinned", lambda: {})
    monkeypatch.setattr(assign, "issue", lambda *args: {"prior": None})
    monkeypatch.setattr(assign, "actor", lambda _: type("Run", (), {"session": digest(4)})())
    monkeypatch.setattr(modify, "issue", lambda *args: pytest.fail("duplicate launch"))
    if damage in ("intent", "empty_intent"):
        (out / "01").mkdir(mode=0o700)
        if damage == "intent":
            (out / "01" / "intent").write_bytes(raw({"partial": True}))
    elif damage == "witness":
        (counter / "01").mkdir(mode=0o700)
    elif damage == "hole":
        (out / "03").mkdir(mode=0o700)
    with pytest.raises((Stop, FileNotFoundError)):
        modify.run("checkedit", audit=damage == "audit")


def test_grader_and_controller_match_the_development_freeze():
    from cloud.codex.p24 import policy

    assert verdict.version() == policy.GRADER
    assert modify.version() == policy.CONTROLLER
