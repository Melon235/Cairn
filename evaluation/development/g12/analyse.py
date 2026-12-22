"""Apply frozen measures to private G12 evidence, without reading any helper conversation."""

import argparse
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import grade_evidence
import history
import metrics
import seal

G = Path(__file__).resolve().parent
FACTS = history.read("facts.json")
CAL = history.read("calibration.json")
ORDER = history.read("order.json")
ARGS = history.read("briefs.json")
MINIMUM = history.read("minimum.json")
LOCATIONS = history.read("locations.json")


def read(path):
    return json.loads(path.read_bytes())


def optional(path, fallback=None):
    return read(path) if path.is_file() else fallback


def rows(path):
    return (
        [json.loads(line) for line in path.read_bytes().splitlines()] if path.is_file() else []
    )


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def assertion_from_test(failure, tests):
    """Use the innermost frame in pytest --tb=short. Missing origin never earns credit."""
    msg = failure.get("message", "")
    if msg != "AssertionError" and not msg.startswith(
        ("assert ", "AssertionError:", "Failed: DID NOT RAISE ")
    ):
        return False
    frames = re.findall(r"^(\S[^\r\n]*?):[0-9]+: in [^\r\n]+$", failure.text or "", re.M)
    return bool(frames and frames[-1] in tests)


def verify_replay(folder, label, result, submission, *, tests):
    """Link a clean replay to the sealed delivery and actual JUnit results."""
    if result["submission"] != submission:
        raise ValueError("Replay belongs to another submission")
    log = folder / (label + ".log")
    xml = folder / (label + ".xml")
    if result["exit"] is None:
        if tests or result["command"] or result["outcomes"] or log.exists() or xml.exists():
            raise ValueError("Unexpected evidence on an empty replay")
        return []
    cmd = result["command"]
    if (
        not tests
        or cmd[1:10]
        != [
            "-B",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-p",
            "pytest_asyncio.plugin",
            "--tb=short",
        ]
        or len(cmd) < 11
        or not cmd[10].startswith("--junitxml=")
        or Path(cmd[10].partition("=")[2]).name != xml.name
        or cmd[11:] != sorted(tests)
    ):
        raise ValueError("Replay command and sealed tests differ")
    if (
        sha(log) != result["log_sha256"]
        or (sha(xml) if xml.is_file() else None) != result["xml_sha256"]
    ):
        raise ValueError("Missing or changed replay evidence")
    actual = {}
    assertions = []
    if xml.is_file() and result["exit"] != 124:
        for case in ET.parse(xml).iter("testcase"):
            key = case.attrib.get("classname", "") + "::" + case.attrib["name"]
            failure = case.find("failure")
            if failure is not None and assertion_from_test(failure, tests):
                assertions.append(key)
            flags = (k for k in ("error", "skipped", "failure") if case.find(k) is not None)
            actual[key] = "duplicate" if key in actual else next(flags, "passed")
    if actual != result["outcomes"]:
        raise ValueError("Replay outcomes do not match JUnit")
    return sorted(k for k in assertions if actual[k] == "failure")


def check_seed(folder, ident, arm):
    event = read(folder / "seed.json")
    assert event["source"] == history.equivalent(ident)
    rules, lesson, wiki = history.fixtures(ident, arm)
    trace = event["trace"]
    assert len(trace) == 3 + int(bool(lesson))
    for i, rule in enumerate(rules):
        assert trace[i]["request"]["operations"] == [{"op": "create", "record": rule}]
        assert trace[i]["review"]["decision"] == "approved"
    overview = trace[2]["request"]["wiki_changes"][0]
    assert overview["sections"][0]["body"] == "\n".join(r["body"] for r in rules)
    assert {e["memory_id"] for e in overview["references"]} == {
        r["review"]["memory_id"] for r in trace[:2]
    }
    if lesson:
        assert trace[-1]["request"]["operations"] == [{"op": "create", "record": lesson}]
        assert trace[-1]["request"]["wiki_changes"] == [wiki]
    status = event["status"]
    assert status["wiki"]["needs_review"] == 0 and status["wiki"]["total"] == 1 + bool(lesson)
    assert status["code_snapshot"]["head_commit"] == FACTS[ident]["start"]
    assert not status["code_snapshot"]["dirty_patch_sha256"]
    assert not status["code_snapshot"]["untracked_manifest_sha256"]
    return event


def ready(st):
    rev = st["committed_memory_revision"]
    return (
        not st["degradation_reasons"]
        and rev == st["indexed_memory_revision"] == st["projected_memory_revision"]
    )


def check_retrieval(folder, ident, arm):
    seed = check_seed(folder, ident, arm)
    idx = read(folder / "index.json")
    rev = idx["status"]["committed_memory_revision"]
    assert ready(idx["status"]) and rev == seed["status"]["committed_memory_revision"]
    ctx = optional(folder / "context.json")
    reread = optional(folder / "read.json")
    calls = [read(f) for f in sorted((folder / "mcp").glob("*.json"))]
    requests = [c for c in calls if c["tool"] == "context_get"]
    brief = ARGS[ident]
    for call in requests:
        t = call["input"]
        text = brief["brief"] + ("\n" + brief["handoff"] if "handoff" in brief else "")
        assert t["task"] == text and t["scope"] == {"modules": [brief["module"]]}
        assert t["token_budget"] == 32000 and t["phase"] == "implement"
    uses = Counter(c["tool"] for c in calls)
    common = dict(
        calls=dict(uses),
        call_failures=sum(c["exit"] != 0 for c in calls),
        seed_seconds=metrics.rounded(seed["seconds"]),
        index_seconds=metrics.rounded(idx["seconds"]),
        documents=idx["sync"]["documents"],
    )
    if not ctx:
        return dict(
            bge=False,
            version_read=False,
            timing_ms={},
            parents=None,
            distinct_sources=None,
            cold=None,
            dense_hits=None,
            bm25_hits=None,
            complete=False,
            lesson_in_context=False,
            lesson_in_ranked=False,
            wiki_in_ranked=False,
            lesson_wiki_in_ranked=False,
            **common,
        )
    assert requests[-1]["result"] == ctx
    assert ctx["committed_memory_revision"] == rev
    docs = ctx["supporting_documents"]
    ordering = sorted({r["ordering"] for r in docs})
    bge = (
        ordering == ["RERANKER"]
        and all(r["scores"]["rerank_score"] is not None for r in docs)
        and ctx["retrieval_mode"] == "STRUCTURED+HYBRID"
        and not ctx.get("rerank_trace")
        and not ctx["degradation_reasons"]
    )
    hits = {(d.get("memory_id"), d.get("record_version")) for d in docs}
    wiki = {(d.get("page_id"), d.get("page_version")) for d in docs}
    lessons = {(r["memory_id"], r["record_version"]) for r in ctx["lessons"]}
    expected = "fact" in FACTS[ident]
    rules = {(r["memory_id"], r["record_version"]) for r in ctx["mandatory_constraints"]}
    pages = {
        (r["page_id"], r["published_page_version"]) for r in idx["status"]["wiki"]["items"]
    }
    ok = False
    if reread:
        records = {(r["memory_id"], r["record_version"]) for r in reread["records"]}
        retrieved = {(p["page_id"], p["page_version"]) for p in reread["wiki"]}
        ok = (
            len(lessons) == int(expected)
            and len(rules) == 2
            and records == lessons | rules
            and pages == retrieved
            and uses["memory_get"] >= len(records)
            and uses["wiki_get"] >= len(retrieved)
            and all(
                (ref["memory_id"], ref["record_version"]) in records
                for p in reread["wiki"]
                for ref in p["references"]
            )
        )
    timing = ctx.get("retrieval_timings", {})
    return dict(
        **common,
        bge=bge,
        ordering=ordering,
        parents=len(docs),
        distinct_sources=len((hits & (lessons | rules)) | (wiki & pages)),
        distinct_rules=len(hits & rules),
        distinct_pages=len(wiki & pages),
        dense_hits=docs[0]["dense_hits"] if docs else None,
        bm25_hits=docs[0]["bm25_hits"] if docs else None,
        cold=not timing["reused_worker"] if timing else None,
        timing_ms=timing or {},
        degradation=ctx["degradation_reasons"],
        complete=ctx["coverage"]["complete"],
        lesson_in_context=bool(lessons),
        lesson_in_ranked=bool(hits & lessons),
        wiki_in_ranked=bool(wiki & pages),
        lesson_wiki_in_ranked=any(p == "earlier-checks" for p, _ in wiki & pages),
        version_read=ok,
    )


def immutable(data):
    return {
        k: v
        for k, v in data.items()
        if k not in {"projection_status", "index_status", "archive_due"}
    }


def confirmed(folder):
    """An acknowledgement recovered by probing cannot stand in for another read."""
    receipt = optional(folder / "receipt.json")
    again = optional(folder / "recovered.json")
    if not receipt or not again or immutable(again) != immutable(receipt):
        return False
    steps = rows(folder / "coordinator.jsonl")
    for step in reversed(steps):
        if step["name"] != "receipt" or step["exit"] != 0 or step["actor"] != "coordinator":
            continue
        for file in (folder / "mcp").glob("*-change_get.json"):
            query = read(file)
            if (
                step["start"] <= query["start"] <= query["end"] <= step["end"]
                and query["tool"] == "change_get"
                and query["exit"] == 0
                and query["input"]["idempotency_key"] == receipt["change_id"]
                and immutable(query["result"]) == immutable(again)
            ):
                return True
    return False


def closure(folder, ident, arm, record, runs):
    first = optional(folder / "receipt.json")
    verified = confirmed(folder)
    post = optional(folder / "post.json")
    if not first:
        return dict(recovered=False, caught_up=False, archive=False)
    assert first["knowledge_effect"] == "NO_KNOWLEDGE_CHANGE"
    assert first["durability"] == "COMMITTED" and first["change_id"] == "work-close"
    assert sorted(first["changed_paths"]) == sorted(record["files"])
    reviews = first.get("lesson_reviews", [])
    assert arm in ("A", "B") and len(reviews) == 1
    checks = []
    if reviews:
        (review,) = reviews
        records = read(folder / "read.json")["records"]
        (lesson,) = (r for r in records if r["kind"] == "LESSON")
        assert all(lesson[k] == review[k] for k in ("memory_id", "record_version"))
        plan = lesson["diagnosis"]["verification"]["checks"]
        assert [r["check_id"] for r in review["results"]] == [r["check_id"] for r in plan]
        for expected, actual in zip(plan, review["results"], strict=True):
            checks.append(actual["status"])
            if actual["status"] not in {"PASSED", "FAILED"}:
                continue
            assert not expected.get("gap")
            key = expected["test_source_id"]
            assert key == actual["evidence_id"]
            (source,) = (s for s in first["test_evidence"] if s["source_id"] == key)
            (src,) = (s for s in lesson["sources"] if s["source_id"] == key)
            assert source == src
            assert source["content_sha256"] == FACTS[ident]["files"][source["path"]]
            expected_node = source["path"][:-3].replace("/", ".") + "::" + source["symbol"]
            names = {k for k in FACTS[ident]["tests"] if k.split("[", 1)[0] == expected_node}
            observed = [
                r
                for r in runs
                if r["kind"] == "test"
                and {source["path"], source["path"] + "::" + source["symbol"]}.intersection(
                    r["selectors"]
                )
            ]
            assert observed and names
            last = observed[-1]
            assert source["path"] not in last["files"]
            assert (
                last["check_scope"] == record["check_scope"]
                and last["files"] == record["files"]
            )
            assert last["tested_files"][source["path"]] == source["content_sha256"]
            assert last["exit"] in (0, 1)
            assert names == {k for k in last["outcomes"] if k.split("[", 1)[0] == expected_node}
            states = {last["outcomes"][k] for k in names}
            if actual["status"] == "PASSED":
                assert states == {"passed"} and last["exit"] == 0
            else:
                assert "failure" in states and last["exit"] == 1
    caught_up = archive = False
    if post:
        assert verified
        assert post["closure"]["memory_closure"] == "COMMITTED"
        assert post["closure"]["receipt_id"] == first["receipt_id"]
        caught_up = (
            ready(post["status"])
            and post["status"]["committed_memory_revision"] == first["memory_revision"]
        )
        if "recovered_after_sync" in post:
            assert immutable(post["recovered_after_sync"]) == immutable(first)
        archive = post["archive"]["status"] == "VERIFIED"
    return dict(
        recovered=verified,
        caught_up=caught_up,
        archive=archive,
        initial_index=first["index_status"],
        checks=dict(Counter(checks)),
        sync_seconds=metrics.rounded(post["sync_seconds"]) if post else None,
        archive_seconds=metrics.rounded(post.get("archive_seconds")) if post else None,
        reused=post["sync"]["reused_documents"] if post else None,
    )


def check_delivery(folder, ident, record, grade, runs):
    logged = {p.name for p in folder.glob("[0-9]*.log")}
    evidence = {r["log"] for r in rows(folder / "handoff.jsonl") + runs}
    if logged != evidence:
        raise ValueError("Unaccounted test log, withhold scoring for attribution")
    seal.verify_logs(folder)
    if record:
        seal.verify(folder, record)
        assert record["case"] == ident and record["start"] == FACTS[ident]["start"]
        assert not record["production"].keys() & record["tests"].keys()
        for key, v in record["files"].items():
            if v is not None:
                assert sha(folder / "files" / key) == v
        if grade:
            assert grade["submission"] == sha(folder / "delivery.json")
        if not record["scope"]:
            assert record["files"] == {**record["production"], **record["tests"]}
            for key in record["production"]:
                assert key.startswith(ARGS[ident]["area"] + "/") and key.endswith(".py")
            for key in record["tests"]:
                assert key.startswith("tests/") and Path(key).match("test_*.py")
    for run in runs:
        assert sha(folder / run["log"]) == run["log_sha"]
        for h in [*run["production"].values(), *run["tests"].values()]:
            assert sha(folder / "objects" / h) == h
        assert not record or run.get("mono_end", run["end"]) <= record.get(
            "mono", record["time"]
        )


def verification(folder, ident, arm, record, runs, start):
    prior = optional(folder / "handoff.json")
    assert bool(prior) == ident.startswith("H")
    if prior:
        assert rows(folder / "handoff.jsonl") == [prior]
        assert prior["exit"] == 0 and prior["kind"] == "handoff"
        assert prior["outcomes"] == dict.fromkeys(FACTS[ident]["tests"], "passed")
        assert not prior["files"] and (not start or prior["end"] <= start["start"])
    observed = ([prior] if prior else []) + [r for r in runs if r["kind"] == "test"]
    for r in observed:
        assert (
            r["check_scope"]["project_id"] == "atlasrag"
            and r["check_scope"]["workspace_id"] == "lab"
        )
        assert sha(folder / r["log"]) == r["log_sha"]
        if r["xml_sha"]:
            assert sha((folder / r["log"]).with_suffix(".xml")) == r["xml_sha"]
    if record and not record["scope"]:
        for r in observed:
            assert (
                r["check_scope"]["runtime_fingerprint"]
                == record["check_scope"]["runtime_fingerprint"]
            )
            if r["files"] == record["files"]:
                assert r["check_scope"] == record["check_scope"]
    plans = [read(p) for p in sorted((folder / "plans").glob("*.json"))]
    kinds = Counter()
    actions = Counter()
    for item in plans:
        kinds[item["reason"]] += 1
        ids = [i["key"] for i in MINIMUM[ident]]
        assert item["request"]["targets"] == MINIMUM[ident]
        assert set(ids) == ARGS[ident]["minimum"].keys()
        assert item["handoff"] is not None and arm in {"A", "B"}
        assert item["request"]["minimum_keys"] == ids
        assert item["handoff"]["decisions"] == item["decisions"]
        assert ("regressions" in item["request"]) == (arm == "B")
        assert [t["key"] for t in item["request"]["targets"]] == ids
        assert sorted(k for r in item["decisions"] for k in r["keys"]) == sorted(ids)
        for dec in item["decisions"]:
            actions[dec["action"]] += 1
            if dec["action"] == "COVERED":
                assert any(
                    r["exit"] == 0
                    and r["xml_sha"] == dec["evidence_sha256"]
                    and r["end"] <= item["time"]
                    and r["check_scope"] == item["request"]["scope"]
                    for r in observed
                )
    return dict(
        repeats=metrics.repeated_checks(runs, prior),
        planning_calls=dict(kinds),
        decisions=dict(actions),
        first_plan=[r["action"] for r in plans[0]["decisions"]] if plans else [],
    )


def trial(base, slot, info, decision, *, control=False):
    folder = base / "events" / slot
    ident = info["case"]
    arm = info["arm"]
    start = optional(folder / "opened.json")
    args = FACTS[ident]
    assert info["start"] == args["start"]
    loc = optional(folder / "locate.json")
    record = optional(folder / "delivery.json")
    actions = rows(folder / "actions.jsonl")
    coordinator = rows(folder / "coordinator.jsonl")
    assert all(
        a["actor"] == "coordinator"
        and a["name"] in {"writeback", "receipt"}
        and record
        and a["mono"] >= record["mono"]
        for a in coordinator
    )
    assert not any(a["name"] in {"writeback", "receipt", "submit"} for a in actions)
    runs = rows(folder / "runs.jsonl")
    history_names = args.get("tests", [])
    handoff = optional(folder / "handoff.json", {}).get("outcomes", {})
    grade = optional(base / "graded" / slot / "grade.json")
    check_delivery(folder, ident, record, grade, runs)
    blank = {s: {"outcomes": {}, "exit": None} for s in ["start", "candidate"]}
    extra = optional(base / "extra" / slot / "extra.json", blank) if record else blank
    if record and (base / "extra" / slot / "extra.json").is_file():
        assert set(extra) == {"start", "candidate"}
        for label, result in extra.items():
            verify_replay(
                base / "extra" / slot,
                label,
                result,
                sha(folder / "delivery.json"),
                tests=record["tests"],
            )
            assert (result["exit"] is not None) == bool(record["tests"])
    report = optional(folder / "report.json", {})
    meta = optional(base / "metadata" / (slot + ".json"), {})
    good = metrics.qualified(
        record, grade, decision.get("violations"), fault=decision.get("fault")
    )
    if grade:
        grade_evidence.verify(
            base / "graded" / slot,
            folder / "delivery.json",
            optional(folder / "grade-time.json"),
            CAL[ident],
            control=control,
        )
    # UTC timestamps support audit only. Durations use one shared monotonic clock.
    assert slot.startswith("dry") == control
    timeline = metrics.timings(
        start["mono"] if start else None,
        loc,
        [r | {"end": r["mono_end"]} for r in runs],
        record | {"time": record["mono"]} if record else None,
        [a | {"end": a["mono_end"]} for a in actions + coordinator],
        extra,
    )
    if record and start:
        assert record["seconds"] == (record["mono"] - start["mono"]) / 1e9
        assert timeline["delivery"] == metrics.rounded((record["mono"] - start["mono"]) / 1e9)
        assert all(
            timeline[k] is None or 0 <= timeline[k] <= timeline["delivery"]
            for k in ("locate", "first_test", "first_red", "first_green")
        )
        assert timeline["receipt"] is None or timeline["receipt"] >= timeline["delivery"]
    telemetry = metrics.test_metrics(
        runs,
        record["production"] if record else None,
        history_names,
        handoff,
        extra,
        delivery=record,
    )
    if not start or not (actions or runs):
        telemetry.update(rework=None, rework_broad=None)
    labels = CAL[ident]["controls"].keys() - {"equivalent"}
    risk = metrics.absent_replay(
        labels, record, infrastructure=decision.get("fault") == "infrastructure"
    )
    empty = blank["candidate"]
    assertions = metrics.assertion_effect(
        record,
        runs,
        empty,
        empty,
        empty,
        dict.fromkeys(labels, empty),
        unavailable=risk["unavailable"],
    )
    edges = optional(base / "edges" / slot / "edges.json")
    if edges and (base / "extra" / slot / "extra.json").is_file():
        assert record and edges["submission"] == sha(folder / "delivery.json")
        assert edges["faults"].keys() == CAL[ident]["controls"].keys() - {"equivalent"}
        for label, result in {
            "reference": edges["reference"],
            "equivalent": edges["equivalent"],
            **edges["faults"],
        }.items():
            result["assertions"] = verify_replay(
                base / "edges" / slot,
                label,
                result,
                sha(folder / "delivery.json"),
                tests=record["tests"],
            )
            assert (result["exit"] is not None) == bool(record["tests"])
            key = "source_only" if label == "reference" else label
            assert (
                result["sources"]
                == read(base / "calibrated" / (ident + "-" + key + ".json"))["sources"]
            )
        assertions = metrics.assertion_effect(
            record,
            runs,
            extra["candidate"],
            edges["reference"],
            edges["equivalent"],
            edges["faults"],
        )
        risk = metrics.detection(
            record, runs, extra["candidate"], edges["reference"], edges["faults"]
        )
    plans = [read(p) for p in sorted((folder / "plans").glob("*.json"))]
    return dict(
        minimum=metrics.minimum_coverage(MINIMUM[ident], runs, record),
        entry=metrics.location(LOCATIONS[ident], loc, plans),
        boundaries=risk,
        assertions=assertions,
        guidance=metrics.lesson_use(plans, record, assertions),
        case=ident,
        arm=arm,
        qualified=good,
        disposition=decision,
        submitted=bool(record),
        elapsed_ns=record["mono"] - start["mono"] if record and start else None,
        delivery_sha256=sha(folder / "delivery.json") if record else None,
        missing=len(grade["missing"]) if grade and "missing" in grade else None,
        broken=len(grade["regressions"]) if grade and "regressions" in grade else None,
        production_files=len(record["production"]) if record else None,
        test_files=len(record["tests"]) if record else None,
        seconds=timeline,
        external_seconds=dict(
            handoff=metrics.rounded((h["mono_end"] - h["mono"]) / 1e9)
            if (h := optional(folder / "handoff.json"))
            else None,
            boundary_replay=metrics.rounded(
                optional(folder / "edges-time.json", {}).get("seconds")
            ),
            grading=metrics.rounded(optional(folder / "grade-time.json", {}).get("seconds")),
            added_replay=metrics.rounded(
                optional(folder / "added-time.json", {}).get("seconds")
            ),
        ),
        host_calls=dict(Counter(a["name"] for a in actions)),
        coordinator_calls=dict(Counter(a["name"] for a in coordinator)),
        report_accepted=bool(report),
        seal_seconds=metrics.rounded(sum(a["seconds"] for a in actions if a["name"] == "seal"))
        if record
        else None,
        tests=telemetry,
        verification=verification(folder, ident, arm, record, runs, start),
        usage=meta.get("usage"),
        tool_calls=meta.get("tools"),
        history_use=report.get("history_use"),
        retrieval=check_retrieval(folder, ident, arm),
        closure=closure(folder, ident, arm, record, runs),
    )


def slots(base):
    spec = read(base / "map.json")
    records = {k: v for k, v in spec.items() if not k.startswith("dry")}
    order = [(q, arm) for q, first in ORDER for arm in (first, "B" if first == "A" else "A")]
    assert [(v["case"], v["arm"]) for v in records.values()] == order
    assert len(records) == 24
    return records


def main():
    if not __debug__:
        raise SystemExit("Enable assertions")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    mapping = slots(a.base)
    decisions = read(a.base / "decisions.json")
    assert decisions.keys() == mapping.keys()
    trials = [trial(a.base, k, info, decisions[k]) for k, info in mapping.items()]
    result = dict(
        aggregate=metrics.paired(trials),
        measures={
            group: metrics.measures([r for r in trials if r["case"].startswith(group)])
            for group in ("H", "X")
        },
        overall=metrics.measures(trials),
        assertions=metrics.assertions_summary(trials),
        guidance=metrics.adoption(trials),
        sensitivity=metrics.sensitivity(trials, history.read("sample.json")["overlap"], ORDER),
        trials=trials,
    )
    with a.out.open("x") as f:
        json.dump(result, f, ensure_ascii=False, sort_keys=True, indent=2)
        f.write("\n")
    print(json.dumps(result["aggregate"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
