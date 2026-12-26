"""Pre-start transition tests. Only ephemeral keys, a bare local origin and loopback HTTP."""

import json
import multiprocessing
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p15 import claim, identity
from cloud.codex.p15 import registration as old
from cloud.codex.p15b import admission, provider, registry
from cloud.codex.p15b.attest import once, status
from cloud.codex.p15c import guard, inventory, proof
from evaluation.development.flash.construction.trial.base import digest, encode, sha

from .p15b_case import FIXTURE, endpoint

git = claim.git
REJECT = (ValueError, PermissionError, FileNotFoundError, subprocess.CalledProcessError)


def fixture_files(root, tmp, monkeypatch):
    archive = tmp / "logs"
    directory = archive / "cairn-cloud.00000000"
    directory.mkdir(parents=True, mode=0o700)
    monkeypatch.setattr(inventory, "ARCHIVE", archive)
    for name in old.AUDITED:
        (directory / name).write_text(name)
    monkeypatch.setattr(old, "AUDITED", {k: sha(k.encode()) for k in old.AUDITED})
    for i in range(11):
        d = root / "reports" / (("cloud03b" if i < 7 else "rehearsal") + f".{i:08d}")
        d.mkdir(mode=0o700)
        if i < 7:
            files = ["out.log"]
        else:
            files = [
                "controller.log",
                "bridge.log",
                "controls.log" if i < 9 else "rehearse.log",
            ]
        for name in files:
            (d / name).write_text(
                name + str(i) if name in ("bridge.log", "controller.log") else str(i)
            )
    for owner, attr, values in (
        (old, "SEAL", {"controls.log": 7, "rehearse.log": 9}),
        (registry, "CERT", {"controls": 0, "rehearsal": 1}),
    ):
        f = tmp / attr
        f.write_text(
            encode(
                dict(
                    payload=dict(evidence={k: sha(str(i).encode()) for k, i in values.items()})
                )
            )
        )
        monkeypatch.setattr(owner, attr, f)
    monkeypatch.setattr(inventory, "CUTOFF", int(time.time()) + 10)
    original, snapshot = inventory.inventory(root)
    monkeypatch.setattr(inventory, "INVENTORY", snapshot)
    return original


@pytest.fixture
def case(tmp_path, monkeypatch):
    assert not identity.ROOT.exists() and Path("/tmp").is_mount()
    assert not set(os.environ).intersection({"DEEPSEEK_API_KEY", "HTTPS_PROXY", "CAIRN_DSN"})
    assert tmp_path.is_relative_to("/tmp")
    os.umask(0o077)
    root = tmp_path / "state"
    monkeypatch.setattr(identity, "ROOT", root)
    identity.initialize()
    parent, descriptor = identity.local()
    source = fixture_files(root, tmp_path, monkeypatch)
    record = old.read(registry.PUBLIC)
    child = registry.Ed25519PrivateKey.from_private_bytes(
        registry.HKDF(
            algorithm=registry.hashes.SHA256(),
            length=32,
            salt=bytes.fromhex(registry.ANCHOR),
            info=registry.VERSION.encode(),
        ).derive(parent.private_bytes_raw())
    )
    record["identity"] = dict(
        instance=descriptor["instance"], public=child.public_key().public_bytes_raw().hex()
    )
    anchor = tmp_path / "test-anchor"
    anchor.write_text(encode(dict(identity=descriptor)))
    monkeypatch.setattr(old, "PUBLIC", anchor)
    monkeypatch.setattr(registry, "authority", lambda: descriptor["public"])
    monkeypatch.setattr(proof, "pinned", lambda public_only: record)
    monkeypatch.setattr(inventory, "observed", lambda after: digest("second test host"))
    path = tmp_path / "clone"
    path.mkdir()
    monkeypatch.chdir(path)
    git("init", "-q", "-b", "codex/cairn-p1")
    git("config", "user.name", "Offline")
    git("config", "user.email", "offline@example.invalid")
    (path / admission.FILE).parent.mkdir(parents=True)
    (path / admission.FILE).write_text(encode(record))
    git("add", admission.FILE)
    git("commit", "-qm", "synthetic 03b")
    remote = str(tmp_path / "bare.git")
    git("clone", "--bare", "-q", str(path), remote)
    git("remote", "add", "origin", remote)
    monkeypatch.setattr(claim, "ORIGIN", remote)
    monkeypatch.setattr(admission, "ORIGIN", remote)
    monkeypatch.setattr(proof, "BASE", claim.remote())
    for item in proof.executors():
        (path / item).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(proof.ROOT / item, path / item)
    (path / proof.DOC).write_text("offline only")
    (path / proof.PREFIX / "chain").mkdir()
    monkeypatch.setattr(proof, "ROOT", path)
    monkeypatch.setattr(guard, "ROOT", path)
    monkeypatch.setattr(proof, "HERE", path / proof.PREFIX)
    git("add", *sorted(proof.code_paths()))
    return root, record, source


def migrate():
    before = claim.remote()
    cert = guard.certify(before)
    assert claim.remote() == before
    git("add", proof.PREFIX + "chain")
    git("commit", "-qm", "test offline transition")
    git("push", "-q", "origin", "HEAD:" + claim.REF)
    head = claim.remote()
    assert guard.verify(head, cert, False)[0] == head
    return head, cert


def test_chain_and_old_gate(case, monkeypatch):
    root, record, source = case
    saved = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
    with monkeypatch.context() as m:
        m.setattr(identity, "boot", lambda: b"x" * 32)
        with pytest.raises(PermissionError, match="Boot changed"):
            identity.local()
    with monkeypatch.context() as m:
        m.setattr(inventory, "observed", lambda after: source)
        with pytest.raises(ValueError):
            guard.certify(claim.remote())
    head, cert = migrate()
    with pytest.raises(ValueError):
        guard.certify(head)
    first = inventory.observed(0)
    monkeypatch.setattr(inventory, "observed", lambda after: digest("third test host"))
    with pytest.raises(ValueError):
        guard.verify(head, cert, False)
    new, second = migrate()
    assert proof.lineage(record, new, source)[:2] == (2, second)
    with pytest.raises(ValueError):
        guard.verify(new, cert, False)
    monkeypatch.setattr(inventory, "observed", lambda after: first)
    with pytest.raises(ValueError):
        guard.certify(new)
    assert {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()} == saved
    assert status.status(root) == {"state": "UNUSED"}


@pytest.mark.parametrize(
    "target", ["authority", "runner", "spent", "target", "parent", "permission"]
)
def test_attestation_cannot_be_repurposed(case, target):
    root, record, origin = case
    migrate()
    link = json.loads(Path(proof.filename(1)).read_bytes())
    data = link["authority"]["payload"]
    if target in ("authority", "runner"):
        link[target]["signature"] = "00" * 64
    elif target == "spent":
        data["zero"]["spent_nusd"] = 1
    elif target == "target":
        data["destination"] = digest("substitute")
    elif target == "parent":
        data["parent"] = "0" * 40
    else:
        data["authorizes_launch"] = True
    with pytest.raises((ValueError, InvalidSignature)):
        proof.verify_link(link, record, 1, proof.BASE, proof.REGISTRATION, origin, {origin})
    assert not (root / "started").exists()


@pytest.mark.parametrize(
    "indicator",
    [
        "started",
        "consumed",
        "leases/001.json",
        "batch/relay/1/1.hold",
        "reports/permit",
        "reports/balance-03b.attempt",
        "reports/balance-03b.json",
        "reports/balance-03c.json",
        "reports/unknown",
        "batch/receipts.json",
        "reports/lease",
        "authorized.sha",
    ],
)
def test_prior_state(case, indicator):
    root, _, _ = case
    target = root / indicator
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"prior")
    with pytest.raises(REJECT):
        guard.certify(proof.BASE)
    assert target.read_bytes() == b"prior" and not Path(proof.filename(1)).exists()


@pytest.mark.parametrize(
    "fault", ["missing", "link", "signer", "private", "remote", "edited", "consumption"]
)
def test_drift(case, fault):
    root, record, source = case
    head, cert = migrate()
    if fault == "missing":
        (root / "reports/cloud03b.00000000/out.log").unlink()
    elif fault == "link":
        os.link(root / "instance", root.parent / "copy")
    elif fault == "signer":
        record["identity"]["public"] = "ff" * 32
    elif fault == "private":
        (root / "identity").write_bytes(os.urandom(32))
    elif fault == "remote":
        other = git("commit-tree", git("rev-parse", "HEAD^{tree}"), "-p", head, "-m", "changed")
        git("push", "-q", "origin", other + ":" + claim.REF)
    elif fault == "edited":
        (proof.HERE / "guard.py").write_text("edited")
    else:
        Path(claim.MARKER).parent.mkdir(exist_ok=True)
        Path(claim.MARKER).write_text("prior")
        git("add", claim.MARKER)
        git("commit", "-qm", "consumed")
        git("rm", "-q", claim.MARKER)
        git("commit", "-qm", "remove marker in fixture")
        git("push", "-q", "origin", "HEAD:" + claim.REF)
        head = claim.remote()
    with pytest.raises(REJECT):
        guard.verify(head, cert, False)


def test_account_interlock(case, tmp_path, monkeypatch):
    root, record, source = case
    head, cert = migrate()
    with pytest.raises(REJECT):
        guard.verify(head, cert, True)
    with endpoint(
        tmp_path, monkeypatch, lambda *args: pytest.fail("Unexpected inference")
    ) as posts:
        guard.account_once(head, cert, FIXTURE)
        assert not posts
    actual = claim.remote()
    assert git("diff", "--stat", head, actual) == "" and actual != head
    monkeypatch.setattr(provider, "request", lambda *a: pytest.fail("Repeated account request"))
    assert guard.verify(head, cert, True)[3] == guard.verify(head, cert, True)[3]
    with pytest.raises(REJECT):
        guard.account_once(head, cert, FIXTURE)
    with pytest.raises(REJECT):
        guard.certify(actual)
    monkeypatch.setattr(inventory, "observed", lambda after: digest("new host after account"))
    with pytest.raises(REJECT):
        guard.verify(head, cert, True)
    assert not (root / "started").exists()


@pytest.mark.parametrize("failure", ["transport", "coverage", "push"])
def test_interruption_stays_frozen(case, monkeypatch, failure):
    root, _, _ = case
    head, cert = migrate()
    sent = []

    def probe(_):
        sent.append(1)
        if failure == "transport":
            raise OSError
        return True, False

    monkeypatch.setattr(once, "check_only", probe)
    if failure == "push":
        original = guard.git

        def interrupted(*args, **kw):
            if args[0] == "push":
                raise OSError
            return original(*args, **kw)

        monkeypatch.setattr(guard, "git", interrupted)
    with pytest.raises((ValueError, OSError)):
        guard.account_once(head, cert, FIXTURE)
    with pytest.raises(REJECT):
        guard.account_once(head, cert, FIXTURE)
    with pytest.raises(REJECT):
        guard.verify(head, cert, True)
    assert len(sent) == (0 if failure == "push" else 1)
    assert (root / "reports" / inventory.ATTEMPT).exists()


def test_two_processes(case, monkeypatch):
    root, _, _ = case
    head, cert = migrate()
    ctx = multiprocessing.get_context("fork")
    entered, release = ctx.Event(), ctx.Event()

    def only_once(token):
        entered.set()
        assert release.wait(20)
        return True, True

    monkeypatch.setattr(once, "check_only", only_once)
    first = ctx.Process(target=guard.account_once, args=(head, cert, FIXTURE))
    first.start()
    try:
        assert entered.wait(20)
        with pytest.raises(BlockingIOError):
            guard.account_once(head, cert, FIXTURE)
        with pytest.raises(BlockingIOError):
            guard.certify(head)
        assert status.status(root) == {"state": "PREPARING"}
    finally:
        release.set()
        first.join(20)
    assert first.exitcode == 0
    assert guard.verify(head, cert, True)[3]


def test_admission_after_coverage_is_still_single_use(case, monkeypatch):
    from cloud.codex.p15c import entry

    root, _, _ = case
    head, cert = migrate()
    monkeypatch.setattr(once, "check_only", lambda _: (True, True))
    guard.account_once(head, cert, FIXTURE)
    actual, record, (_, key), signed = guard.verify(head, cert, True)
    assert signed and actual != head
    with admission.start(root, actual, record, key) as (_, marker):
        assert claim.remote() == marker
        assert git("diff", "--name-only", actual, marker) == claim.MARKER
        assert status.status(root)["state"] == "RUNNING"
    assert status.status(root)["state"] == "START_CONSUMED"
    monkeypatch.setattr(inventory, "observed", lambda after: digest("fourth test host"))
    with pytest.raises(REJECT):
        guard.verify(head, cert, True)
    with pytest.raises(REJECT):
        entry.inspect()
    with pytest.raises(REJECT):
        guard.certify(actual)
    assert claim.remote() == marker


def test_unsigned_or_old_head_never_enters_batch(case, monkeypatch):
    from cloud.codex.p15c import entry

    root, _, _ = case
    head, cert = migrate()
    monkeypatch.setattr(provider, "serve", lambda *a: pytest.fail("Attempted egress"))
    monkeypatch.setattr(provider, "request", lambda *a: pytest.fail("Attempted request"))
    with pytest.raises(REJECT):
        entry.execute(head, cert, FIXTURE)
    with pytest.raises(REJECT):
        guard.account_once(proof.BASE, cert, FIXTURE)
    with pytest.raises(REJECT):
        guard.account_once(head, "0" * 64, FIXTURE)
    assert status.status(root) == {"state": "UNUSED"}
    assert not (root / "reports" / inventory.ATTEMPT).exists()


def test_tampered_coverage_never_arms(case, monkeypatch):
    root, _, _ = case
    head, cert = migrate()
    monkeypatch.setattr(once, "check_only", lambda _: (True, True))
    guard.account_once(head, cert, FIXTURE)
    report = root / "reports" / inventory.COVERAGE
    doc = json.loads(report.read_text())
    doc["signature"] = "00" * 64
    report.write_text(encode(doc))
    with pytest.raises(InvalidSignature):
        guard.verify(head, cert, True)
    with pytest.raises(REJECT):
        guard.account_once(head, cert, FIXTURE)
