"""No production state. Reuse the isolated 03c fixture and its local bare remote."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p15 import claim
from cloud.codex.p15b import admission, provider
from cloud.codex.p15b.attest import once, status
from cloud.codex.p15c import guard, inventory
from cloud.codex.p15d import checkpoint, entry, witness
from evaluation.development.flash.construction.trial.base import digest

from .p15c_case import case as case
from .p15c_case import migrate

git = claim.git


def sample():
    ns = (inventory.CUTOFF + 100) * 10**9
    return [
        dict(birth=ns, ctime=ns + 1, mtime=ns - 101 * 10**9),
        dict(birth=ns + 1, ctime=ns + 5, mtime=ns + 5),
        dict(birth=ns + 2, ctime=ns + 3, mtime=ns + 3),
        dict(birth=ns + 5, ctime=ns + 6, mtime=ns + 6),
    ]


def test_transition():
    checkpoint_time = inventory.CUTOFF + 100
    witness.transition(sample(), checkpoint_time, checkpoint_time)
    with pytest.raises(ValueError):
        witness.transition(sample(), checkpoint_time + 1, checkpoint_time)
    with pytest.raises(ValueError):
        witness.transition(sample(), checkpoint_time, checkpoint_time + 1)


@pytest.mark.parametrize(
    "n,field",
    [
        (0, "ctime"),
        (0, "mtime"),
        (0, "birth"),
        (1, "birth"),
        (1, "ctime"),
        (1, "mtime"),
        (2, "mtime"),
        (2, "ctime"),
        (2, "birth"),
        (3, "birth"),
        (3, "ctime"),
        (3, "mtime"),
    ],
)
def test_metadata_drift(n, field):
    layout = sample()
    layout[n][field] += 10**12
    with pytest.raises(ValueError):
        witness.transition(layout, inventory.CUTOFF + 100, inventory.CUTOFF + 100)


def commit(paths):
    git("add", *paths)
    git("commit", "-qm", "test append")
    git("push", "-q", "origin", "HEAD:" + claim.REF)
    return claim.remote()


@pytest.fixture
def repair(case, monkeypatch):
    root, record, source = case
    review, cert = migrate()
    monkeypatch.setattr(once, "check_only", lambda _: (True, True))
    guard.account_once(review, cert, "fixture")
    monkeypatch.setattr(once, "check_only", lambda _: pytest.fail("Repeated check"))
    monkeypatch.setattr(provider, "request", lambda *a: pytest.fail("Unexpected request"))
    barrier = claim.remote()
    fake = digest("synthetic overlay")

    # tmpfs does not copy up. Substitute only the host observation here.
    def material(p, when):
        assert p == root
        return inventory.check(p, True), fake

    monkeypatch.setattr(witness, "material", material)
    for name, value in dict(REVIEW=review, CERT=cert, BARRIER=barrier, WITNESS=fake).items():
        monkeypatch.setattr(checkpoint, name, value)
    for name in checkpoint.FILES:
        p = Path(name)
        p.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(checkpoint.ROOT / p, p)
    monkeypatch.setattr(checkpoint, "ROOT", Path.cwd())
    code = commit(sorted(checkpoint.FILES))
    mark = checkpoint.seal(code)
    head = commit([checkpoint.PUBLIC])
    assert checkpoint.verify(head, mark)[3]
    assert status.status(root) == dict(state="UNUSED")
    return root, record, head, mark


def test_same_run_and_no_second_start(repair):
    root, record, head, mark = repair
    _, _, key, _ = checkpoint.verify(head, mark)
    with admission.start(root, head, record, key) as (_, marker):
        assert claim.remote() == marker
    assert status.status(root)["state"] == "START_CONSUMED"
    with pytest.raises((ValueError, PermissionError)):
        checkpoint.verify(head, mark)
    assert claim.remote() == marker


@pytest.mark.parametrize(
    "drift",
    [
        "signature",
        "receipt",
        "unrecorded",
        "boot",
        "proof",
        "digest",
        "prior_start",
        "local",
        "foreign",
        "witness",
    ],
)
def test_refuse_after_drift(drift, repair, monkeypatch):
    root, record, head, mark = repair
    if drift == "signature":
        envelope = checkpoint.old.read(Path(checkpoint.PUBLIC))
        envelope["runner"]["signature"] = "00" * 64
        with pytest.raises(InvalidSignature):
            checkpoint.signatures(record, envelope["authority"]["payload"], envelope)
        return
    if drift == "receipt":
        (root / "reports" / inventory.COVERAGE).unlink()
    if drift == "unrecorded":
        (root / "reports" / "other.attempt").write_bytes(b"")
    if drift == "boot":
        monkeypatch.setattr(inventory, "observed", lambda after: digest("later boot"))
    if drift == "proof":
        Path(checkpoint.PUBLIC).write_text("{}")
    if drift == "digest":
        mark = "0" * 64
    if drift == "prior_start":
        (root / "started").write_bytes(b"")
    if drift == "local":
        Path("cloud/codex/p15d/entry.py").write_text("")
    if drift == "foreign":
        Path("foreign").write_text("unexpected")
        head = commit(["foreign"])
    if drift == "witness":
        monkeypatch.setattr(checkpoint, "WITNESS", "0" * 64)
    with pytest.raises((ValueError, OSError, subprocess.CalledProcessError)):
        checkpoint.verify(head, mark)
    assert not (root / "batch").exists()


def test_no_balance_mode(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["entry", "--approved-once", "unused", "unused"])
    monkeypatch.setattr(entry, "protect", lambda: None)
    monkeypatch.setattr(once, "check_only", lambda _: pytest.fail("No balance allowed"))
    with pytest.raises(PermissionError):
        entry.main()
