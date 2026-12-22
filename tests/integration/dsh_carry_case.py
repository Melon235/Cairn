"""Identical actions through real dsh on a synthetic, disposable project. No live provider."""

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import pytest
from conftest import vcs

from cairn import atlas
from cairn.evidence import sync

from .dsh_case import AFTER, BEFORE, command, edit
from .dsh_support import workspace
from .dsh_transport import PLUGIN, scripted, settings

BASE = "02cddac9718f641d4b324937d079e4115fea94cf"
COUNT, LINES = 16, 48


def baseline(root):
    # Exact local product, with no evaluation data, attempts or reference solutions.
    obj = subprocess.check_output(
        ["git", "archive", BASE, "src/cairn", "integrations/dsh"],
        cwd=PLUGIN.parents[1],
    )
    with tarfile.open(fileobj=io.BytesIO(obj)) as files:
        files.extractall(root, filter="data")
    cli = root / "cairn"
    cli.write_text(
        f"#!{sys.executable} -IB\n"
        "import sys\n"
        f"sys.path.insert(0,{str(root / 'src')!r})\n"
        "from cairn.cli import main\nraise SystemExit(main())\n"
    )
    cli.chmod(0o700)
    return root / "integrations/dsh", cli


def read(i, **kw):
    return ("read", dict(file_path=f"samples/{i}.txt", **kw))


def shell(i, **kw):
    # The extra slice covers the middle between a shared preview's head and tail.
    span = (8, 36) if kw.get("offset") == 25 else (10, 12)
    cmd = f"sed -n '{span[0]},{span[1]}p' samples/{i}.txt" if kw else f"cat samples/{i}.txt"
    return ("bash", dict(description="Inspect sample output", command=cmd))


def plan(read):
    # Four parallel reads. The same overlapping suffix in both arms checks full coverage.
    return [
        [edit(BEFORE, AFTER)],
        [command("test_refund")],
        [edit(AFTER, BEFORE)],
        [read(0)],
        [read(0)],
        *[[read(i)] for i in range(1, 12)],
        [read(i) for i in range(12, COUNT)],
        [read(i, offset=25, limit=24) for i in range(12, COUNT)],
        *[[read(i, offset=10, limit=3)] for i in range(8)],
        [command("test_refund")],
    ]


def run(repo, home, config, minimum, plugin, cli, old, tool, retrieval):
    dsh, env = settings(home, config)
    trace = home / "trace"
    trace.mkdir(mode=0o700)
    gates = home / "minimum.json"
    gates.write_text(json.dumps([minimum]))
    cmd = [
        "node",
        plugin / "install.mjs",
        "--env-only",
        "--cairn",
        cli,
        "--trace-dir",
        trace,
        "--source-root",
        "pkg",
        "--tests-root",
        "tests",
        "--check-labels",
        "--details",
        "--tool-bytes",
        "8192",
        "--minimum",
        gates,
    ]
    if not old:
        cmd.extend(("--retrieval", retrieval))
        if retrieval == "atlas-required":
            env.update({k: os.environ[k] for k in atlas.VARIABLES})
            env["HF_HOME"] = os.getenv("HF_HOME", str(Path.home() / ".cache/huggingface"))
    subprocess.run(cmd, check=True, env=env, cwd=repo, capture_output=True, timeout=15)
    actions = plan(tool)
    seen, locators, unique_lines = {}, {}, set()
    samples, pinned, restored = [], {}, []

    def choose(n, recalls, results):
        # Collect only sizes and identities for the comparison, never a transcript.
        if n > len(actions):
            assert len(restored) == 1 and "DUMMY_" in results[-1][1]
            restored.append(True)
            return []
        assert len(recalls) == 1
        expected = {f"tool_{i}_{j}" for i in range(n) for j in range(len(actions[i]))}
        assert {b[0] for b in results} == expected and len(results) == len(expected)
        for call, text in results:
            sha = hashlib.sha256(text.encode()).digest()
            if call in ("tool_0_0", "tool_1_0", "tool_2_0"):
                assert pinned.setdefault(call, sha) == sha
            if call == "tool_1_0":
                assert "1 failed" in text and "test_refund" in text
            if call == "tool_4_0":
                if tool == read:
                    assert "identical read" in text
                elif not old:
                    assert "identical bash" in text and "Exit 0" in text
            if call not in seen:
                seen[call] = sha
                unique_lines.update(re.findall(r"DUMMY_(\d+)_(\d+):", text))
            elif sha != seen[call]:
                match = re.search(
                    r"older (?:read|bash) result\. Full display: (.+?)\. Use read", text
                )
                assert match and not old
                location = Path(match[1]).resolve(strict=True)
                assert location.is_relative_to(home) and location.is_file()
                assert hashlib.sha256(location.read_bytes()).digest() == seen[call]
                assert location == locators.setdefault(call, location)
        samples.append(
            {
                "tools": sum(len(text.encode()) for _, text in results),
                "recall": len(recalls[0].encode()),
                "count": len(results),
                "new": sum(
                    len(text.encode())
                    for key, text in results
                    if key.startswith(f"tool_{n - 1}_")
                ),
            }
        )
        if n != len(actions):
            return actions[n]
        assert "1 passed" in results[-1][1]
        assert unique_lines == {(str(i), str(j)) for i in range(COUNT) for j in range(LINES)}
        if not old:
            # Recovery is an *additional*, separately accounted request outside the paired window.
            assert locators, "No historical result was compacted"
            path = next(iter(locators.values()))
            restored.append(True)
            return [("read", dict(file_path=str(path), offset=1, limit=8))]
        return []

    sizes = []
    count = scripted(dsh, repo, env, b"Refund limit in ledger", choose, sizes=sizes)
    assert len(sizes) == count
    assert count == len(actions) + 1 + int(not old)
    assert old or len(restored) == 2
    (log,) = trace.glob("*.jsonl")
    raw = log.read_bytes()
    assert not any(
        s in raw
        for s in (
            b"Refund limit",
            b"DUMMY_",
            b"billing.py",
            b"synthetic-loopback-only",
            b"test_refund",
            b"postgresql:",
            b"Full display:",
        )
    )
    report = json.loads(
        subprocess.check_output(
            ["node", plugin / "report.mjs", log],
            env=env,
            cwd=repo,
            timeout=15,
        )
    )
    stats = report.get("retrieval")
    if not old and retrieval == "atlas-required":
        assert report["ranking"] == "ATLAS_BGE+LOCAL_BM25"
        assert stats["requested"] == retrieval and stats["current"] and not stats["reasons"]
        assert (
            stats["dense_hits"] and stats["bm25_hits"] and stats["scored"] and stats["admitted"]
        )
    else:
        assert report["ranking"] == "LOCAL_BM25" and not report["degraded"]
    checks = report["verification"]
    assert checks["minimumPassSignals"] == 1 and checks["distinctFailedNodeIds"] == 1
    requests = [
        json.loads(line) for line in raw.splitlines() if json.loads(line)["event"] == "request"
    ]
    assert report["context"]["included"] == len(requests) == count
    for s, row in zip(samples, requests[: len(samples)], strict=True):
        assert s["recall"] == row["sizes"]["recall"]
        assert s["tools"] == sum(
            row["sizes"][k] for k in ("read", "write", "search", "shell", "detail", "other")
        )
    if not old:
        assert report["displays"]["shared"] == 8
        assert 0 < samples[17]["new"] <= 16384
        assert report["displays"]["history"]["replaced"] >= len(locators)
    return dict(
        ranking=report["ranking"],
        retrieval=stats,
        requests=len(samples),
        calls=len(seen),
        covered_lines=len(unique_lines),
        tests=[r["status"] for r in report["checks"]],
        recall_bytes=sum(s["recall"] for s in samples),
        tool_bytes=sum(s["tools"] for s in samples),
        peak_tool_bytes=max(s["tools"] for s in samples),
        batch_bytes=samples[17]["new"],
        recovered_displays=len(locators),
        recovery_probes=int(not old),
        request_body_bytes=sum(sizes[: len(samples)]),
        recovery_request_bytes=sum(sizes[len(samples) :]),
        per_request=samples,
    )


@pytest.mark.parametrize("tool", [read, shell])
def test_same_work_dsh_carry(service, repo, tmp_path, tool):
    compare(service, repo, tmp_path, tool, "lexical")


@pytest.mark.parametrize("tool", [read, shell])
def test_hybrid_dsh_carry(service, repo, tmp_path, tool):
    assert atlas.configured() and not os.getenv("CAIRN_RERANK_ENV")
    compare(service, repo, tmp_path, tool, "atlas-required")


def compare(service, repo, tmp_path, tool, retrieval):
    samples = repo / "samples"
    samples.mkdir()
    for i in range(COUNT):
        (samples / f"{i}.txt").write_text(
            "".join(f"DUMMY_{i}_{j}:" + "x" * 113 + "\n" for j in range(LINES))
        )
    vcs(repo, "add", "samples")
    vcs(repo, "commit", "-qm", "Synthetic files")
    _, _, minimum = workspace(service, repo)
    if retrieval == "atlas-required":
        assert sync(service)["indexed_memory_revision"] == service.status()["memory_revision"]
    results = {}
    with tempfile.TemporaryDirectory(dir=tmp_path) as base:
        for variant, product in [
            ("original", baseline(Path(base))),
            ("current", (PLUGIN, Path(sys.executable).with_name("cairn"))),
        ]:
            with tempfile.TemporaryDirectory(dir=tmp_path) as home:
                results[variant] = run(
                    repo,
                    Path(home),
                    tmp_path / "cfg",
                    minimum,
                    *product,
                    variant == "original",
                    tool,
                    retrieval,
                )
    a, b = results.values()
    assert all(a[key] == b[key] for key in ("requests", "calls", "covered_lines", "tests"))
    assert b["batch_bytes"] < a["batch_bytes"] and b["tool_bytes"] < a["tool_bytes"]
    print(f"CARRY_RESULT_{tool.__name__}", json.dumps(results, separators=(",", ":")))
