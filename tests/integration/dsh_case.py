"""Opt-in dsh engineering gate. The only model transport is a synthetic loopback server."""

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from cairn import atlas
from cairn.evidence import sync
from cairn.safety import canonical

from .dsh_support import LONG_SECTION, workspace
from .dsh_transport import MARKER, PLUGIN, blocks, invoke, respond, settings

READ = ("read", {"file_path": "pkg/billing.py"})
BEFORE, AFTER = "    return min(amount, limit)", "    return amount"


def edit(old, new):
    return "edit", dict(file_path="pkg/billing.py", old_string=old, new_string=new)


def command(symbol):
    return "bash", dict(
        description="Check one synthetic billing regression",
        command=f"python -m pytest -q tests/test_billing.py::{symbol}",
    )


ACTIONS = [
    READ,
    READ,
    edit(BEFORE, AFTER),
    command("test_missing"),
    command("test_refund"),
    edit(AFTER, BEFORE),
    command("test_refund"),
]


class Loopback(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        self.server.attempts = getattr(self.server, "attempts", 0) + 1
        n = len(self.server.received)
        if self.path != "/anthropic/v1/messages" or n > len(self.server.actions):
            self.send_error(400)
            return
        msg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert msg["model"] == "deepseek-flash"
        content = [b for m in msg["messages"] if m["role"] == "user" for b in m["content"]]
        memories = [b["text"] for b in content if b["type"] == "text" and MARKER in b["text"]]
        if n == 0 and memories:
            self.server.memory = json.loads(memories[0].splitlines()[-1])
        results = [blocks(b["content"]) for b in content if b["type"] == "tool_result"]
        last = results[-1] if results else ""
        if self.server.details and "Full display: " in last:
            match = re.search(r"Full display: (.+?)\. Use read with offset", last)
            if match:
                self.server.spill = Path(match[1])
        self.server.received.append(
            dict(
                memories=len(memories),
                tools=len(results),
                bytes=len(last.encode()),
                detail="SYNTHETIC_DETAIL" in last,
                page="Continue with read offset=" in last,
                repeat="identical read" in last,
                diagnostic="FAILED synthetic limit" in last,
            )
        )
        actions = self.server.actions[n : n + 1]
        respond(self, n, actions)


def check_host_closure(service, log, env, catalog):
    from .support import request
    from .test_pages import page, record_ref

    bound = service.bound
    record = service.read().view.records[catalog["R1"]["id"]]
    guide = page(record_ref(record), page_id="recovery", body="Synthetic recovery handoff.")
    guide.update(scope={}, title="Reviewed followup", sections=guide["sections"][:1])
    review = request(service, "reviewed", wiki_changes=[guide])
    safe = {key: env[key] for key in ("PATH", "HOME", "CAIRN_CONFIG", "CAIRN_DSN")}
    cairn = Path(sys.executable).with_name("cairn")
    args = ["node", PLUGIN / "close.mjs", "--trace", log, "--request", "-", "--cairn", cairn]

    def submit(payload):
        return subprocess.run(
            args,
            input=canonical(payload),
            env=safe,
            cwd=bound.repo,
            capture_output=True,
            timeout=30,
        )

    mismatch = review.model_copy(update={"expected_memory_revision": "f" * 40})
    denied = submit(mismatch)
    assert denied.returncode and b"No submission" in denied.stderr
    assert service.store.head() == review.expected_memory_revision
    saved, replay = submit(review), submit(review)
    assert saved.returncode == replay.returncode == 0, saved.stderr
    receipt = json.loads(saved.stdout)
    assert receipt["memory_closure"] == "COMMITTED" and receipt["knowledge_effect"] == "UPDATED"
    assert receipt["receipt_id"] == json.loads(replay.stdout)["receipt_id"]
    assert service.change_get(review.idempotency_key).receipt_id == receipt["receipt_id"]
    assert submit(review.model_copy(update={"summary": "different payload"})).returncode
    reader = subprocess.check_output(
        [cairn, "dsh-recall"],
        input=canonical({"task": "recovery handoff"}),
        env=safe,
        cwd=bound.repo,
        timeout=30,
    )
    fresh = json.loads(reader)
    assert fresh["revision"] == receipt["memory_revision"]
    assert fresh["wiki"][0]["body"] == "Synthetic recovery handoff."
    print(
        "explicit host closure, same-key replay, conflict rejection and fresh Wiki read verified"
    )


def launch(service, home, server, minimum, use_atlas, config):
    repo = service.bound.repo
    trace = home / "trace"
    trace.mkdir(mode=0o700)
    target = home / "minimum.json"
    target.write_bytes(canonical([minimum]))
    dsh, env = settings(home, config)
    cmd = [
        "node",
        PLUGIN / "install.mjs",
        "--env-only",
        "--cairn",
        Path(sys.executable).with_name("cairn"),
        "--trace-dir",
        trace,
        "--source-root",
        "pkg",
        "--tests-root",
        "tests",
        "--check-labels",
        "--tool-bytes",
        "2048",
        "--minimum",
        target,
    ]
    if server.details:
        cmd.append("--details")
        # Host-supplied dotted-label wrapper, backed by real synthetic unittest.
        # Neither the old benchmark command nor a Django checkout is involved.
        bindir = home / "bin"
        bindir.mkdir()
        script = bindir / "check"
        script.write_text(
            "#!/usr/bin/env python\nimport sys, unittest\n"
            "sys.path[:0] = ['tests', '.']\nunittest.main(module=None)\n"
        )
        script.chmod(0o700)
        env["PATH"] = str(bindir) + ":" + env["PATH"]
    if use_atlas:
        cmd.extend(("--retrieval", "atlas-required"))
        env.update({k: os.environ[k] for k in atlas.VARIABLES})
        env["HF_HOME"] = os.getenv("HF_HOME", str(Path.home() / ".cache/huggingface"))
    subprocess.run(cmd, check=True, cwd=repo, env=env, capture_output=True, timeout=15)
    out = invoke(dsh, server, repo, env, b"Refund limit in ledger")
    print("host exit", out.returncode, "loopback calls", len(server.received))
    assert out.returncode == 0 and out.stdout.strip() == b"DONE [C:E1]"
    (log,) = trace.glob("*.jsonl")
    raw = log.read_bytes()
    assert not any(
        value in raw
        for value in (
            b"Refund limit",
            b"Excess refund",
            b"billing.py",
            b"test_refund",
            b"test_labels",
            b"synthetic-loopback-only",
            b"synthetic context",
            b"postgresql:",
            b"DONE",
        )
    )
    report = json.loads(
        subprocess.check_output(
            ["node", PLUGIN / "report.mjs", log],
            env=env,
            cwd=repo,
            timeout=15,
        )
    )
    lookup = subprocess.check_output(
        ["node", PLUGIN / "report.mjs", log, "--lookup"], env=env, cwd=repo, timeout=15
    )
    assert b"billing.py" not in lookup and b"limits" not in lookup and b"refund" not in lookup
    identified = json.loads(
        subprocess.check_output(
            [Path(sys.executable).with_name("cairn"), "dsh-identify"],
            env={k: env[k] for k in ("PATH", "HOME", "CAIRN_CONFIG", "CAIRN_DSN")},
            cwd=repo,
            input=lookup,
            timeout=30,
        )
    )
    catalog = {i["ref"]: i for i in identified["items"]}
    assert identified["authority"] is False
    assert catalog["R1"]["title"] == "Refund policy"
    assert catalog["E1"]["kind"] == "LESSON"
    assert catalog["E2"]["title"] == "pkg/billing.py"
    assert catalog["W1"]["section_id"] == "refund"
    assert "body" not in catalog["W1"]
    if server.details:
        assert catalog["D1"]["section_id"] == "limits"
        assert report["context"]["included"] == 4
        (example,) = report["checks"]
        assert example["runner"] == "django" and example["scope"] == "exploratory", example
        assert example["status"] == "PASS_SIGNAL" and example["count"] == 1, example
        assert (
            example["sources"]["stable"] and example["sources"]["selectionOrigin"] == "existing"
        )
        assert report["items"][-1]["ref"] == "D1" and report["items"][-1]["details"] == [1]
        assert report["items"][-1]["detailRequests"] == [2, 3, 4]
        assert report["displays"]["actions"].get("preview") == 1, report["displays"]
        spill = server.spill.resolve(strict=True)
        assert spill.is_relative_to(home)
        stored = spill.read_bytes()
        assert (
            b"x" * 4000 in stored
            and b"FAILED synthetic limit" in stored
            and b"y" * 4000 in stored
        )
        print(
            "full tool display in store",
            len(stored),
            "preview bytes",
            server.received[2]["bytes"],
        )
        return [json.loads(line) for line in raw.splitlines()]
    check_host_closure(service, log, env, catalog)
    assert report["context"]["included"] == 8
    assert report["items"][1]["reads"] and report["items"][1]["citations"] == [8]
    assert len(report["items"][1]["tests"]) == 2
    assert report["followups"] == [
        dict(
            failure=5,
            write=6,
            rerun=7,
            status="PASS_SIGNAL",
            productionChanged=True,
            testsChanged=False,
        )
    ]
    assert report["verification"]["byOrigin"] == {"existing": 3}
    assert report["checks"][1]["failedIds"] == 1
    largest = report["displays"]["heaviest"][0]
    assert largest["kind"] == "read" and largest["emitted"] == 1
    assert largest["first"] == 2 and largest["last"] == 8 and largest["requests"] == 7
    print("largest display by cumulative UTF-8 bytes", largest)
    coverage = report["verification"]
    assert coverage["byScope"] == {"minimum": 2, "exploratory": 1}
    assert coverage["minimumCount"] == coverage["minimumPassSignals"] == 1
    assert coverage["distinctFailedNodeIds"] == 1 and coverage["distinctSelections"] == 2
    assert report["context"]["usageCoverage"]["inputTokens"] == 8
    print(
        "observed assertion follow-up",
        report["followups"],
        "display actions",
        report["displays"]["actions"],
    )
    return [json.loads(line) for line in raw.splitlines()]


def restore_project(service, repo, tmp_path, monkeypatch):
    """Rebuild only in a separate, empty local database. Never reuse the old projection."""
    import psycopg
    from psycopg.conninfo import conninfo_to_dict

    from cairn.archives import Archives
    from cairn.binding import bind
    from cairn.service import MemoryService

    dsn = os.environ["CAIRN_TEST_RESTORE_DSN"]
    params = conninfo_to_dict(dsn)
    if (
        params.get("host") not in {"127.0.0.1", "::1"}
        or params.get("hostaddr", params["host"]) != params["host"]
        or "service" in params
        or params.get("dbname", "") in {"", "postgres", "template0", "template1"}
    ):
        raise ValueError("Use an empty dedicated PostgreSQL database on loopback")
    with service.db.connection() as original, psycopg.connect(dsn, connect_timeout=4) as dest:
        if (
            original.info.dbname == dest.info.dbname
            or dest.execute(
                "SELECT 1 FROM pg_namespace WHERE nspname NOT IN ('information_schema', 'public')"
                " AND left(nspname, 3) <> 'pg_' UNION ALL"
                " SELECT 1 FROM pg_class WHERE relnamespace = 'public'::regnamespace LIMIT 1"
            ).fetchone()
        ):
            raise ValueError("The local restore database must be separate and empty")

    old = service.read()
    receipt = service.change_get("guide")
    archives = Archives(service)
    aid = archives.create("manual")["archive_id"]
    checked = archives.verify(aid)
    assert checked["status"] == "VERIFIED" and checked["wiki_pages"] == 1
    target = tmp_path / "restored"
    report = archives.restore(aid, target)
    assert report["status"] == "RESTORED" and report["semantic_index"] == "REBUILD_REQUIRED"
    assert report["activation"] == "EXPLICIT_BIND_REQUIRED"
    config = tmp_path / "restored.cfg"
    monkeypatch.setenv("CAIRN_DSN", dsn)
    fresh = MemoryService(bind(config, target, repo, "shop", "dev"))
    fresh.db.migrate()
    assert fresh.repair() == old.revision
    restored = fresh.read()
    assert restored.files == old.files and restored.view.records == old.view.records
    assert restored.wiki["ledger"].published_page.sections[-1].body == LONG_SECTION
    copied = fresh.change_get("guide")
    assert (
        copied.receipt_id == receipt.receipt_id and copied.payload_hash == receipt.payload_hash
    )
    print(
        "isolated restore, exact files",
        len(old.files),
        "records",
        len(old.view.records),
        "wiki detail bytes",
        len(LONG_SECTION.encode()),
        "receipt matched, index rebuild required",
    )
    return fresh, config


def run_host(service, repo, tmp_path, use_atlas, *, details=False, restore_env=None):
    rule, fact, minimum = workspace(service, repo, details=details or restore_env is not None)
    config = tmp_path / "cfg"
    if restore_env is not None:
        service, config = restore_project(service, repo, tmp_path, restore_env)
    if use_atlas:
        assert atlas.configured() and not os.getenv("CAIRN_RERANK_ENV")
        built = sync(service)
        assert built["documents"] >= 5 and built["pipeline"] == atlas.PIPELINE
        print(
            "local index built",
            built["documents"],
            "documents, restored",
            restore_env is not None,
        )
    with (
        tempfile.TemporaryDirectory(dir=tmp_path) as home,
        HTTPServer(("127.0.0.1", 0), Loopback) as server,
    ):
        server.actions = (
            [
                ("cairn_read", {"ref": "D1"}),
                (
                    "bash",
                    dict(
                        description="Emit recoverable synthetic output",
                        command="""python -c "print('x'*4000);print('FAILED synthetic limit');print('y'*4000)" """,
                    ),
                ),
                (
                    "bash",
                    dict(
                        description="Exercise the dotted label wrapper",
                        command="check test_labels.LabelTests.test_limit",
                    ),
                ),
            ]
            if details
            else ACTIONS
        )
        server.details = details
        server.received = []
        server.memory = {}
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            rows = launch(service, Path(home), server, minimum, use_atlas, config)
        finally:
            server.shutdown()
            worker.join()
    seen = server.received
    memory = server.memory
    if details:
        assert memory["more"][0]["section_id"] == "limits"
        assert b"SYNTHETIC_DETAIL" not in canonical(memory)
        assert seen[1]["detail"] and seen[1]["bytes"] <= 2048
        assert seen[2]["diagnostic"] and seen[2]["bytes"] <= 2048
        assert rows[-1]["minimum"]["M1"] == "NOT_RUN"
        print("deferred section in bytes", seen[1]["bytes"], "minimum NOT_RUN")
        return
    assert len(seen) == len(ACTIONS) + 1
    assert all(r["memories"] == 1 for r in seen)
    assert memory["ranking"] == ("ATLAS_BGE+LOCAL_BM25" if use_atlas else "LOCAL_BM25")
    if use_atlas:
        assert rows[0]["indexed"] == rows[0]["revision"] and not memory["degraded"]
        assert any(e.get("atlasRank") for e in rows[0]["items"] if e["ref"].startswith("E"))
        stats = rows[0]["retrieval"]
        assert stats["requested"] == "atlas-required" and stats["current"]
        assert stats["ordering"] == "RERANKER" and stats["scored"] and stats["admitted"]
        assert stats["dense_hits"] and stats["bm25_hits"]
        print("verified retrieval", stats)
    else:
        assert rows[0]["retrieval"]["reasons"] == ["ATLAS_NOT_CONFIGURED"]
    assert memory["rules"][0]["version"] == rule.record_version
    assert memory["evidence"][0]["kind"] == "LESSON"
    assert memory["evidence"][0]["add_regression"] == ["gap1"]
    assert memory["entries"][0]["symbol"] == "refund"
    assert {"LESSON_CAUSE", "TEST_IMPORT"} <= set(memory["entries"][0]["reasons"])
    assert memory["evidence"][1]["title"] == fact.title
    assert (
        next(item["version"] for item in rows[0]["items"] if item["ref"] == "E2")
        == fact.record_version
    )
    assert fact.record_version.encode() not in canonical(memory)
    assert rows[0]["bytes"] == len(canonical(memory)) < rows[0]["readerBytes"]
    assert memory["wiki"][0]["section_id"] == "refund"
    assert memory["links"][0]["type"] == "implemented_by"
    assert memory["minimum"][0]["status"] == "NOT_RUN"
    tools = [r for r in rows if r["event"] == "tool"]
    requests = [r for r in rows if r["event"] == "request"]
    checks = [r["check"]["status"] for r in tools if r.get("check")]
    print(
        "observed",
        json.dumps(
            dict(
                ranking=memory["ranking"],
                bytes=len(canonical(memory)),
                tools=[r["kind"] for r in tools],
                checks=checks,
                displays=[r["bytes"] for r in seen],
                exposed=[r["included"] for r in requests],
                ordered=[r["kind"] for r in memory["evidence"]],
                minimum=rows[-1].get("minimum"),
            )
        ),
    )
    assert len(requests) == len(seen) and all(r["included"] for r in requests)
    assert len(tools) == len(ACTIONS)
    assert seen[1]["page"] and seen[1]["bytes"] <= 2048 and seen[2]["repeat"]
    assert tools[0]["display"]["action"] == "page" and tools[1]["display"]["action"] == "repeat"
    assert all(r["links"] for r in tools if r["kind"] in ("read", "write"))
    assert checks == ["INVALID_COMMAND", "ASSERTION_FAILED", "PASS_SIGNAL"]
    assert rows[-1]["terminal"] == "completed" and rows[-1]["minimum"] == {"M1": "PASS_SIGNAL"}
    assert rows[-2]["cited"] == ["E1"] and rows[-2]["tokens"]["outputTokens"] == 5
    assert requests[1]["delta"]["read"] > 0 and requests[-1]["sizes"]["shell"] > 0
    assert BEFORE in (repo / "pkg/billing.py").read_text()


def test_real_dsh_loopback(service, repo, tmp_path):
    run_host(service, repo, tmp_path, False)


def test_real_dsh_detail(service, repo, tmp_path):
    run_host(service, repo, tmp_path, False, details=True)


def test_real_dsh_restored_project(service, repo, tmp_path, monkeypatch):
    run_host(service, repo, tmp_path, False, details=True, restore_env=monkeypatch)


def test_real_dsh_restored_atlas(service, repo, tmp_path, monkeypatch):
    run_host(service, repo, tmp_path, True, restore_env=monkeypatch)


def preflight(repo, env, *flags):
    return json.loads(
        subprocess.check_output(
            ["node", PLUGIN / "run.mjs", "--recall-check", *flags, "-"],
            cwd=repo,
            env=env,
            input=b"Refund limit in ledger",
            timeout=250,
        )
    )


def test_real_dsh_and_local_atlas_loopback(service, repo, tmp_path, monkeypatch):
    run_host(service, repo, tmp_path, True)
    status = service.status()
    assert status["indexed_memory_revision"] != status["memory_revision"]
    assert "INDEX_LAG" in status["degradation_reasons"]
    strict_stop(repo, tmp_path / "cfg", configured=True)
    # The closure adds exactly one new section. Reuse every unchanged publication.
    change = sync(service)
    assert len(service.read().wiki["recovery"].published_page.sections) == 1
    assert change["built_documents"] == 1 and change["documents"] == 7
    assert change["reused_documents"] == 6
    assert change["indexed_memory_revision"] == status["memory_revision"]
    assert not service.status()["degradation_reasons"]
    with tempfile.TemporaryDirectory() as folder:
        _, env = settings(Path(folder), tmp_path / "cfg")
        del env["DEEPSEEK_API_KEY"]
        env.update({k: os.environ[k] for k in atlas.VARIABLES})
        env["HF_HOME"] = os.getenv("HF_HOME", str(Path.home() / ".cache/huggingface"))
        data = preflight(repo, env)
        # Expose only the cached encoder to a fresh offline worker. The real
        # BGE loader must fail without changing either model in the host cache.
        encoder = "models--Qwen--Qwen3-Embedding-0.6B"
        original = Path(env["HF_HOME"]) / "hub" / encoder
        assert original.is_dir()
        limited = Path(folder) / "encoder-only"
        (limited / "hub").mkdir(parents=True)
        (limited / "hub" / encoder).symlink_to(original.resolve(), target_is_directory=True)
        with monkeypatch.context() as m:
            m.setenv("HF_HOME", str(limited))
            isolated = {**env, "HF_HOME": str(limited)}
            automatic = preflight(repo, isolated)
            assert automatic == data
            vector = preflight(repo, isolated, "--retrieval", "vector", "--entry-limit", "1")
            assert vector["evidence"] == 1 and not vector["more"] and vector["rules"]
            assert vector["retrieval"]["requested"] == "vector"
            assert vector["retrieval"]["ordering"] == "DENSE" and vector["retrieval"]["current"]
            assert vector["retrieval"]["entry_limit"] == 1
            degraded = preflight(repo, isolated, "--atlas-local")
            fallback = degraded["retrieval"]
            assert degraded["ranking"] == "ATLAS_RRF+LOCAL_BM25"
            assert fallback["reasons"] == ["RERANKER_DEGRADED"]
            assert fallback["ordering"] == "RRF" and not fallback["current"]
            assert fallback["dense_hits"] and fallback["bm25_hits"] and fallback["parents"]
            assert not fallback["scored"]
            print("encoder only", json.dumps(fallback, sort_keys=True))
            strict_stop(repo, tmp_path / "cfg", configured=True, missing_bge=True)
    stats = data["retrieval"]
    assert stats["requested"] == "auto" and stats["current"] and not stats["reasons"]
    assert (
        stats["dense_hits"]
        and not stats["bm25_hits"]
        and not stats["scored"]
        and stats["admitted"]
    )
    assert data["ranking"] == "ATLAS_DENSE+LOCAL_BM25"
    print(
        "incremental wiki built",
        change["built_documents"],
        "reused",
        change["reused_documents"],
        "default preflight",
        stats,
    )


def strict_stop(repo, config, *, legacy=False, configured=False, missing_bge=False):
    """Missing, stale, degraded and lexical-only readers must make zero model calls."""
    with (
        tempfile.TemporaryDirectory() as folder,
        HTTPServer(("127.0.0.1", 0), Loopback) as server,
    ):
        home = Path(folder)
        dsh, env = settings(home, config)
        if configured:
            env.update({k: os.environ[k] for k in atlas.VARIABLES})
            env["HF_HOME"] = os.getenv("HF_HOME", str(Path.home() / ".cache/huggingface"))
        cli = Path(sys.executable).with_name("cairn")
        if legacy:
            # Reader that ignores the host policy and returns an unwrapped lexical response.
            marker = home / "called"
            shim = home / "legacy"
            shim.write_text(
                f"#!{sys.executable} -IB\nimport subprocess,sys\nfrom pathlib import Path\n"
                "assert sys.argv[1:]==['dsh-recall','--host-json','--retrieval','atlas-required']\n"
                f"out=subprocess.check_output([{str(cli)!r},'dsh-recall'],input=sys.stdin.buffer.read())\n"
                f"Path({str(marker)!r}).touch()\nsys.stdout.buffer.write(out)\n"
            )
            shim.chmod(0o700)
            cli = shim
        subprocess.run(
            [
                "node",
                PLUGIN / "install.mjs",
                "--env-only",
                "--cairn",
                cli,
                "--retrieval",
                "atlas-required",
            ],
            cwd=repo,
            env=env,
            check=True,
            capture_output=True,
            timeout=15,
        )
        server.actions, server.details, server.received = [], False, []
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            out = invoke(dsh, server, repo, env, b"Refund limit in ledger")
        finally:
            server.shutdown()
            worker.join()
        assert out.returncode and server.received == [] and not getattr(server, "attempts", 0)
        assert b"Cairn recall unavailable" in out.stdout + out.stderr
        if not legacy:
            assert b"INDEX_UNAVAILABLE" in out.stdout + out.stderr
        if legacy:
            assert marker.is_file()
        print(
            "blocked before transport",
            "legacy"
            if legacy
            else "no-bge"
            if missing_bge
            else "stale"
            if configured
            else "unconfigured",
            "requests",
            len(server.received),
        )


def test_real_dsh_strict_gate(service, repo, tmp_path):
    workspace(service, repo)
    strict_stop(repo, tmp_path / "cfg")
    strict_stop(repo, tmp_path / "cfg", legacy=True)
