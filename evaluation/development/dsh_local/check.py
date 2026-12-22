"""Check the sanitized local evidence or assemble it from completed offline probes."""

import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "dsh_memory"
QUESTIONS = ("22025", "22040")
MODES = ("original", "lexical", "atlas-required")


def read(path):
    return json.loads(path.read_bytes())


def fingerprint():
    root = HERE.parents[2]
    product = hashlib.sha256()
    for pattern in (
        "src/cairn/*.py",
        "src/cairn/*.sql",
        "integrations/dsh/*.mjs",
        "integrations/dsh/package.json",
        "tests/integration/dsh_*.py",
        "evaluation/development/dsh_local/*.py",
    ):
        for p in sorted(root.glob(pattern)):
            product.update(p.relative_to(root).as_posix().encode() + b"\0")
            product.update(hashlib.sha256(p.read_bytes()).digest())
    return product.hexdigest()


def identities():
    files = (
        HERE / "protocol.md",
        HERE / "targets.json",
        HERE / "initial-22025.json",
        OLD / "frozen.json",
        OLD / "results.json",
    )
    return {
        str(p.relative_to(HERE.parent)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in files
    }


def previous_usage():
    # Only the existing assisted-arm redacted delivery and request counters.
    results = {}
    for row in read(OLD / "results.json")["sessions"]:
        if row["arm"] != "B" or row["q"] not in QUESTIONS:
            continue
        counts = row["carriage"]["bytes_across_requests"]
        results[row["q"]] = dict(
            requests=row["requests"],
            included=row["exact_memory_requests"],
            recall_bytes=counts["memory"],
            tool_bytes=sum(n for k, n in counts.items() if k != "memory"),
            shell_bytes=counts["shell"],
            read_bytes=counts["read"],
            detail_reads=len(row["memory"]["detail_reads"]),
            citations=sum(len(t["citations"]) for t in row["memory"]["selected"]),
            titles={t["ref"]: t["title"] for t in row["memory"]["selected"]},
            ranking=row["memory"]["ranking"],
            degraded=row["memory"]["degraded"],
        )
    return results


def collect(proof, log, controls, host):
    cases = {}
    for q in QUESTIONS:
        idx = read(proof / f"index-{q}.json")
        cases[q] = dict(
            index={
                k: idx[k]
                for k in ("pipeline", "documents", "built_documents", "reused_documents")
            },
            preflight=read(proof / f"actual-{q}-preflight.json"),
            profiles={mode: read(proof / f"actual-{q}-{mode}.json") for mode in MODES},
        )
    carry = {}
    for line in log.read_text().splitlines():
        if line.lstrip(".").startswith("CARRY_RESULT_"):
            tool, counts = line.lstrip(".").removeprefix("CARRY_RESULT_").split(" ", 1)
            assert tool not in carry and tool in {"read", "shell"}
            carry[tool] = json.loads(counts)
    (row,) = [
        s for s in controls.read_text().splitlines() if s.startswith("SEMANTIC_CONTROLS ")
    ]
    lines = host.read_text().splitlines()
    (fallback,) = [
        json.loads(s.removeprefix("encoder only "))
        for s in lines
        if s.startswith("encoder only ")
    ]
    blocked = {
        parts[3]: int(parts[5])
        for s in lines
        if s.startswith("blocked before transport ")
        for parts in [s.split()]
    }
    return dict(
        fallback=fallback,
        blocked_requests=blocked,
        controls=json.loads(row.split(" ", 1)[1]),
        implementation_sha256=fingerprint(),
        inputs=identities(),
        previous=previous_usage(),
        cases=cases,
        carry=carry,
    )


def check(data):
    assert data["inputs"] == identities() and data["previous"] == previous_usage()
    assert data["blocked_requests"] == {"stale": 0, "no-bge": 0}
    fallback = data["fallback"]
    assert fallback["requested"] == "auto" and fallback["ordering"] == "RRF"
    assert fallback["reasons"] == ["RERANKER_DEGRADED"] and not fallback["current"]
    assert fallback["dense_hits"] and fallback["bm25_hits"] and not fallback["scored"]
    assert not any(d["reranked"] for d in fallback["parent_channels"])
    controls = data["controls"]
    assert set(controls) == {"translation", "missing_path", "unrelated"}
    for name, row in controls.items():
        assert row["dense_hits"] and row["scored"] and not row["lexical"]
        assert row["hybrid"] == len(row["selected"])
        if name == "translation":
            assert row["correct_lesson"] and row["hybrid"] == 1 and not row["bm25_hits"]
        else:
            assert not row["hybrid"] and not row["correct_lesson"]
    targets = read(HERE / "targets.json")
    freeze = read(OLD / "frozen.json")["tasks"]
    initial = read(HERE / "initial-22025.json")
    assert initial["start"] == freeze["22025"]["origin"]["start"]
    assert initial["ranking"] == "ATLAS_BGE+LOCAL_BM25" and initial["retrieval"]["scored"]
    assert initial["hits"] == len(set(initial["facts"][:3]) & set(targets["22025"]["primary"]))
    for q in QUESTIONS:
        item = data["cases"][q]
        idx = item["index"]
        assert idx["documents"] == idx["built_documents"] == 648 and not idx["reused_documents"]
        assert (
            idx["pipeline"]
            == "91562c1705cc9f7cac47cf8447422afccc225bf2904aff3bb490d5c356c853f1"
        )
        assert item["profiles"].keys() == set(MODES)
        assert item["preflight"]["retrieval"]["requested"] == "atlas-required"
        history = data["previous"][q]
        assert (
            history["ranking"] == "LOCAL_BM25"
            and not history["degraded"]
            and not history["detail_reads"]
            and not history["citations"]
        )
        assert history["requests"] == history["included"]
        for mode in MODES:
            m = item["profiles"][mode]
            assert (
                m["mode"] == mode
                and m["question"] == q
                and m["start"] == freeze[q]["origin"]["start"]
            )
            assert 0 < m["json_bytes"] <= 3800 and m["recall_bytes"] > m["json_bytes"]
            assert m["loopback_requests"] == 1 + len(m["scripted_reads"])
            titles = m["titles"]
            assert [titles[f"W{i + 1}"] for i in range(len(m["wiki"]))] == m["wiki"]
            assert [titles[f"D{i + 1}"] for i in range(len(m["deferred"]))] == m["deferred"]
            raw = [titles[r] for r in sorted(titles) if r.startswith("E")]
            items = list(zip(m["kinds"], raw, strict=True))
            assert (
                list(dict.fromkeys(v for k, v in items if k == "IMPLEMENTATION_FACT"))
                == m["facts"]
            )
            assert [v for k, v in items if k == "LESSON"] == m["lessons"]
            assert len(m["relations"]) == m["links"]
            assert all(a in titles and b in titles for a, _, b in m["relations"])
            assert set(m["sources"]) == {r for r in titles if r.startswith("W")}
            for refs in m["sources"].values():
                assert refs and all(r.startswith("E") and r in titles for r in refs)
            assert set(m["fragments"]) == set(m["scripted_reads"])
            for ref, fragment in m["fragments"].items():
                assert ref in titles and 0 < fragment["bytes"] <= 2048
                assert type(fragment["complete"]) is bool
                if ref.startswith("W"):
                    assert fragment["complete"]
            assert m["atlas_positions"].keys() <= titles.keys()
            first = m["facts"][:3]
            assert len(set(m["facts"])) == len(m["facts"])
            assert m["shown"] == len(first)
            assert m["hits"] == len(set(first) & set(targets[q]["primary"]))
            assert m["primary_count"] == len(targets[q]["primary"])
            assert m["all_primary"] == sorted(set(m["facts"]) & set(targets[q]["primary"]))
            for key in ("adjacent", "distractors"):
                assert m[key] == sorted(set(first) & set(targets[q][key]))
            assert m["rules"] == 0
            if mode == "original":
                assert m["recall_bytes"] * history["included"] == history["recall_bytes"]
                assert titles == history["titles"]
                assert not m["retrieval"] and not m["scripted_reads"]
                assert not m["wiki"] and not m["labels"]
            else:
                s = m["retrieval"]
                assert s["requested"] == mode and not s["reasons"]
                assert s["task_bytes"] == len(freeze[q]["task"].encode())
                assert 0 < s["query_bytes"] <= s["task_bytes"]
                if m["wiki"]:
                    assert "W1" in m["scripted_reads"]
                if mode == "atlas-required":
                    assert s["current"] and s["ordering"] == "RERANKER"
                    assert (
                        s["dense_hits"] > 0
                        and s["bm25_hits"] > 0
                        and 0 < s["scored"] <= s["parents"] <= 5
                    )
                    assert s["admitted"] == len(m["atlas_positions"])
                    channels = s["parent_channels"]
                    assert (
                        len(channels) == s["parents"]
                        and sum(c["reranked"] for c in channels) == s["scored"]
                    )
                    positions = set(m["atlas_positions"].values())
                    assert len(positions) == s["admitted"]
                    assert all(1 <= pos <= len(channels) for pos in positions)
                    assert all(
                        set(c) == {"dense", "bm25", "reranked"}
                        and all(type(x) is bool for x in c.values())
                        for c in channels
                    )
                    assert m["ranking"] == "ATLAS_BGE+LOCAL_BM25"
                    assert item["preflight"]["ranking"] == m["ranking"]
                    assert item["preflight"]["retrieval"] == s
                    assert item["preflight"]["displayBytes"] == m["recall_bytes"]
                else:
                    assert s["ordering"] == "NONE" and not s["parents"]
            if mode != "atlas-required":
                assert m["ranking"] == "LOCAL_BM25" and not m["atlas_positions"]
    assert set(data["carry"]) == {"read", "shell"}
    for pair in data["carry"].values():
        a, b = pair["original"], pair["current"]
        assert a["ranking"] == "LOCAL_BM25" and a["retrieval"] is None
        assert b["ranking"] == "ATLAS_BGE+LOCAL_BM25"
        stats = b["retrieval"]
        assert (
            stats["requested"] == "atlas-required" and stats["current"] and not stats["reasons"]
        )
        assert (
            stats["dense_hits"] and stats["bm25_hits"] and stats["scored"] and stats["admitted"]
        )
        for arm in (a, b):
            rows = arm["per_request"]
            assert len(rows) == arm["requests"] == 28 and arm["calls"] == 33
            assert arm["covered_lines"] == 768 and arm["tests"] == [
                "ASSERTION_FAILED",
                "PASS_SIGNAL",
            ]
            assert [r["count"] for r in rows] == [0, *range(1, 17), 20, *range(24, 34)]
            assert sum(r["tools"] for r in rows) == arm["tool_bytes"]
            assert sum(r["recall"] for r in rows) == arm["recall_bytes"]
            assert max(r["tools"] for r in rows) == arm["peak_tool_bytes"]
            assert rows[17]["new"] == arm["batch_bytes"]
            assert arm["request_body_bytes"] >= arm["recall_bytes"] + arm["tool_bytes"]
        assert b["batch_bytes"] <= 16384 < a["batch_bytes"]
        assert (
            b["recovered_displays"] > 0
            and b["recovery_probes"] == 1
            and b["recovery_request_bytes"] > 0
        )
        assert a["recovery_probes"] == a["recovery_request_bytes"] == 0


def summarize(data):
    print(
        "Checked-out product and probe files match recorded build:",
        data["implementation_sha256"] == fingerprint(),
    )
    for mode in MODES:
        rows = [data["cases"][q]["profiles"][mode] for q in QUESTIONS]
        hit = sum(r["hits"] for r in rows)
        shown = sum(r["shown"] for r in rows)
        total = sum(r["primary_count"] for r in rows)
        for row in rows:
            aliases = {key: row["titles"][key] for key in row["atlas_positions"]}
            print(
                row["question"],
                mode,
                "selected",
                row["facts"],
                "Atlas overlap",
                aliases,
                "recall bytes",
                row["recall_bytes"],
            )
        print(
            mode,
            "primary in first 3",
            f"{hit}/{shown}" if shown else "undefined",
            "coverage",
            f"{hit}/{total}",
            "Atlas overlap",
            [r["atlas_positions"] for r in rows],
        )
    for key, pair in data["carry"].items():
        a, b = pair["original"], pair["current"]
        print(
            key,
            "carried tool bytes after initial display",
            [
                row["tool_bytes"] - sum(request["new"] for request in row["per_request"])
                for row in (a, b)
            ],
        )
        for k in ("tool_bytes", "recall_bytes", "request_body_bytes"):
            print(key, k, a[k], b[k], f"{100 * (1 - b[k] / a[k]):.2f}% reduction")
        print(
            key,
            "with recovery probe",
            f"{100 * (1 - (b['request_body_bytes'] + b['recovery_request_bytes']) / a['request_body_bytes']):.2f}% reduction",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--collect",
        nargs=4,
        type=Path,
        metavar=("PROOF", "CARRY_LOG", "CONTROL_LOG", "ATLAS_LOG"),
    )
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Do not disable assertions")
    results = collect(*args.collect) if args.collect else read(HERE / "results.json")
    check(results)
    if args.collect:
        print(json.dumps(results, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        summarize(results)
