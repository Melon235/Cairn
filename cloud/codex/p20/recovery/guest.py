"""Inside a clean Linux guest, with its own local PostgreSQL cluster and block device."""

import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

import psycopg

import cairn
from cairn.archives import Archives
from cairn.binding import bind, load
from cairn.changes import ChangeRequest
from cairn.code import source_digest
from cairn.dsh_detail import DetailRequest, read_detail
from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.first_contact import Pins, search
from cairn.git import commit, git
from cairn.history_index import build
from cairn.safety import canonical, digest, sha
from cairn.service import MemoryService

ROOT = Path("/home/worker")
CASE = ROOT / "export"
REPO = CASE / "repo"
CONFIG = CASE / "binding"
TAR = Path("/dev/vda")
TEST = "tests/test_receipt.py"
CHECK = b"def test_entry():\n    assert True\n"
NAME = "src/receipts.py"
SOURCE = b"def lookup_receipt(): return 17\n"
PG = "host=/srv/ipc user=worker dbname="
LABEL = "pg17-move"


def checkpoint(name):
    print("P20 STEP", name, flush=True)


def dbtool(tool, *flags):
    assert tool in ("pg_dump", "pg_restore")
    r = subprocess.run(
        ["/usr/local/bin/" + tool, "-h", "/srv/ipc", "-U", "worker", *flags],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=120,
    )
    assert r.returncode == 0


def transfer(out):
    assert stat.S_ISBLK(TAR.stat().st_mode)
    if out:
        with (
            TAR.open("r+b") as stream,
            tarfile.open(fileobj=stream, mode="w", dereference=True) as archive,
        ):
            for path in sorted(CASE.rglob("*")):
                assert not path.is_symlink()
                if path.is_dir():
                    continue
                assert path.is_file()
                archive.add(path, arcname=str(path.relative_to(CASE)), recursive=False)
        os.sync()
        return
    assert not CASE.exists()
    CASE.mkdir(mode=0o700)
    total = 0
    with tarfile.open(TAR, mode="r:") as archive:
        for item in archive:
            rel = Path(item.name)
            total += item.size
            assert (
                item.isfile()
                and not rel.is_absolute()
                and rel.parts
                and rel.as_posix() == item.name
                and ".." not in rel.parts
                and rel.parts[0] in {"repo", "memory", "binding", "control.dump", "proof"}
                and item.size >= 0
                and total < 60_000_000
            )
            path = CASE / rel
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with path.open("xb") as f:
                f.write(archive.extractfile(item).read())
            path.chmod(item.mode & 0o700)


def request(service, key, **kwargs):
    status = service.status()
    return ChangeRequest.model_validate(
        dict(
            project_id="shop",
            workspace_id="dev",
            expected_memory_revision=status["committed_memory_revision"],
            code_snapshot=status["code_snapshot"],
            change_id=key,
            idempotency_key=key,
            summary="Keep stable identifiers across restarts",
            **kwargs,
        )
    )


def rule(service):
    head = commit(REPO)
    body = "Keep the batch ID on retry."
    payload = dict(
        kind="BUSINESS_RULE",
        title="Retry",
        body=body,
        conditions=["Transport interrupted."],
        exceptions=["Never after settlement."],
        sources=[
            dict(
                repo="shop",
                source_id="design",
                kind="design_document",
                path="design.md",
                content_sha256=source_digest(REPO, head, "design.md"),
                code_commit=head,
            )
        ],
    )
    original = request(
        service, "first", operations=[dict(op="create", record=payload, publish_to="workspace")]
    )
    receipt = service.capture(original)
    prop = service.proposal(receipt.proposal_ids[0])
    service.review(prop.proposal_id, prop.proposal_digest, service.store.head(), approve=True)
    return original


def memory(service):
    status = service.status()
    rev = service.store.head()
    assert status["committed_memory_revision"] == status["projected_memory_revision"] == rev
    assert status["applicability_status"] == "CURRENT"
    entry = dict(
        key="must",
        test=dict(path=TEST, runner="pytest", symbol="test_entry", content_sha256=sha(CHECK)),
        require_fresh=True,
        expected_cases=[sha((TEST + "::test_entry").encode())],
    )
    pins = Pins(project="shop", workspace="dev", head=commit(REPO), revision=rev)
    req = Recall.model_validate(
        dict(task="查找回执", details=True, max_bytes=3160, minimum=[entry])
    )
    result = search(service, req, REPO, pins=pins)
    view = result["display"]
    assert view["minimum"][0]["action"] == "RUN"
    (rule,) = view["rules"]
    assert rule["text"] == "Keep the batch ID on retry."
    assert rule["conditions"] == ["Transport interrupted."] and rule["exceptions"] == [
        "Never after settlement."
    ]
    item = result["memory"]["evidence"][0]
    assert item["title"] == NAME and item["kind"] == "IMPLEMENTATION_FACT"
    detail = DetailRequest(
        id=item["id"],
        version=item["version"],
        scope=req.scope,
        snapshot=result["memory"]["snapshot"],
        revision=rev,
    )
    body = read_detail(service, detail, REPO)
    assert not body["authority"] and "lookup_receipt" in body["text"]
    # A first-turn B-sized request with an inaccurate identifier inside an example.
    narrative = req.model_copy(
        update={
            "task": "The receipt lookup no longer returns the expected value.\n>>> fake_flag=True"
        }
    )
    fallback = search(service, narrative, REPO, pins=pins, reports=True)
    strict = search(service, narrative, REPO, pins=pins)
    assert strict["retrieval"]["decision"] == "ABSENT"
    assert fallback["retrieval"]["decision"] == "REPORT"
    for other in (strict, fallback):
        for key in ("minimum", "rules", "wiki"):
            assert other["display"].get(key) == view.get(key)
        assert len(canonical(other["display"])) <= 3160
    assert fallback["memory"]["evidence"][0]["title"] == NAME
    rec = service.change_get("first")
    values = dict(
        revision=rev,
        head=pins.head,
        receipt=rec.receipt_id,
        projection=sha(canonical(view)),
        narrative=sha(canonical(fallback["display"])),
        strict=sha(canonical(strict["display"])),
        detail=sha(canonical(body)),
        lookup=sha(canonical(detail)),
        files=digest({name: sha(raw) for name, raw in service.store.read(rev).items()}),
    )
    return values, detail


def source():
    assert not CASE.exists()
    (REPO / "src").mkdir(parents=True)
    (REPO / "tests").mkdir()
    (REPO / NAME).write_bytes(SOURCE)
    (REPO / "src/other.py").write_text("def archive_database(): return 1\n")
    (REPO / TEST).write_bytes(CHECK)
    (REPO / "design.md").write_text("Keep the batch ID on retry.\n")
    git(REPO, "init", "-q", "-b", "example")
    git(REPO, "add", "--all")
    git(REPO, "commit", "-qm", "Start example")
    bound = bind(CONFIG, CASE / "memory", REPO, "shop", "dev")
    service = MemoryService(bound)
    service.db.migrate()
    git(REPO, "add", "--all")
    git(REPO, "commit", "-qm", "Track binding")
    checkpoint("INDEX")
    summary = build(bound, "src")
    assert summary["created"] > 0
    checkpoint("APPROVE")
    record = rule(service)
    prior, _ = memory(service)
    checkpoint("ARCHIVE")
    arch = Archives(service)
    job = arch.create(LABEL)
    aid = job["archive_id"]
    assert job["verified"] and job["state"] == "PUBLISHED"
    assert prior["revision"] == job["cutoff_memory_revision"]
    verification = arch.verify(aid)
    assert verification["status"] == "VERIFIED" and verification["receipts"] >= 2
    checkpoint("CUTOFF")
    service.capture(request(service, "later", noop_reason="After the checkpoint."))
    assert arch.create(LABEL)["archive_id"] == aid and service.store.head() != prior["revision"]
    proof = dict(
        memory=prior,
        aid=aid,
        source=service.store.head(),
        checked=digest(verification),
        request=record.model_dump(mode="json"),
    )
    (CASE / "proof").write_bytes(canonical(proof))
    dbtool(
        "pg_dump",
        "-Fc",
        "--no-owner",
        "--no-privileges",
        "-f",
        CASE / "control.dump",
        "postgres",
    )
    transfer(True)
    return digest(prior), verification["receipts"]


def relocate(target, prior, detail):
    """Changing the checkout path requires a new workspace, even at the same commit."""
    new = ROOT / "alternate-code"
    shutil.copytree(REPO, new)
    assert not git(new, "status", "--porcelain") and commit(new) == prior["head"]
    invalid = ROOT / "old-config"
    try:
        bind(invalid, target, new, "shop", "dev")
    except CairnError as exc:
        assert exc.code == "SCOPE_DENIED" and not invalid.exists()
    else:
        raise ValueError("Reused workspace root")
    config = ROOT / "new-config"
    bound = bind(config, target, new, "shop", "relocated")
    assert load(config) == bound
    with psycopg.connect(PG + "postgres", autocommit=True) as conn:
        conn.execute("CREATE DATABASE relocated")
    os.environ["CAIRN_DSN"] = PG + "relocated"
    moved = MemoryService(bound)
    moved.db.migrate()
    new_rev = moved.repair()
    assert new_rev != prior["revision"] and not moved.read().view.records
    try:
        moved.change_get("first")
    except CairnError as exc:
        assert exc.code == "SCOPE_DENIED"
    else:
        raise ValueError("Another workspace receipt")
    try:
        read_detail(moved, detail, new)
    except CairnError as exc:
        assert exc.code == "REVISION_CONFLICT"
    else:
        raise ValueError("Another workspace detail")
    old = Pins(project="shop", workspace="dev", head=commit(new), revision=new_rev)
    query = Recall(task="查找回执", details=True, max_bytes=3160)
    try:
        search(moved, query, new, pins=old)
    except CairnError as exc:
        assert exc.code == "PROJECT_NOT_BOUND"
    else:
        raise ValueError("Old scope reused")
    summary = build(bound, "src")
    assert summary["created"] > 0
    pins = Pins(
        project="shop", workspace="relocated", head=commit(new), revision=moved.store.head()
    )
    view = search(moved, query, new, pins=pins)
    assert not view["display"]["rules"]
    item = view["memory"]["evidence"][0]
    assert item["title"] == NAME and item["id"] != detail.id
    req = DetailRequest(
        id=item["id"],
        version=item["version"],
        scope=query.scope,
        snapshot=view["memory"]["snapshot"],
        revision=pins.revision,
    )
    actual = read_detail(moved, req, new)
    assert not actual["authority"] and "lookup_receipt" in actual["text"]
    assert not git(new, "status", "--porcelain")
    os.environ["CAIRN_DSN"] = PG + "projected"


def destination():
    transfer(False)
    proof = json.loads((CASE / "proof").read_bytes())
    aid = proof["aid"]
    assert git(REPO, "status", "--porcelain") == b""
    checkpoint("CONTROL")
    dbtool(
        "pg_restore",
        "--exit-on-error",
        "--single-transaction",
        "--no-owner",
        "--no-privileges",
        "-d",
        "postgres",
        CASE / "control.dump",
    )
    service = MemoryService(load(CONFIG))
    assert service.store.head() == proof["source"]
    assert service.change_get("later").memory_revision == proof["source"]
    owner = Archives(service)
    verified = owner.verify(aid)
    assert digest(verified) == proof["checked"]
    checkpoint("RESTORE")
    target = ROOT / "restored"
    report = owner.restore(aid, target)
    assert report["status"] == "RESTORED" and report["activation"] == "EXPLICIT_BIND_REQUIRED"
    assert report["semantic_index"] == "REBUILD_REQUIRED"
    alternate = ROOT / "second-restore"
    other = owner.restore(aid, alternate)
    assert other["status"] == "RESTORED" and other["activation"] == "EXPLICIT_BIND_REQUIRED"
    checkpoint("REBIND")
    with psycopg.connect(PG + "postgres", autocommit=True) as conn:
        conn.execute("CREATE DATABASE projected")
    os.environ["CAIRN_DSN"] = PG + "projected"
    rebound = MemoryService(bind(ROOT / "active", target, REPO, "shop", "dev"))
    rebound.db.migrate()
    assert rebound.repair() == proof["memory"]["revision"]
    after, detail = memory(rebound)
    assert proof["memory"] == after
    assert Archives(rebound).status()["last_good"] is None
    checkpoint("RECEIPTS")
    try:
        rebound.change_get("later")
    except CairnError as exc:
        assert exc.code == "NOT_FOUND"
    else:
        raise ValueError("Post-cutoff receipt")
    replay = rebound.capture(ChangeRequest.model_validate(proof["request"]))
    assert replay.receipt_id == after["receipt"] and rebound.store.head() == after["revision"]
    checkpoint("RELOCATE")
    relocate(alternate, after, detail)
    assert memory(rebound)[0] == after
    (REPO / NAME).write_bytes(SOURCE + b"\n")
    try:
        read_detail(rebound, detail, REPO)
    except CairnError as exc:
        assert exc.code == "VERSION_UNRESOLVED"
    else:
        raise ValueError("Stale source")
    return digest(after), verified["receipts"]


def main():
    os.umask(0o077)
    assert __debug__ and os.getuid() == 1000 and sys.version_info[:3] == (3, 11, 16)
    assert {n for _, n in socket.if_nameindex()} == {"lo"}
    assert Path(cairn.__file__).resolve().is_relative_to("/app/lib/python3.11/site-packages")
    assert not any(
        Path(p).exists() for p in ("/workspace", "/run/docker.sock", "/root/.config")
    )
    assert (
        not {"CAIRN_DSN", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "HTTP_PROXY", "HTTPS_PROXY"}
        & os.environ.keys()
    )
    os.environ["CAIRN_DSN"] = PG + "postgres"
    with psycopg.connect(PG + "postgres") as conn:
        assert conn.info.server_version == 170008
        assert not conn.execute(
            "SELECT count(*) FROM pg_catalog.pg_stat_user_tables"
        ).fetchone()[0]
    role = sys.argv[1]
    assert role in ("origin", "destination")
    checkpoint(role)
    key, count = source() if role == "origin" else destination()
    print("P20 RESULT", key, count, flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        frame = exc.__traceback__
        positions = []
        while frame:
            name = Path(frame.tb_frame.f_code.co_filename).name
            if name in (
                "test.py",
                "archives.py",
                "store.py",
                "git.py",
                "binding.py",
                "archive_verify.py",
                "safety.py",
                "service.py",
                "history.py",
            ):
                positions.append(name + "-" + str(frame.tb_lineno))
            frame = frame.tb_next
        print("P20 FAILED", type(exc).__name__, *positions, flush=True)
        sys.exit(1)
