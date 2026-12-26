"""Offline commissioning fixtures. The live CLI imports none of these helpers."""

import json
import os
import re
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.x509.oid import NameOID

from cloud.codex.p15 import claim, gate, identity, tls
from cloud.codex.p15b import admission, audit, batch, provider, registry, regrade
from cloud.codex.p15b.common import ROOT, read
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import baseline, digest, encode

from .dsh_transport import respond
from .dsh_yard_host_case import changes

FIXTURE = "non-billable-local-endpoint-fixture"


def server_context(tmp, monkeypatch):
    # Test-only server certificate and one-test trust store on private tmpfs.
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, tls.HOST)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(hours=4))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(tls.HOST)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    public = tmp / "server.crt"
    public.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    # No filesystem-backed private key, even in the test server.
    fd = os.memfd_create("fixture")
    try:
        os.write(
            fd,
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ),
        )
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(public, f"/proc/self/fd/{fd}")
    finally:
        os.close(fd)
    monkeypatch.setattr(tls, "CA", str(public))
    return ctx


@contextmanager
def endpoint(tmp, monkeypatch, replies):
    ctx = server_context(tmp, monkeypatch)
    seen = []
    errors = []

    class Messages(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            assert self.path == "/user/balance"
            assert self.headers.get("Authorization") == "Bearer " + FIXTURE
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                encode(
                    dict(
                        is_available=True,
                        balance_infos=[dict(currency="USD", total_balance="10")],
                    )
                ).encode()
            )

        def do_POST(self):
            assert self.path == "/anthropic/v1/messages" and self.headers["Host"] == tls.HOST
            assert (
                self.headers["x-api-key"] == FIXTURE
                and self.headers["anthropic-version"] == gate.VERSION
            )
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            assert FIXTURE.encode() not in raw
            seen.append(digest(json.loads(raw)))
            replies(self, len(seen), json.loads(raw))

    class Proxy(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_CONNECT(self):
            try:
                assert self.path == "api.deepseek.com:443"
                self.send_response(200)
                self.end_headers()
                with ctx.wrap_socket(self.connection, server_side=True) as stream:
                    Messages(stream, self.client_address, self.server)
            except BaseException as exc:
                errors.append(type(exc).__name__)

    with HTTPServer(("127.0.0.1", 0), Proxy) as server:
        monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{server.server_port}")
        thread = threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True)
        thread.start()
        try:
            yield seen
        finally:
            server.shutdown()
            thread.join()
    assert not errors, errors


def scripted(handler, number, request):
    if number == 1:
        handler.close_connection = True
        return
    slot = ledger.SCHEDULE[(number - 2) // 5]
    stage = slot["stage"]
    n = (number - 2) % 5 + 1
    previous = baseline() if stage == 1 else baseline() | changes("quantity", stage - 1)
    edits = {p: v for p, v in changes("quantity", stage).items() if v != previous.get(p)}
    history = encode(request["messages"])
    assert ("Cairn project recall." in history) == (slot["arm"] != "N")
    if n == 1:
        calls = [("catalog", dict(query="execute"))]
    elif n == 2:
        calls = [("read", dict(file_path=p)) for p in edits if p in previous]
    elif n == 3:
        calls = [("write", dict(file_path=p, content=v.decode())) for p, v in edits.items()]
    elif n == 4 and slot["arm"] == "B":
        calls = [("cairn_verify", dict(ref=re.findall(r"V1-[a-f0-9]{16}", history)[-1]))]
    elif n == 4:
        calls = [("run_checks", {})]
    else:
        calls = []
    respond(handler, n, calls, "Implemented and checked.")


@pytest.fixture(autouse=True)
def isolated_test():
    assert (
        not {"DEEPSEEK_API_KEY", "OPENAI_API_KEY", "HTTPS_PROXY", "CAIRN_DSN"}
        & os.environ.keys()
    )
    assert not identity.ROOT.exists()
    assert Path("/tmp").is_mount()


@pytest.fixture
def example(tmp_path, monkeypatch):
    # A test-specific schedule, origin and trust anchor exist only in this test process.
    monkeypatch.setattr(
        ledger, "SCHEDULE", tuple(x for x in ledger.SCHEDULE if x["feature"] == "quantity")
    )
    monkeypatch.setattr(identity, "ROOT", tmp_path / "state")
    identity.initialize()
    key = Ed25519PrivateKey.generate()
    authority = Ed25519PrivateKey.generate()
    monkeypatch.setattr(
        registry, "authority", lambda: authority.public_key().public_bytes_raw().hex()
    )
    record = registry.create(key.public_key().public_bytes_raw().hex())
    path = tmp_path / "example"
    path.mkdir()
    monkeypatch.chdir(path)
    git = claim.git
    git("init", "-q", "-b", claim.REF.removeprefix("refs/heads/"))
    git("config", "user.name", "Offline")
    git("config", "user.email", "local@example.invalid")
    git("fetch", "--no-tags", str(ROOT), registry.BASE)
    monkeypatch.setattr(registry, "PUBLIC", path / admission.FILE)
    monkeypatch.setattr(registry, "CERT", path / "proof.json")
    registry.PUBLIC.parent.mkdir(parents=True)
    registry.PUBLIC.write_text(encode(record))
    registry.CERT.write_text(
        encode(
            claim.signed(
                registry.statement(record, dict(rehearsal="a" * 64, controls="b" * 64)),
                authority,
            )
        )
    )
    git("add", admission.FILE, "proof.json")
    head = git(
        "commit-tree", git("write-tree"), "-p", registry.BASE, "-m", "Offline registration"
    )
    git("update-ref", "HEAD", head)
    remote = str(tmp_path / "origin.git")
    git("clone", "--bare", "--quiet", str(path), remote)
    git("remote", "add", "origin", remote)
    monkeypatch.setattr(admission, "ORIGIN", remote)
    return identity.ROOT, head, record, key


def test_batch(tmp_path, monkeypatch, example):
    root, head, record, key = example
    assert root != Path("/workspace/.cairn-p15-private")
    assert len(ledger.SCHEDULE) == 12
    errors = []
    left, right = socket.socketpair()

    def egress():
        with left, left.makefile("rwb") as stream:
            try:
                provider.serve(stream, FIXTURE, head, record)
            except BaseException as exc:
                errors.append(type(exc).__name__)

    with endpoint(tmp_path, monkeypatch, scripted) as seen:
        from cloud.codex.p15b.attest.once import check_only

        assert check_only(FIXTURE) == (True, True)
        server = threading.Thread(target=egress, daemon=True)
        server.start()
        with right, right.makefile("rwb") as stream:
            bundle = batch.run(stream, root, head, record, key)
        server.join(timeout=10)
        assert not errors and not server.is_alive()
        assert len(seen) == 61
    assert claim.remote() != head and claim.git("rev-parse", "HEAD") == head
    with pytest.raises(PermissionError), admission.start(*example):
        pytest.fail("Restart")
    assert bundle == read(root / "batch/receipts.json")
    with regrade.isolated() as grader:
        rows, results, state = audit.portable(bundle, record, grader)
    assert len(rows) == 13 and state["done"] == len(results) == 12 and state["extras"] == 1
    assert state["spent"] == ledger.CAP + 12 * 184500
    assert all(all(row["gates"].values()) and row["minimum"] == "pass" for row in results)
    assert rows[0]["bill"]["lost"] and results[0]["retried"]
    for field in ("signature", "proofs", "receipt", "patch"):
        bad = deepcopy(bundle)
        bad["entries"][1][field] = {}
        with pytest.raises(ValueError if field == "signature" else InvalidSignature):
            audit.portable(bad, record)
    print("RECONCILED 12 13 61 REGRADES 12", flush=True)


@pytest.mark.parametrize("status", [301, 401, 402, 408, 429, 503])
def test_http_status_not_lost(tmp_path, monkeypatch, status):
    def fail(handler, *args):
        handler.send_response(status)
        handler.send_header("Location", "https://invalid.invalid/")
        handler.end_headers()

    with endpoint(tmp_path, monkeypatch, fail) as seen:
        assert provider.request(FIXTURE, b"{}", time.time() * 1000 + 30000) == (status, "", b"")
        assert len(seen) == 1


def test_no_retry_after_interim_status(tmp_path, monkeypatch):
    def fail(handler, *args):
        handler.wfile.write(b"HTTP/1.1 100 Continue\r\n\r\n")

    with endpoint(tmp_path, monkeypatch, fail) as seen:
        with pytest.raises(ValueError):
            provider.request(FIXTURE, b"{}", time.time() * 1000 + 30000)
        assert len(seen) == 1


def test_timeout_not_unanswered(tmp_path, monkeypatch):
    def slow(handler, *args):
        time.sleep(0.8)

    with endpoint(tmp_path, monkeypatch, slow) as seen:
        with pytest.raises((TimeoutError, ValueError, ConnectionError)):
            provider.request(FIXTURE, b"{}", time.time() * 1000 + 400)
        assert len(seen) == 1


def test_long_response_exceeds_handshake_timeout(tmp_path, monkeypatch):
    def slow(handler, *args):
        time.sleep(11)
        respond(handler, 1, [])

    with endpoint(tmp_path, monkeypatch, slow) as seen:
        assert provider.request(FIXTURE, b"{}", time.time() * 1000 + 26000)[0] == 200
        assert len(seen) == 1


def test_refuse_launch_after_drift(example):
    root, head, record, key = example
    old = deepcopy(record)
    old["limits"]["total_nusd"] += 1
    with pytest.raises(ValueError), admission.start(root, head, old, key):
        pytest.fail("Foreign registration")
    assert claim.remote() == head and not (root / "started").exists()


def test_over_budget_cannot_create_another_lease(tmp_path):
    journal = ledger.Journal(tmp_path / "test-only", "official")
    journal.state["spent"] = ledger.LIMIT - ledger.CAP + 1
    with pytest.raises(ValueError):
        journal.reserve("0" * 64)
    assert not list(journal.folder.iterdir())
