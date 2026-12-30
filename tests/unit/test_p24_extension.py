"""A failed local allocation is conserved and is not a license to resend a session."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from cloud.codex.p21.core import Stop, digest, save
from cloud.codex.p23 import common
from cloud.codex.p24 import extension as control
from cloud.codex.p24 import plan
from cloud.codex.p24 import retirement as record


@pytest.fixture()
def sample(tmp_path, monkeypatch):
    # Small paired roots. Never exercise a real controller or exchange in a unit test.
    a, b = tmp_path / "output", tmp_path / "meter"
    a.mkdir(mode=0o700)
    b.mkdir(mode=0o700)
    for p in [a, b]:
        for n in record.positions(record.PREFIX):
            (p / n).mkdir(mode=0o700)
    monkeypatch.setattr(control.modify, "OUT", a)
    monkeypatch.setattr(control.modify, "METER", b)
    monkeypatch.setattr(control, "tranche", lambda: digest("new"))
    monkeypatch.setattr(
        control.assign, "actor", lambda job: SimpleNamespace(session=job["session"])
    )
    job = dict(session=digest("session"))
    claim = dict(
        cell=dict(number=79, arm="G"),
        code=digest("new"),
        reserve=plan.RESERVE,
        spent=record.SPENT,
        session=job["session"],
        job=digest(job),
    )
    return a / "79", b / "79", claim, job


def test_extra_reserve_survives_supplement(monkeypatch):
    amounts = []
    monkeypatch.setattr(control.witness, "guard", lambda n: amounts.append(n) or plan.RESERVE)
    assert control.more(1234) == plan.RESERVE
    assert amounts == [plan.RESERVE + 1234, 1234]


@pytest.mark.parametrize(
    "where",
    ["old", "old_code", "in_flight", "orphan", "other", "gap", "changed", "cost", "missing"],
)
def test_will_not_dispatch_old_or_unbalanced_work(sample, where, monkeypatch):
    folder, counter, claim, job = sample
    control.permit(folder, claim, job)
    if where == "old":
        claim["cell"]["number"] = 78
    elif where == "old_code":
        claim["code"] = control.policy.CONTROLLER
    elif where == "in_flight":
        folder.mkdir()
    elif where == "orphan":
        counter.mkdir()
    elif where == "other":
        (folder.parent / "81").mkdir()
    elif where == "gap":
        (counter.parent / "58").rmdir()
    elif where == "changed":
        job["session"] = digest("other")
    elif where == "cost":
        claim["spent"] = plan.BUDGET
    elif where == "missing":
        claim["reserve"] = 0
    monkeypatch.setattr(control.lab, "session", lambda *_: pytest.fail("unreachable"))
    with pytest.raises(Stop):
        control.deliver(folder, claim, job)


@pytest.mark.parametrize("fault", ["database", "image", "race", "after_open"])
def test_failure_before_first_message_never_creates_two_claims(sample, monkeypatch, fault):
    folder, counter, claim, job = sample
    starts = []

    @contextmanager
    def provision(role):
        starts.append(role)
        if fault == "database":
            raise OSError
        if fault == "race":
            counter.mkdir()
        yield None, ({} if fault == "image" else control.lock.IMAGE)

    @contextmanager
    def begin(value):
        counter.mkdir()
        yield "opened", None

    monkeypatch.setattr(control.lab, "session", provision)
    monkeypatch.setattr(control.witness, "live", begin)

    def stop(*args):
        raise OSError

    monkeypatch.setattr(control.modify, "phase", stop)
    with pytest.raises((OSError, Stop)):
        control.deliver(folder, claim, job)
    assert folder.exists() == (fault == "after_open")
    if fault == "after_open":
        assert sorted(p.name for p in folder.iterdir()) == ["intent", "opening"]
        with pytest.raises(Stop):
            control.deliver(folder, claim, job)
    assert starts == ["memory"]


@pytest.mark.parametrize("fault", ["message", "other", "member", "source", "ok"])
def test_specific_retirement_must_be_opening_only(sample, monkeypatch, fault):
    folder, counter, claim, job = sample
    for d in (folder, counter):
        d.mkdir(mode=0o700)
    claim.update(previous=record.PREFIX_TAIL, last_witness=record.PREFIX_METER)
    origin = digest(claim)
    note = common.attested("p24-counter", dict(index=0, previous=origin, value=claim))
    save(folder / "intent", claim)
    save(folder / "opening", digest(note))
    save(counter / "00", note)
    if fault == "member":
        save(folder / "payload", {})
    if fault == "message":
        save(counter / "01", {})
    monkeypatch.setattr(record, "CLAIM", digest("old") if fault == "other" else origin)
    monkeypatch.setattr(record, "OPEN", digest("other") if fault == "source" else digest(note))
    if fault == "ok":
        assert record.opening(folder, counter, claim) == job["session"]
    else:
        with pytest.raises(Stop):
            record.opening(folder, counter, claim)


def test_stopped_identity_remains_excluded_from_supplement():
    from cloud.codex.p21.core import load
    from cloud.codex.p24 import amendment, assign, material, policy

    retired = load(material.HERE / "retired.json")
    assert digest(retired) == amendment.RETIRED
    assert common.attest("p24-retired", retired) == record.fixed()
    assert control.tranche() != policy.CONTROLLER
    initial = set()
    after = set()
    for n, triple in enumerate(plan.edits(), 1):
        cell = assign.cell("edits", n, triple)
        initial.add(digest(["p24-offline", policy.CONTROLLER, cell]))
        if n > record.PREFIX:
            after.add(digest(["p24-offline", control.tranche(), cell]))
    assert len(initial) == 96 and len(after) == 18 and initial.isdisjoint(after)


def test_joint_checkpoint_and_initial_prefixes():
    from cloud.codex.p21.core import load
    from cloud.codex.p24 import amendment, material

    cert = load(material.HERE / "checkpoints.json")
    assert digest(cert) == "bdd318779303205b653400f1a3d6ce7e273869e732121fba22798ec7c7c31676"
    note = common.attest("p24-continuation", cert)
    assert note["retired"] == amendment.RETIRED
    assert tuple(digest(t) for t in note["prefixes"]) == record.CUTS
    assert note["runs"]["positions"] == 96
    assert note["runs"]["supplement"] == control.tranche()
    assert note["runs"]["held"] == plan.RESERVE
    assert control.more(note["runs"]["shadow"]) == plan.RESERVE
