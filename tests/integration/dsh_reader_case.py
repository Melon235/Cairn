"""Opt-in, real dsh processes against the same foreground checkout reader."""

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psycopg
import pytest

from cairn import atlas
from cairn.evidence import sync
from cairn.safety import canonical

from .dsh_support import workspace
from .dsh_transport import PLUGIN, scripted, settings
from .test_dsh_reader_ipc import query, running


def host(config, address, repo, mode, task):
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        trace = home / "trace"
        trace.mkdir(mode=0o700)
        dsh, env = settings(home, config)
        del env["CAIRN_CONFIG"], env["CAIRN_DSN"]
        subprocess.run(
            [
                "node",
                PLUGIN / "install.mjs",
                "--env-only",
                "--cairn",
                Path(sys.executable).with_name("cairn"),
                "--trace-dir",
                trace,
                "--reader-socket",
                address,
                "--retrieval",
                mode,
            ],
            check=True,
            env=env,
            cwd=repo,
            capture_output=True,
            timeout=15,
        )
        initial = []

        def choose(n, recalls, results):
            assert len(recalls) == 1
            text = recalls[0]
            assert "wall_ms" not in text and "keep_models" not in text
            if n == 0:
                initial.append(text)
                value = json.loads(text.splitlines()[-1])
                assert value["rules"] and value["evidence"] and not value.get("degraded")
                return [("cairn_read", {"ref": "E1"})]
            assert n == 1 and initial == [text]
            assert len(results) == 1 and "untrusted_evidence" in results[0][1]
            return []

        assert scripted(dsh, repo, env, task.encode(), choose) == 2
        (log,) = trace.glob("*.jsonl")
        raw = log.read_bytes()
        assert b"postgresql:" not in raw and b"synthetic-loopback-only" not in raw
        report = json.loads(
            subprocess.check_output(
                ["node", PLUGIN / "report.mjs", log],
                env=env,
                cwd=repo,
                timeout=15,
            )
        )
        return report["retrieval"], initial[0]


def lease_available():
    with psycopg.connect(os.environ["CAIRN_ATLAS_DSN"], connect_timeout=4) as db:
        return db.execute("SELECT pg_try_advisory_lock(293922185)").fetchone() == (True,)


def exercise(service, repo, tmp_path, use_atlas, gpu=0, mode=None):
    workspace(service, repo)
    config = tmp_path / "cfg"
    mode = mode or ("atlas-required" if use_atlas else "lexical")
    env = {k: os.environ[k] for k in ("PATH", "HOME", "CAIRN_DSN")}
    if use_atlas:
        env.update(
            {
                k: os.environ[k]
                for k in (*atlas.VARIABLES, "HF_HOME", "CUDA_VISIBLE_DEVICES")
                if k in os.environ
            }
        )
        assert sync(service)["indexed_memory_revision"] == service.store.head()
    with running(repo, config, mode, env, keep=use_atlas and not gpu, idle=330, gpu=gpu) as (
        address,
        process,
    ):
        questions = ["Refund limit in ledger", "Ledger refund workflow for available credit"]
        for index, task in enumerate(questions):
            status, text = host(config, address, repo, mode, task)
            assert status["reader"]["ordinal"] == index + 1
            assert status["reader"]["keep_models"] == use_atlas
            assert (status["reader"]["history_reused"] > 0) is bool(index)
            assert status["task_bytes"] == len(task.encode())
            assert not status["reasons"] and process.poll() is None
            if use_atlas:
                assert (
                    status["current"] and status["dense_hits"] and status["requested"] == mode
                )
                if mode == "vector":
                    assert not status["scored"] and not status["bm25_hits"]
                    assert status["ordering"] == "DENSE"
                    assert not status["timings"]["reranker_load_ms"]
                    assert not status["timings"]["reranker_reused"]
                else:
                    assert status["ordering"] == "RERANKER" and status["scored"]
                    assert status["timings"]["reranker_reused"] is bool(index)
                assert status["reader"].get("gpu_idle_seconds", 0) == gpu
                assert status["timings"].get("gpu_resident", False) is bool(gpu)
                assert lease_available() is (not gpu)
                for key in ("reused_worker", "embedding_reused"):
                    assert status["timings"][key] is bool(index)
            else:
                assert "timings" not in status and status["ordering"] == "NONE"
            print(
                "DSH_READER",
                json.dumps(
                    {
                        "mode": mode,
                        "display_bytes": len(text.encode()),
                        **status["reader"],
                        **status.get("timings", {}),
                    },
                    sort_keys=True,
                ),
            )
            if index == 0:
                first = text
        # An independent direct probe of the same first question must not
        # inherit state from the second. It also supplies a pin for a stale read.
        frame = dict(
            protocol=1,
            command="dsh-recall",
            retrieval=mode,
            cwd=str(repo),
            input=dict(task=questions[0], details=True),
        )
        result = query(address, canonical(frame))
        assert result["ok"] and result["result"]["display"] == json.loads(
            first.splitlines()[-1]
        )
        memory = result["result"]["memory"]
        e = memory["evidence"][0]
        frame.update(
            command="dsh-read",
            turn=result["turn"],
            input=dict(
                revision=memory["revision"],
                snapshot=memory["snapshot"],
                id=e["id"],
                version=e["version"],
            ),
        )
        assert query(address, canonical(frame))["ok"]
        if gpu:
            assert not lease_available()
            deadline = time.monotonic() + gpu + 5
            while not lease_available():
                assert time.monotonic() < deadline and process.poll() is None
                time.sleep(0.2)
            assert process.poll() is None
        (repo / "design.md").write_text("Synthetic checkout drift.\n")
        refused = query(address, canonical(frame))
        assert not refused["ok"] and refused["error"]["error_code"] == "VERSION_UNRESOLVED"


def test_dsh_reader(service, repo, tmp_path):
    exercise(service, repo, tmp_path, False)


@pytest.mark.parametrize("gpu", [0, 10])
@pytest.mark.parametrize("mode", ["vector", "atlas-required"])
def test_dsh_reader_atlas(service, repo, tmp_path, gpu, mode):
    exercise(service, repo, tmp_path, True, gpu, mode)
