"""Read-only, local-only query on an isolated, already seeded Django starting tree."""

import argparse
import ast
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "tests")]

from bridge import Reader, bind_reader  # noqa: E402
from integration.dsh_carry_case import baseline  # noqa: E402
from integration.dsh_transport import PLUGIN, scripted, settings  # noqa: E402


def read(path):
    return json.loads(path.read_bytes())


def verify_tree(repo):
    from cairn.binding import marker

    dirty = subprocess.check_output(["git", "status", "--porcelain", "-uall"], cwd=repo)
    assert dirty == b"?? .cairn/project.yaml\n"
    assert (repo / ".cairn/project.yaml").read_bytes() == marker("django")


def snapshot(root, q):
    case = root / q
    frozen = read(HERE.parent / "dsh_memory/frozen.json")["tasks"][q]
    orig, built, material = [
        read(case / f"{key}.json") for key in ("origin", "build", "material")
    ]
    for key in ("start", "tree", "reachable_sha256", "commits_available"):
        assert orig[key] == frozen["origin"][key]
    for key in ("commits", "files", "head", "facts_sha256", "history_sha256"):
        assert built[key] == frozen["import_result"][key]
    assert (
        orig["commits_available"] == 2048 and built["commits"] == 1800 and built["files"] == 644
    )
    assert material["published_pages"] == 2 and material["records"] == 646
    assert [r["commit"] for r in material["lessons"]] == [
        r["commit"] for r in frozen["material"]["lessons"]
    ]
    repo = case / "base"
    assert (
        subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo).decode().strip()
        == orig["start"]
    )
    verify_tree(repo)
    return repo, frozen["task"], orig["start"], material["revision"]


def score(q, display):
    # Called only after dsh has closed. Neither product nor bridge receives the target list.
    targets = read(HERE / "targets.json")[q]
    evidence = display["evidence"]
    facts = list(
        dict.fromkeys(e["title"] for e in evidence if e["kind"] == "IMPLEMENTATION_FACT")
    )
    first = facts[:3]
    hits = set(first) & set(targets["primary"])
    labels = [
        t["check_label"] for e in evidence for t in e.get("tests", []) if "check_label" in t
    ]
    return dict(
        ranking=display["ranking"],
        facts=facts,
        hits=len(hits),
        shown=len(first),
        primary_count=len(targets["primary"]),
        adjacent=sorted(set(first) & set(targets["adjacent"])),
        distractors=sorted(set(first) & set(targets["distractors"])),
        all_primary=sorted(set(facts) & set(targets["primary"])),
        rules=len(display["rules"]),
        lessons=[e["title"] for e in evidence if e["kind"] == "LESSON"],
        wiki=[w["title"] for w in display["wiki"]],
        links=len(display.get("links", [])),
        labels=labels,
        deferred=[e["title"] for e in display.get("more", [])],
        partial=display["partial"],
    )


def verify_labels(repo, display):
    # Resolve to an actual method and assertion line without importing project
    # code. This is a location check, never a test execution or pass signal.
    for item in display["evidence"]:
        for loc in item.get("tests", []):
            if "check_label" not in loc:
                continue
            package, cls, method = loc["check_label"].rsplit(".", 2)
            path = repo / "tests" / Path(*package.split(".")).with_suffix(".py")
            assert path.relative_to(repo).as_posix() == loc["path"]
            assert path.resolve(strict=True).is_relative_to(repo / "tests")
            tree = ast.parse(path.read_bytes())
            (suite,) = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls]
            (case,) = [
                n
                for n in suite.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == method
            ]
            assert case.lineno <= loc["assertion_line"] <= case.end_lineno
            assert any(
                n.lineno == loc["assertion_line"]
                and (
                    isinstance(n, ast.Assert)
                    or isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute)
                    and n.func.attr.startswith("assert")
                )
                for n in ast.walk(case)
                if hasattr(n, "lineno")
            )


def inspect_profile(repo, task, reader, home, plugin):
    dsh, env = settings(home, os.environ["CAIRN_CONFIG"])
    # The child gets the Unix reader only, including in the original lexical replay.
    del env["CAIRN_DSN"], env["CAIRN_CONFIG"]
    assert not any(k.startswith("CAIRN_") for k in env)
    trace = home / "trace"
    trace.mkdir(mode=0o700)
    reached, calls, recall_bytes, fragments = [], [], [], {}
    original = reader.mode == "original"

    def choose(n, recalls, results):
        assert reader.memory and len(recalls) == 1 and len(results) == n
        reader.delivered = True
        recall_bytes.append(len(recalls[0].encode()))
        shown = json.loads(recalls[0].splitlines()[-1])
        if not n:
            if original:
                assert shown == reader.memory
            else:
                assert shown == reader.envelope["display"]
                if shown["wiki"]:
                    calls.append("W1")
                if shown["evidence"]:
                    calls.append("E1")
                if shown.get("more"):
                    calls.append("D1")
            reached.append(shown)
        else:
            assert shown == reached[0] and reader.details == n
            reply = json.loads(results[-1][1])
            ref = calls[n - 1]
            source = reader.memory[{"W": "wiki", "E": "evidence", "D": "more"}[ref[0]]][0]
            assert reply["authority"] is False and reply["offset"] == 0 and reply["text"]
            assert reply["version"] == source.get("version", source.get("page_version"))
            fragments[ref] = {
                "bytes": len(results[-1][1].encode()),
                "complete": reply["next"] is None,
            }
            if ref == "W1":
                assert reply["text"] == shown["wiki"][0]["body"] and reply["next"] is None
        if n == len(calls):
            return []
        return [("cairn_read", {"ref": calls[n]})]

    with bind_reader(home, reader) as client:
        cmd = [
            "node",
            plugin / "install.mjs",
            "--env-only",
            "--cairn",
            client,
            "--details",
            "--check-labels",
            "--trace-dir",
            trace,
            "--memory-bytes",
            "3800",
            "--tool-bytes",
            "8192",
            "--source-root",
            "django",
            "--tests-root",
            "tests",
        ]
        if not original:
            cmd.extend(["--retrieval", reader.mode])
        subprocess.run(cmd, cwd=repo, env=env, capture_output=True, check=True, timeout=15)
        n = scripted(dsh, repo, env, task.encode(), choose)
    (tracefile,) = trace.glob("*.jsonl")
    rows = [json.loads(s) for s in tracefile.read_bytes().splitlines()]
    report = json.loads(
        subprocess.check_output(
            ["node", plugin / "report.mjs", tracefile],
            cwd=repo,
            env=env,
            timeout=15,
        )
    )
    delivered = reached[0]
    assert n == 1 + reader.details and n == report["context"]["included"]
    assert report["revision"] == reader.revision and report["head"] == reader.head
    assert len(recall_bytes) == n and len(set(recall_bytes)) == 1
    assert report["context"]["bytesAcrossRequests"]["recall"] == sum(recall_bytes)
    first = rows[0]
    size = len(json.dumps(delivered, separators=(",", ":"), ensure_ascii=False).encode())
    assert size == first["bytes"] <= 3800
    assert not report["checks"] and not any(item["citations"] for item in report["items"])
    by_ref = {item["ref"]: item for item in report["items"]}
    for i, ref in enumerate(calls, 1):
        assert by_ref[ref]["details"] == [i] and by_ref[ref]["detailRequests"][0] == i + 1
    if not original:
        verify_labels(repo, delivered)
        assert report["retrieval"] == reader.envelope["retrieval"]
        for link in delivered.get("links", []):
            assert link["from"] in by_ref and link["to"] in by_ref
        for i, page in enumerate(delivered["wiki"], 1):
            assert page["authority"] is False
            assert by_ref[f"W{i}"]["references"] == [r["ref"] for r in page["references"]]
    atlas = {ref: v["atlasRank"] for ref, v in by_ref.items() if v.get("atlasRank")}
    if reader.mode == "atlas-required":
        counters = report["retrieval"]
        for ref, rank in atlas.items():
            assert by_ref[ref]["atlasChannels"] == counters["parent_channels"][rank - 1]
        assert first["indexed"] == first["revision"] and counters["current"]
        assert report["ranking"] == "ATLAS_BGE+LOCAL_BM25" and not report["degraded"]
        assert (
            counters["dense_hits"] and counters["scored"] and counters["admitted"] == len(atlas)
        )
    titles = {
        f"{prefix}{i}": e["title"]
        for prefix, key in (("E", "evidence"), ("W", "wiki"), ("D", "more"))
        for i, e in enumerate(delivered.get(key, []), 1)
    }
    assert set(titles) == set(by_ref)
    return delivered, dict(
        json_bytes=size,
        recall_bytes=recall_bytes[0],
        titles=titles,
        kinds=[item["kind"] for item in delivered["evidence"]],
        fragments=fragments,
        relations=[
            [link["from"], link["type"], link["to"]] for link in delivered.get("links", [])
        ],
        sources={
            f"W{i}": [r["ref"] for r in w["references"]]
            for i, w in enumerate(delivered["wiki"], 1)
        },
        atlas_positions=atlas,
        retrieval=report.get("retrieval"),
        scripted_reads=calls,
        loopback_requests=n,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("question", choices=("22025", "22040"))
    parser.add_argument("mode", choices=("original", "lexical", "atlas-required", "preflight"))
    if not __debug__:
        raise SystemExit("Do not disable assertions")
    args = parser.parse_args()
    q, mode = args.question, args.mode
    repo, task, head, revision = snapshot(args.cases.resolve(), q)
    if mode == "preflight":
        # Direct reader check is independent of the isolated dsh bridge below.
        env = {
            k: v
            for k, v in os.environ.items()
            if k
            in {
                "PATH",
                "HOME",
                "LANG",
                "HF_HOME",
                "CUDA_VISIBLE_DEVICES",
                "CAIRN_DSN",
                "CAIRN_CONFIG",
                "CAIRN_ATLAS_ROOT",
                "CAIRN_ATLAS_PYTHON",
                "CAIRN_ATLAS_DSN",
                "CAIRN_MILVUS_COLLECTION",
                "CAIRN_MILVUS_URI",
            }
        }
        out = subprocess.check_output(
            [
                "node",
                PLUGIN / "run.mjs",
                "--recall-check",
                "--cairn",
                Path(sys.executable).with_name("cairn"),
                "--retrieval",
                "atlas-required",
                "--check-labels",
                "-",
            ],
            input=task.encode(),
            cwd=repo,
            env=env,
            timeout=245,
        )
        verify_tree(repo)
        print(json.dumps(json.loads(out), sort_keys=True))
        return
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        plugin, cli = (
            baseline(home / "baseline")
            if mode == "original"
            else (PLUGIN, Path(sys.executable).with_name("cairn"))
        )
        reader = Reader(repo, cli, mode, task, head, revision)
        visible, stats = inspect_profile(repo, task, reader, home, plugin)
    verify_tree(repo)
    print(
        json.dumps(
            dict(question=q, mode=mode, start=head, **score(q, visible), **stats),
            ensure_ascii=False,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
