import copy

import pytest

from cloud.codex.p20.p21 import costs
from cloud.codex.p21 import calibration, packet
from cloud.codex.p21.core import Stop, digest, save
from cloud.codex.p23 import common, counter, custody, demo, pipeline, series


def transcript(arm):
    phases = {
        "locate": ["read", "read", "end"],
        "first": ["read", "read", "write", "write", "end"],
    }
    if arm in "GB":
        phases["locate"] = ["cairn_read", "read", *phases["locate"]]
    if arm in "VB":
        phases["revise"] = phases["first"]
    return [
        dict(
            phase=phase,
            index=i,
            request=digest([phase, i]),
            bytes=256,
            reply=digest(tool),
            out=70,
            tool=tool,
            tools=counter.allowed(arm, phase),
            visible=phase == "locate" and arm in "GB",
        )
        for phase, names in phases.items()
        for i, tool in enumerate(names, 1)
    ]


@pytest.mark.parametrize("arm,count", [("N", 8), ("G", 10), ("V", 13), ("B", 15)])
def test_four_counters(arm, count):
    rows = transcript(arm)
    meter = counter.meter(arm, rows)
    assert meter["messages"] == count
    assert meter["actual_nusd"] == meter["provider_requests"] == 0
    assert meter["shadow_nusd"] == count * (256 * 300 + 70 * 1200)
    for other in "NGVB":
        if (arm, other) in {("N", "V"), ("G", "B")}:
            # A passing external check requires no revision. Only its separate
            # receipt, never a message count, attests that it ran.
            assert counter.meter(other, rows) == meter
        elif other != arm:
            with pytest.raises(Stop):
                counter.meter(other, rows)


@pytest.mark.parametrize(
    "field,value",
    [
        ("request", digest(["locate", 2])),
        ("bytes", True),
        ("out", 2049),
        ("bytes", 131073),
        ("tool", "cairn_read"),
        ("phase", "revise"),
        ("index", 0),
        ("tools", ["read", "bash"]),
        ("visible", True),
    ],
)
def test_reject_meter_drift(field, value):
    events = transcript("N")
    events[0][field] = value
    with pytest.raises(Stop):
        counter.meter("N", events)


def test_missing_events_and_both_aggregate_limits():
    seq = transcript("B")
    with pytest.raises(Stop):
        counter.meter("B", seq[:-1])
    with pytest.raises(Stop, match="COUNT"):
        counter.meter("B", seq * 2)
    with pytest.raises(Stop, match="QUOTA"):
        counter.meter("B", [dict(e, out=2048) for e in seq])


def test_exact_reserve_applies_also_to_last_slot():
    practice = calibration.SUBLIMIT - costs.RESERVE
    previous = calibration.SUBLIMIT
    study = costs.LIMIT - costs.PEAK_OBSERVED - previous - costs.RESERVE
    assert counter.guard("practice", practice, 0) == costs.RESERVE
    assert counter.guard("study", study, previous) == costs.RESERVE
    for batch, n, prior in [
        ("practice", practice + 1, 0),
        ("study", study + 1, previous),
        ("practice", None, 0),
        ("study", 1, True),
        ("study", 0, previous + 1),
        ("practice", 0, 1),
        ("real", 0, 0),
    ]:
        with pytest.raises(Stop):
            counter.guard(batch, n, prior)


def test_witness_chain_bound_to_one_position_and_key(tmp_path):
    claim = dict(claim="fresh")
    events = transcript("V")
    key, pub = common.keypair()
    prior = digest(claim)
    for index, val in enumerate([claim, *events, {"close": True}]):
        frame = dict(index=index, previous=prior, value=val)
        doc = dict(payload=frame, public=pub, signature=common.signature(key, "witness", frame))
        save(tmp_path / f"{index:02}", doc)
        prior = digest(doc)
    assert counter.verify_record(tmp_path, claim, events, {"close": True}) == prior
    with pytest.raises(Stop):
        counter.verify_record(tmp_path, claim, events, {"close": False})
    with pytest.raises(Stop):
        counter.verify_record(tmp_path, {"claim": "old"}, events, {"close": True})
    with pytest.raises(Stop):
        counter.verify_record(tmp_path, claim, events[:-1], {"close": True})


def job():
    files, brief, fixture, _ = demo.example()
    cell = dict(batch="four", number=1, arm="G", project=7, step=1, scope="M")
    return dict(
        identity=digest(brief),
        cell=cell,
        brief=brief,
        history=[],
        seed=files,
        text=custody.messages(brief),
    ), fixture


def test_current_manifest_and_business_material_identical():
    info, _ = job()
    keys = set()
    for arm in "NGVB":
        info["cell"]["arm"] = arm
        keys.add(series.describe(info)["material"])
    assert len(keys) == 1
    assert series.step(info["brief"]) == "app/depot/desk.py"
    info["brief"]["request"] += " ."
    with pytest.raises(Stop):
        series.describe(info)


def test_failed_tree_retained_but_no_priority_and_no_foreign_prefix():
    j, fixture = job()
    files = series.inputs(j["seed"], j["brief"], [])
    path = series.step(j["brief"])
    delta = {path: fixture["first"], packet.SPECIMEN: fixture["test"]}
    entry = dict(
        cell=copy.deepcopy(j["cell"]),
        brief=j["brief"],
        delta=delta,
        passed=False,
        start=digest(common.hashes(files)),
        end=digest(common.hashes(files | delta)),
        commit="1" * 40,
    )
    j["history"] = [entry]
    j["cell"].update(step=2, number=5)
    assert series.describe(j)["snapshot"] == entry["end"]
    assert pipeline.prior(j)["primary"] is None
    entry["passed"] = True
    assert pipeline.prior(j)["primary"] == path
    for item in [dict(arm="B"), dict(step=2), dict(project=4), dict(batch="study")]:
        bad = copy.deepcopy(j)
        bad["history"][0]["cell"].update(item)
        with pytest.raises(Stop):
            series.describe(bad)
    entry["delta"][path] += "#"
    with pytest.raises(Stop):
        series.describe(j)


def test_auxiliary_writes_have_no_extra_path():
    j, _ = job()
    with pytest.raises(Stop):
        series.restrict({"../oops": "x", packet.SPECIMEN: "{}"}, series.step(j["brief"]))
