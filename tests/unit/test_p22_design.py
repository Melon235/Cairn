"""Four independent arms. No averaging across incomplete blocks."""

import copy

import pytest

from cloud.codex.p21.core import Stop
from cloud.codex.p22 import checks, design, factors


def rows():
    return [
        dict(block=n, arm=a, material=design.material(n), score=int(a in "GB"))
        for n, a in design.schedule()
    ]


def test_balanced_orders_and_effects():
    data = rows()
    design.verify_order([(d["block"], d["arm"]) for d in data])
    assert len(data) == 32
    assert len({r["material"] for r in data}) == 8
    stats = design.rollup(data, "score")
    assert stats["complete"]
    assert stats["effects"]["memory_sum"] == {"numerator": 16, "denominator": 16}
    assert stats["effects"]["verification_sum"] == {"numerator": 0, "denominator": 16}
    for interactions in stats["paired"]:
        assert interactions["interaction"] == 0
    for r in data:
        r["score"] = int(r["arm"] == "V")
    assert design.rollup(data, "score")["effects"]["interaction"]["numerator"] == -8


def test_missing_arm_is_not_negative_or_a_complete_contrast():
    data = rows()
    data.pop(1)
    partial = design.rollup(data, "score")
    assert not partial["complete"] and partial["effects"] is None
    assert partial["arms"]["G"] == {"hits": 7, "n": 7}
    with pytest.raises(Stop):
        design.verify_order([(d["block"], d["arm"]) for d in data])


@pytest.mark.parametrize(
    "key,value",
    [("arm", "Z"), ("material", "0" * 64), ("score", True), ("score", -1), ("block", 2)],
)
def test_corrupt_pair(key, value):
    data = rows()
    data[0][key] = value
    with pytest.raises(Stop):
        design.rollup(data, "score")


def test_n_and_v_get_no_approval_or_config_and_same_public_material():
    for n in design.BLOCKS:
        jobs = {a: factors.setup(n, a) for a in design.ARMS}
        for a in "NV":
            assert set(jobs[a]) == {"run", "initial", "update"}
        for a in "GB":
            assert jobs[a]["approval"]["line"].endswith(a.lower())
            assert bool(jobs[a]["approval"]["primary"]) == design.block(n)["clear"]
        for a in design.ARMS:
            assert jobs[a]["initial"] == jobs["N"]["initial"]
            assert jobs[a]["update"] == jobs["N"]["update"]
        assert len({job["run"]["session"] for job in jobs.values()}) == 4


@pytest.mark.parametrize("fault", ["example", "extra", "edit", "other"])
def test_arbitrary_source_never_passes_to_probe(fault):
    n = 4
    target = design.path(design.block(n)["name"])
    content = checks.candidate(n, target, True)
    assert checks.validate(n, content) == target
    assert not checks.expected_probe(n, content)["passed"]
    bad = copy.deepcopy(content)
    if fault == "edit":
        bad[target] += "\nprint('not approved')\n"
    elif fault == "extra":
        bad["setup.py"] = ""
    elif fault == "other":
        bad["app/other.py"] = bad.pop(target)
    else:
        bad["check/example.json"] = "[]"
    with pytest.raises((Stop, ValueError)):
        checks.validate(n, bad)


def test_unload_and_probe_shape():
    msg = dict(request="5" * 64, op="end", tools=["read"], size=100, visible=False)
    assert factors.inspect_posts([msg], ["read"], False, []) == 1
    for bad in [
        dict(msg, visible=True),
        dict(msg, tools=["read", "cairn_read"]),
        dict(msg, size=131073),
    ]:
        with pytest.raises(Stop):
            factors.inspect_posts([bad], ["read"], False, [])


def test_exact_cli_output_commitment(monkeypatch):
    from types import SimpleNamespace

    n = 1
    p = design.path(design.block(n)["name"])
    content = checks.candidate(n, p, True)
    outputs = iter([False, True, True, True, False])

    def fixture(*args, **kwargs):
        stdout = b'{"eligible": true}\n' if next(outputs) else b'{"eligible": false}\n'
        return SimpleNamespace(returncode=0, stdout=stdout, stderr=b"")

    monkeypatch.setattr(checks.subprocess, "run", fixture)
    assert checks.probe(n, content) == checks.expected_probe(n, content)
