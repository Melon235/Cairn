"""Inside the isolated Linux guests. Only public digests, never task contents."""

import json
import os
import signal
import socket
import sys
from contextlib import contextmanager
from pathlib import Path

import psycopg

import cairn
from cairn.archives import Archives
from cairn.binding import bind, load
from cairn.changes import ChangeRequest
from cairn.errors import CairnError
from cairn.git import git
from cairn.history_index import build
from cairn.safety import canonical, digest
from cairn.service import MemoryService

LABEL = "digest-cut"


@contextmanager
def refuse(code):
    try:
        yield
    except CairnError as error:
        assert error.code == code
    else:
        raise ValueError("Required refusal absent")


def key(n):
    return f"offline{n:03}"


def reason(value):
    return "Offline receipt only. No knowledge update. Digest " + value


def append(f, service, entries, prior):
    for index in range(len(prior), len(entries)):
        n = index + 1
        request = f.request(service, key(n), noop_reason=reason(entries[index]))
        receipt = service.capture(request)
        assert receipt.knowledge_effect == "NO_KNOWLEDGE_CHANGE"
        assert receipt.payload_hash == digest(request)
        assert (
            receipt.memory_revision == service.store.head() != request.expected_memory_revision
        )
        assert receipt.projection_status == "READY"
        prior.append(
            dict(
                request=request.model_dump(mode="json"),
                receipt=receipt.receipt_id,
                revision=receipt.memory_revision,
            )
        )
        print("P20 ADDED", n, flush=True)
    assert (
        len(prior) == len({r["receipt"] for r in prior}) == len({r["revision"] for r in prior})
    )


def replay(service, entries, records, first):
    top = service.store.head()
    for offset, record in enumerate(records[first:], first):
        request = ChangeRequest.model_validate(record["request"])
        assert request.noop_reason == reason(entries[offset])
        assert request.idempotency_key == request.change_id == key(offset + 1)
        receipt = service.capture(request)
        assert receipt.receipt_id == record["receipt"]
        assert receipt.memory_revision == record["revision"] and receipt.payload_hash == digest(
            request
        )
        assert receipt.projection_status == "READY" and service.store.head() == top
        print("P20 REPLAYED", offset + 1, flush=True)
    bad = request.model_copy(update=dict(noop_reason="Changed digest"))
    with refuse("IDEMPOTENCY_KEY_REUSED"):
        service.capture(bad)
    assert service.store.head() == top
    retrieved = service.change_get(request.idempotency_key)
    assert (
        retrieved.receipt_id == receipt.receipt_id
        and retrieved.noop_reason == request.noop_reason
    )


def source(f, entries, cutoff):
    assert not f.CASE.exists()
    (f.REPO / "src").mkdir(parents=True)
    (f.REPO / "tests").mkdir()
    (f.REPO / f.NAME).write_bytes(f.SOURCE)
    (f.REPO / f.TEST).write_bytes(f.CHECK)
    (f.REPO / "design.md").write_text("Keep the batch ID on retry.\n")
    git(f.REPO, "init", "-q", "-b", "example")
    git(f.REPO, "add", "--all")
    git(f.REPO, "commit", "-qm", "Recovery example")
    bound = bind(f.CONFIG, f.CASE / "memory", f.REPO, "shop", "dev")
    service = MemoryService(bound)
    service.db.migrate()
    git(f.REPO, "add", "--all")
    git(f.REPO, "commit", "-qm", "Binding")
    assert build(bound, "src")["created"] > 0
    f.rule(service)
    f.checkpoint("READY")
    records = []
    append(f, service, entries[:cutoff], records)
    state, _ = f.memory(service)
    before = dict(state=state, records=records)
    archive = Archives(service)
    job = archive.create(LABEL)
    assert job["verified"] and job["state"] == "PUBLISHED"
    assert job["cutoff_memory_revision"] == state["revision"] == records[-1]["revision"]
    aid = job["archive_id"]
    confirmed = archive.verify(aid)
    assert confirmed["status"] == "VERIFIED" and confirmed["receipts"] == cutoff + 2
    f.checkpoint("ARCHIVE")
    # The late control is intentionally unrelated to any position.
    late = service.capture(
        f.request(service, "latecontrol", noop_reason="After the frozen cutoff")
    )
    assert (
        archive.create(LABEL)["archive_id"] == aid and service.store.head() != state["revision"]
    )
    proof = dict(
        before=before,
        aid=aid,
        verified=digest(confirmed),
        late=late.receipt_id,
        source=service.store.head(),
    )
    (f.CASE / "proof").write_bytes(canonical(proof))
    f.dbtool(
        "pg_dump",
        "-Fc",
        "--no-owner",
        "--no-privileges",
        "-f",
        f.CASE / "control.dump",
        "postgres",
    )
    f.transfer(True)
    return digest(before), digest(entries[:cutoff]), cutoff


def target(f, entries, cutoff):
    f.transfer(False)
    proof = json.loads((f.CASE / "proof").read_bytes())
    assert git(f.REPO, "status", "--porcelain") == b""
    f.dbtool(
        "pg_restore",
        "--exit-on-error",
        "--single-transaction",
        "--no-owner",
        "--no-privileges",
        "-d",
        "postgres",
        f.CASE / "control.dump",
    )
    control = MemoryService(load(f.CONFIG))
    assert control.store.head() == proof["source"]
    assert control.change_get("latecontrol").receipt_id == proof["late"]
    owner = Archives(control)
    assert digest(owner.verify(proof["aid"])) == proof["verified"]
    restored = f.ROOT / "restored"
    report = owner.restore(proof["aid"], restored)
    assert report["status"] == "RESTORED" and report["activation"] == "EXPLICIT_BIND_REQUIRED"
    assert report["semantic_index"] == "REBUILD_REQUIRED"
    f.checkpoint("RESTORED")
    with psycopg.connect(f.PG + "postgres", autocommit=True) as conn:
        conn.execute("CREATE DATABASE projected")
    os.environ["CAIRN_DSN"] = f.PG + "projected"
    service = MemoryService(bind(f.ROOT / "active", restored, f.REPO, "shop", "dev"))
    service.db.migrate()
    before = proof["before"]
    assert service.repair() == before["state"]["revision"]
    assert f.memory(service)[0] == before["state"]
    trace = digest(before)
    records = before["records"]
    assert len(records) == cutoff
    for missing in ("latecontrol", key(cutoff + 1)):
        with refuse("NOT_FOUND"):
            service.change_get(missing)
    f.checkpoint("REBOUND")
    replay(service, entries, records, 0)
    append(f, service, entries, records)
    replay(service, entries, records, cutoff)
    with refuse("NOT_FOUND"):
        service.change_get("latecontrol")
    assert service.store.head() == records[-1]["revision"]
    assert f.memory(service)[0]["revision"] == records[-1]["revision"]
    assert len(records) == len(entries)
    return trace, digest(entries), len(records)


def main():
    os.umask(0o077)
    assert __debug__ and os.getuid() == 1000 and sys.version_info[:3] == (3, 11, 16)
    assert Path(cairn.__file__).resolve().is_relative_to("/app/lib/python3.11/site-packages")
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    assert not any(
        Path(p).exists() for p in ("/workspace", "/run/docker.sock", "/root/.config")
    )
    assert (
        not {"CAIRN_DSN", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "HTTP_PROXY", "HTTPS_PROXY"}
        & os.environ.keys()
    )
    # The fixed fixture is included in the root-owned guest image only.
    sys.path.insert(0, "/")
    import fixture as f

    entries = json.loads(Path("/positions.json").read_bytes())
    assert len(entries) in (6, 72) and len(set(entries)) == len(entries)
    assert all(len(v) == 64 and bytes.fromhex(v).hex() == v for v in entries)
    os.environ["CAIRN_DSN"] = f.PG + "postgres"
    with psycopg.connect(f.PG + "postgres") as conn:
        assert conn.info.server_version == 170008
        assert conn.execute(
            "SELECT count(*) FROM pg_catalog.pg_stat_user_tables"
        ).fetchone() == (0,)
    (role,) = sys.argv[1:]
    assert role in ("origin", "destination")
    call = source if role == "origin" else target
    print("P20 RESULT", *call(f, entries, len(entries) // 2), flush=True)
    if role == "origin":
        # Disk export is durable. Stay up for the scheduled cold power loss.
        print("P20 PARKED", flush=True)
        signal.pause()
        raise ValueError("Unexpected continuation")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        tb = exc.__traceback__
        frames = []
        while tb:
            name = Path(tb.tb_frame.f_code.co_filename).name
            if name in {
                "test.py",
                "fixture.py",
                "archives.py",
                "service.py",
                "archive_verify.py",
                "safety.py",
                "store.py",
                "history.py",
            }:
                frames.append(f"{name}-{tb.tb_lineno}")
            tb = tb.tb_next
        print("P20 FAILED", type(exc).__name__, *frames[-5:], flush=True)
        raise SystemExit(1) from None
