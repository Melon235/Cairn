"""Only in the disconnected Cloud suite. Keys, git origins and replies are local fixtures."""

import io
import json
import os
import socket
import subprocess
import tempfile
import time
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15 import claim, gate, identity, registration, session, tls
from evaluation.development.flash.construction.trial import host, ledger, protocol, tickets
from evaluation.development.flash.construction.trial.base import baseline, digest, encode
from evaluation.development.flash.construction.trial.runner import finished

from .dsh_transport import respond


@pytest.fixture(autouse=True)
def disconnected():
    assert not identity.ROOT.exists()
    assert not {"DEEPSEEK_API_KEY", "HTTPS_PROXY", "OPENAI_API_KEY"} & os.environ.keys()
    assert not any(
        Path(p).exists() for p in ("/run/docker.sock", "/run/cairn-report", "/run/cairn-pg")
    )
    assert {name for _, name in socket.if_nameindex()} == {"lo"}


@pytest.fixture
def signer():
    return Ed25519PrivateKey.generate()


def make_lease(kind="loopback", **kwargs):
    slot = ledger.SCHEDULE[0]
    data = dict(
        open=True,
        transport=kind,
        held=ledger.CAP,
        position=1,
        attempt=1,
        slot=ledger.name(slot),
        deadline=time.time_ns() // 1000000 + 1200000,
        previous_nusd=0,
        contract=digest("disconnected fixture"),
        prior=ledger.ZERO,
    )
    return {**data, **kwargs}


def relay(tmp_path, signer, lease, transport):
    slot = ledger.SCHEDULE[0]
    return gate.Gate(
        tmp_path / "receipts",
        signer,
        lease,
        slot,
        tickets.prompt(slot["feature"], slot["stage"]),
        lease["contract"],
        transport,
    )


def response():
    fake = Mock(wfile=io.BytesIO())
    respond(fake, 1, [], "Local test complete.")
    return fake.wfile.getvalue()


@pytest.fixture
def scripted(tmp_path, signer):
    transport = Mock(kind="loopback")
    transport.exchange.return_value = (200, "text/event-stream", response())
    r = relay(tmp_path, signer, make_lease(), transport)
    data = dict(
        model="deepseek-flash",
        stream=True,
        max_tokens=2048,
        thinking={"type": "disabled"},
        tools=[{"name": t} for t in r.spec["tools"]],
        messages=[dict(role="user", content=[dict(type="text", text=r.spec["prompt"])])],
    )
    return r, data


def send(r, data, n=1):
    return r.exchange(n, digest(r.grant), encode(data).encode())


@pytest.mark.parametrize(
    "case",
    [
        "model",
        "thinking",
        "path",
        "shell",
        "ticket",
        "spec",
        "first_tool",
        "duplicate",
        "grant",
        "recall",
        "oversize",
    ],
)
def test_before_reserve(scripted, case):
    r, data = scripted
    content = data["messages"][0]["content"]
    if case == "model":
        data["model"] = "other"
    if case == "thinking":
        data["thinking"] = {"type": "enabled"}
    if case == "path":
        content[0]["text"] += "/workspace/private"
    if case == "shell":
        data["tools"].append({"name": "shell"})
    if case == "ticket":
        content[0]["text"] = "missing ticket"
    if case == "spec":
        data["system"] = "YARD_SPEC"
    if case == "first_tool":
        content.append(dict(type="tool_result", content="x", is_error=True))
    if case == "grant":
        content[0]["text"] += digest(r.grant)
    if case == "recall":
        content[0]["text"] += "Cairn project recall."
    if case == "oversize":
        data["system"] = "x" * 131072
    raw = encode(data).encode()
    if case == "duplicate":
        raw = b'{"model":"other",' + raw[1:]
    with pytest.raises((ValueError, subprocess.CalledProcessError)):
        r.exchange(1, digest(r.grant), raw)
    r.transport.exchange.assert_not_called()
    assert r.closed and not (r.folder / "1.hold").exists()


@pytest.mark.parametrize(
    "case",
    [
        "redirect",
        "authentication",
        "balance",
        "limit",
        "server",
        "truncated",
        "model",
        "tokens",
        "mime",
    ],
)
def test_never_resend_an_ambiguous_exchange(scripted, case):
    r, data = scripted
    statuses = dict(redirect=307, authentication=401, balance=402, limit=429, server=503)
    status = statuses.get(case, 200)
    body = response()
    if case == "truncated":
        body = body[:60]
    if case == "model":
        body = body.replace(b"deepseek-flash", b"other")
    if case == "tokens":
        body = body.replace(b"output_tokens", b"unknown")
    mime = "application/json" if case == "mime" else "text/event-stream"
    r.transport.exchange.return_value = status, mime, body
    with pytest.raises((ValueError, subprocess.CalledProcessError)):
        send(r, data)
    assert r.closed and not r.lost and (r.folder / "1.hold").is_file()
    assert not (r.folder / "1.settled").exists()
    with pytest.raises(ValueError):
        send(r, data, 2)
    with pytest.raises(ValueError):
        r.reconcile({})
    r.transport.exchange.assert_called_once()


@pytest.mark.parametrize(
    "case", ["expired", "busy", "skipped", "foreign", "output", "replaced"]
)
def test_exclusive_and_sequential(scripted, case):
    r, data = scripted
    if case == "busy":
        r.lock.acquire()
    if case == "expired":
        r.lease["deadline"] = 1
    if case == "output":
        r.output = 24576
    if case == "replaced":
        identity.exclusive(r.folder / "1.hold", b"unaccounted")
    with pytest.raises((PermissionError, ValueError, FileExistsError)):
        r.exchange(
            2 if case == "skipped" else 1,
            "0" * 64 if case == "foreign" else digest(r.grant),
            encode(data).encode(),
        )
    assert r.closed
    r.transport.exchange.assert_not_called()


def test_charge_is_durable_before_release(scripted):
    r, data = scripted

    def exchange(raw):
        hold = json.loads((r.folder / "1.hold").read_bytes())
        assert hold["payload"]["reserve"] == ledger.CAP
        assert hold["payload"]["ceiling"] == ledger.CAP
        return 200, "text/event-stream", response()

    r.transport.exchange.side_effect = exchange
    assert send(r, data) == response()
    assert r.spent == 101 * 300 + 5 * 1200
    path = r.folder / "1.settled"
    claim.verify(
        json.loads(path.read_bytes()),
        r.public,
        {"n": 1, "grant": digest(r.grant), "step": "settled", **r.replies[0]},
    )
    changed = json.loads(path.read_bytes())
    changed["payload"]["charge"] = 0
    path.write_text(encode(changed))
    with pytest.raises(ValueError):
        r.verify(1, "settled", r.replies[0])
    with pytest.raises(ValueError):
        send(r, data)
    r.transport.exchange.assert_called_once()


@pytest.mark.parametrize(
    "extra",
    [
        dict(previous_nusd=ledger.LIMIT - ledger.CAP + 1),
        dict(position=2),
        dict(attempt=79),
        dict(open=False),
        dict(held=0),
        dict(previous_nusd=-1),
    ],
)
def test_reject_wrong_lease(tmp_path, signer, extra):
    with pytest.raises(ValueError):
        relay(tmp_path, signer, make_lease(**extra), Mock(kind="loopback"))


def test_last_safe_request(tmp_path, signer, scripted):
    folder = tmp_path / "other"
    folder.mkdir(mode=0o700)
    transport = scripted[0].transport
    r = relay(folder, signer, make_lease(previous_nusd=ledger.LIMIT - ledger.CAP), transport)
    send(r, scripted[1])
    assert r.wire[0]["ceiling"] == ledger.LIMIT
    with pytest.raises(ValueError):
        send(r, scripted[1], 2)
    transport.exchange.assert_called_once()


def test_managed_reference_dsh_without_network(tmp_path, signer):
    # Exercise the official-shaped dsh/IPC branch against an in-memory peer.
    # No provider connector, no Journal, no external network or launch authority.
    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    slot = ledger.SCHEDULE[0]
    initial = baseline()
    folder = tmp_path / "profile"
    state = host.prepare(
        tmp_path / "seed", folder, slot, [initial], "yardcontrol", dsh, folder / "relay.yaml"
    )
    assert not state[-1]["synthetic"] and "DEEPSEEK_API_KEY" not in state[-2]
    lease = make_lease("official")
    fixture = tmp_path / "fixture.json"
    identity.exclusive(fixture, encode(lease).encode())
    peer = Mock(kind="official")
    peer.exchange.return_value = (200, "text/event-stream", response())
    r = relay(tmp_path, signer, lease, peer)
    with tempfile.TemporaryDirectory(dir="/tmp") as short:
        path = Path(short) / "ipc"
        state[-1].update(channel=str(path), grant=digest(r.grant))
        with gate.channel(r, path):
            after, raw = session.launch(
                state, folder, dsh, initial, fixture, frozen=digest(lease)
            )
    assert finished(raw) and after == initial
    peer.exchange.assert_called_once()
    assert digest(r.grant).encode() not in peer.exchange.call_args.args[0]
    assert r.reconcile(raw)["requests"] == 1
    with pytest.raises(ValueError):
        r.reconcile(raw)


def test_signed_evidence_cannot_start(signer):
    payload = dict(purpose="offline-preflight-only", launch_authorized=False)
    record = claim.signed(payload, signer)
    public = signer.public_key().public_bytes_raw().hex()
    with pytest.raises(InvalidSignature):
        claim.verify(record, public, {"purpose": "start-once"})
    with pytest.raises(InvalidSignature):
        claim.verify(
            record, Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex(), payload
        )


def test_frozen_material_and_runtime():
    old = registration.read(protocol.PROTOCOL)
    current = protocol.protocol(
        Path(os.environ["CAIRN_DSH_TEST_BIN"]), Path(os.environ["CAIRN_BWRAP"])
    )
    registration.compare(old, current)
    with pytest.raises(ValueError, match="Frozen trial"):
        protocol.verify(Path(os.environ["CAIRN_DSH_TEST_BIN"]), Path(os.environ["CAIRN_BWRAP"]))
    for field in current:
        changed = deepcopy(current)
        changed[field] = None
        with pytest.raises(ValueError):
            registration.compare(old, changed)


def test_tls_fails_closed(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "https://invalid.invalid/")
    with pytest.raises(PermissionError):
        tls.connect()
    monkeypatch.setenv("SSLKEYLOGFILE", "forbidden")
    with pytest.raises(PermissionError):
        tls.connect()


@pytest.fixture
def local_origin(tmp_path, signer, monkeypatch):
    # No production refs, repositories, runtime credentials or keys in this namespace.
    monkeypatch.setattr(identity, "ROOT", tmp_path / "private")
    identity.initialize()
    local = tmp_path / "example"
    local.mkdir()
    monkeypatch.chdir(local)
    git = claim.git
    git("init", "-q", "-b", claim.REF.removeprefix("refs/heads/"))
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    registration = {"identity": {"public": signer.public_key().public_bytes_raw().hex()}}
    path = Path(claim.REGISTRATION)
    path.parent.mkdir(parents=True)
    path.write_text(encode(registration))
    git("add", claim.REGISTRATION)
    git("commit", "-qm", "Offline fixture")
    remote = str(tmp_path / "remote.git")
    git("clone", "--bare", "--quiet", str(local), remote)
    git("remote", "add", "origin", remote)
    monkeypatch.setattr(claim, "ORIGIN", remote)
    head = git("rev-parse", "HEAD")
    permission = claim.signed(
        dict(purpose="start-once", registration=digest(registration), head=head), signer
    )
    return identity.ROOT, head, registration, permission, signer


def test_double_start_and_rollback(local_origin, tmp_path):
    root, parent, registration, permit, signer = local_origin
    with claim._consume(*local_origin) as batch:
        assert (batch / "confirmed").read_text() == claim.remote() != parent
        with pytest.raises(BlockingIOError), claim._consume(*local_origin):
            pytest.fail("Concurrent start")
    with pytest.raises(PermissionError), claim._consume(*local_origin):
        pytest.fail("Reopened")
    # Even a clean local clone of pre-start state loses to the existing remote claim.
    other = tmp_path / "stale"
    other.mkdir(mode=0o700)
    (other / "reports").mkdir(mode=0o700)
    for p in ("identity", "instance", "lock", "boot"):
        identity.exclusive(other / p, (root / p).read_bytes())
    with (
        pytest.raises(ValueError, match="Stale"),
        claim._consume(other, parent, registration, permit, signer),
    ):
        pytest.fail("Rolled back")


def test_ambiguous_push_freezes(local_origin, monkeypatch):
    def ambiguous(*_):
        raise TimeoutError

    monkeypatch.setattr(claim, "_publish", ambiguous)
    with pytest.raises(TimeoutError), claim._consume(*local_origin):
        pytest.fail("No confirmation")
    assert (local_origin[0] / "started").exists()
    with pytest.raises(PermissionError), claim._consume(*local_origin):
        pytest.fail("Retried")


def test_sibling_cannot_fast_forward(local_origin, monkeypatch):
    parent = local_origin[1]
    winner = claim._publish(parent, {"attempt": 1})
    # Simulate two callers that observed the same head before either push.
    monkeypatch.setattr(claim, "remote", lambda: parent)
    with pytest.raises(subprocess.CalledProcessError):
        claim._publish(parent, {"attempt": 2})
    assert claim.git("ls-remote", "origin", claim.REF).split()[0] == winner


def test_unknown_or_unsafe_state(local_origin, monkeypatch):
    root = local_origin[0]
    key, original = identity.local()
    assert original["public"] == key.public_key().public_bytes_raw().hex()
    monkeypatch.setattr(identity, "boot", lambda: b"changed")
    with pytest.raises(PermissionError):
        identity.local()
    (root / "unaccounted").touch()
    with pytest.raises(PermissionError), claim._consume(*local_origin):
        pytest.fail("Unresolved state")
    (root / "identity").chmod(0o644)
    with pytest.raises(PermissionError):
        identity.local()


def test_bridge_blocks_unexpected_routes_without_ipc(tmp_path):
    # No IPC server is listening. Every request must be rejected before opening a socket.
    grant = digest("ephemeral fixture")
    spec = dict(
        transport="official", synthetic=False, channel=str(tmp_path / "missing"), grant=grant
    )
    path = tmp_path / "check.json"
    identity.exclusive(path, encode(spec).encode())
    bridge = registration.HERE / "bridge.mjs"
    code = """
        import assert from 'node:assert/strict';
        const [url, grant] = process.argv.slice(1);
        const headers = {"anthropic-version":"2023-06-01","x-api-key":grant};
        const params = {method:"POST",redirect:"error",body:"{}",headers};
        for (const [target, extra] of [
            [url+"/", {}], [url+"?next=x", {}], [url.replace("https:", "http:"), {}],
            [url.replace("api.deepseek.com", "invalid.invalid"), {}],
            [url, {method:"GET"}], [url, {redirect:"follow"}],
            [url, {headers:{...headers,"x-api-key":"different"}}],
            [url, {headers:{...headers,"anthropic-version":"different"}}],
            [url, {body:"x".repeat(131073)}],
        ]) await assert.rejects(fetch(target,{...params,...extra}), /Rejected relay/);
    """
    subprocess.run(
        [
            "node",
            "--import=" + bridge.as_uri(),
            "--input-type=module",
            "-e",
            code,
            tls.ENDPOINT,
            grant,
        ],
        env={"PATH": "/usr/local/bin:/usr/bin:/bin", "YARD_SPEC": str(path)},
        capture_output=True,
        check=True,
        timeout=15,
    )


def test_tampered_attestation(signer):
    record = {"identity": {"public": signer.public_key().public_bytes_raw().hex()}}
    evidence = {**registration.AUDITED, "controls.log": "a" * 64, "rehearse.log": "b" * 64}
    statement = registration.attestation(record, evidence)
    signed = claim.signed(statement, signer)
    changed = registration.attestation(record, {**evidence, "rehearse.log": "c" * 64})
    with pytest.raises(InvalidSignature):
        claim.verify(signed, record["identity"]["public"], changed)
    with pytest.raises(ValueError):
        registration.attestation(record, {**evidence, "audit.json": "0" * 64})


def test_wrong_parent_and_forged_approval(local_origin):
    root, parent, registration, permit, signer = local_origin
    for change in (
        {"head": "f" * 40},
        {"registration": "f" * 64},
        {"purpose": "offline-preflight-only"},
    ):
        foreign = claim.signed({**permit["payload"], **change}, signer)
        with (
            pytest.raises(InvalidSignature),
            claim._consume(root, parent, registration, foreign, signer),
        ):
            pytest.fail("Accepted a foreign approval")
    assert not (root / "started").exists() and claim.remote() == parent
