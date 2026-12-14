"""After-the-fact scoring, independent of data collection and solver inputs."""

import csv
import io
import json
import math
import random
import re
import statistics
from collections import Counter
from pathlib import Path

from cairn.atlas import ATLAS_COMMIT, PIPELINE
from cairn.code import source_digest
from cairn.git import check_oid, git
from cairn.safety import canonical, digest

from .collect import allowed
from .replay import solve
from .workload import BUDGET, BY_KEY, REPEATS, ROOT, SPANS, TASKS, check_sources

ORACLE = json.loads((ROOT / "oracle.json").read_text())
ARMS = "ABCD"


def verify_origins(upstream, trace=None):
    """Inspect actual solution commits *only* after prediction."""
    check_sources(upstream)
    revisions = (
        git(
            upstream,
            "rev-list",
            "--no-merges",
            "--reverse",
            TASKS[0]["before"] + ".." + ATLAS_COMMIT,
            "--",
            "src/atlasrag",
        )
        .decode()
        .splitlines()
    )
    assert revisions == [g["after"] for g in ORACLE]
    for task, key in zip(TASKS, ORACLE, strict=True):
        rev = check_oid(key["after"])
        assert task["task"] == key["task"]
        assert git(upstream, "rev-parse", rev + "^").decode().strip() == task["before"]
        paths = (
            git(upstream, "diff", "--name-only", task["before"], rev, "--", "src/atlasrag")
            .decode()
            .splitlines()
        )
        assert sorted(paths) == key["changed"]
    if trace:
        material = {span.key: span.extract(upstream)[:2] for span in SPANS}
        refs = {s.key: s.extract(upstream)[2] for s in SPANS}
        current = {}
        for row in trace["rows"]:
            pre = TASKS[row["task"] - 1]["before"]
            for arm, output in row["arms"].items():
                check = solve([(k, *material[k]) for k in output["seen"]])
                assert all(output[key] == value for key, value in check.items())
                if arm == "A":
                    docs = [
                        dict(title=material[k][0], body=material[k][1], sources=[refs[k]])
                        for k in output["seen"]
                    ]
                    assert len(canonical(docs)) == output["used"]
                equal = 0
                for key in output["seen"]:
                    src = refs[key]
                    locator = pre, src["path"]
                    if locator not in current:
                        current[locator] = source_digest(upstream, *locator)
                    equal += current[locator] == src["content_sha256"]
                assert equal == output["unchanged"]


def check_trace(trace):
    if not __debug__:
        raise RuntimeError("Python assertions required")
    assert trace["tasks_digest"] == digest(TASKS) and trace["pipeline"] == PIPELINE
    assert trace["budget"] == BUDGET and trace["repeats"] == REPEATS
    assert [(b["task"], b["documents"]) for b in trace["batches"]] == sorted(
        Counter(s.start for s in SPANS).items()
    )
    assert all(b["seconds"] > 0 for b in trace["batches"])
    archive = trace["archive"]
    assert archive["same_set"] is True and archive["receipts"] == len(SPANS)
    assert re.fullmatch("[a-f0-9]{64}", archive["rule_set_digest"])
    retired = {s.replaces for s in SPANS if s.replaces}
    assert archive["current_rules"] == sum(
        s.kind == "ENGINEERING_CONVENTION" and not s.pending and s.key not in retired
        for s in SPANS
    )
    assert archive["relations"] == sum(
        int(bool(s.relates)) + int(bool(s.replaces)) for s in SPANS if not s.pending
    )
    assert archive["review_operations"] == sum(
        s.kind != "IMPLEMENTATION_FACT" and not s.pending for s in SPANS
    )
    assert trace["archive"]["move_checks"] == {
        "18": ["src/atlasrag/server/service.py"],
        "19": ["src/atlasrag/server/cancellation.py"],
        "20": [],
    }
    rows = trace["rows"]
    assert [(r["task"], r["repeat"]) for r in rows] == [
        (t["task"], rep) for t in TASKS for rep in range(1, REPEATS + 1)
    ]
    for row in rows:
        n = row["task"]
        task = TASKS[n - 1]
        labels = set(ORACLE[n - 1]["rules"])
        assert labels <= set(allowed(task, True))
        assert set(row["arms"]) == set(ARMS)
        scopes = {tuple(allowed(task, flag)) for flag in (False, True)}
        assert len(row["searches"]) == len(scopes)
        ranks = {}
        for search in row["searches"]:
            keys = tuple(search["keys"])
            assert (
                keys in scopes and keys not in ranks and all(BY_KEY[k].start <= n for k in keys)
            )
            assert 1 <= len(search["labels"]) <= 5 and set(search["labels"]) <= set(keys)
            assert re.fullmatch("[a-f0-9]{64}", search["result_sha256"])
            assert (
                search["seconds"] > 0 and search["dense_hits"] > 0 and search["bm25_hits"] >= 0
            )
            ranks[keys] = search["labels"]
        for arm, out in row["arms"].items():
            scope = tuple(allowed(task, arm != "A"))
            assert 0 < out["used"] <= BUDGET and out["seconds"] >= 0
            assert out["error"] in (None, "MANDATORY_CONTEXT_OVERFLOW")
            assert out["files"] == sorted(set(out["files"]))
            seen = set(out["seen"])
            assert 0 <= out["unchanged"] <= len(seen)
            assert seen <= set(scope) and len(out["seen"]) == len(seen)
            if arm == "A":
                # The largest five full source spans in this fixture fit.
                assert out["complete"] and not out["error"]
                assert out["seen"] == list(dict.fromkeys(ranks[scope]))
            elif not out["error"]:
                assert {k for k in scope if BY_KEY[k].kind == "ENGINEERING_CONVENTION"} <= seen
                assert not out["complete"] or seen == set(scope)
            else:
                assert not out["complete"] and not seen
            assert (
                sorted(k for k in seen if BY_KEY[k].kind == "ENGINEERING_CONVENTION")
                == out["rules"]
            )
            assert not out["linked"] or arm == "C"
            assert not out["navigation"] or arm == "D"
            assert 0 <= out["linked"] <= min(8, len(seen)) and 0 <= out["navigation"] <= len(
                seen
            )
            if arm == "D":
                assert out["rules"] == row["arms"]["B"]["rules"]


def metrics(row, arm):
    oracle = ORACLE[row["task"] - 1]
    truth = set(oracle["rules"])
    out = row["arms"][arm]
    selected = set(out["rules"])
    changed = {Path(p).name for p in oracle["changed"]}
    guessed = set(out["files"])
    exact = truth == selected and not out["error"]
    superseded = {f.replaces for f in SPANS if f.start <= row["task"] and f.replaces}
    names = changed & guessed
    return dict(
        exact=int(exact),
        checklist=int(exact and (bool(names) or not truth)),
        true_rules=len(truth & selected),
        expected_rules=len(truth),
        predicted_rules=len(selected),
        missed_rules=len(truth - selected),
        extra_rules=len(selected - truth),
        stale_rules=len(superseded & selected),
        proposed_rules=sum(BY_KEY[k].pending for k in selected),
        checked_spans=len(out["seen"]),
        unchanged_sources=out["unchanged"],
        overflow=int(bool(out["error"])),
        names_hit=len(names),
        names_total=len(changed),
        names_guessed=len(guessed),
        affected_match=int(bool(names)),
        bytes_used=out["used"],
        references=out["linked"],
        navigation=out["navigation"],
        changed_source_alerts=out["stale_references"],
        empty_control_error=int(not truth and bool(selected)),
    )


def ratio(x, y):
    return round(x / y, 6) if y else None


def paired(per_task, first, second, *, lower_is_better=False):
    # Average repetitions first. The confidence interval is descriptive:
    # consecutive software changes are not independent draws.
    deltas = [b[second] - b[first] for b in per_task]
    rng = random.Random(20261214)
    resampled = sorted(
        sum(rng.choices(deltas, k=len(deltas))) / len(deltas) for _ in range(10000)
    )
    sign = -1 if lower_is_better else 1
    return dict(
        better="lower" if lower_is_better else "higher",
        wins=sum(x * sign > 0 for x in deltas),
        ties=deltas.count(0),
        losses=sum(x * sign < 0 for x in deltas),
        mean_delta=round(statistics.mean(deltas), 6),
        bootstrap_95=[round(resampled[i], 6) for i in (249, 9749)],
    )


def summarize(trace):
    check_trace(trace)
    rows = trace["rows"]
    arms = {}
    for arm in ARMS:
        totals = Counter()
        for row in rows:
            totals.update(metrics(row, arm))
        times = [row["arms"][arm]["seconds"] for row in rows]
        arms[arm] = dict(
            **totals,
            precision=ratio(totals["true_rules"], totals["predicted_rules"]),
            recall=ratio(totals["true_rules"], totals["expected_rules"]),
            matched_name_recall=ratio(totals["names_hit"], totals["names_total"]),
            mean_bytes=round(totals["bytes_used"] / len(rows), 2),
            local_seconds=sum(times),
            median_local_seconds=statistics.median(times),
        )
    searches = [r for row in rows for r in row["searches"]]
    seconds = sorted(r["seconds"] for r in searches)
    diffs = {}
    for field in ("exact", "checklist", "affected_match", "missed_rules", "extra_rules"):
        per_task = []
        for task in TASKS:
            cases = [row for row in rows if row["task"] == task["task"]]
            per_task.append(
                {arm: statistics.mean(metrics(r, arm)[field] for r in cases) for arm in ARMS}
            )
        diffs[field] = {
            b + "-" + a: paired(
                per_task, a, b, lower_is_better=field in {"missed_rules", "extra_rules"}
            )
            for a, b in ("AB", "BC", "BD")
        }
    return dict(
        tasks=len(TASKS),
        repeats=REPEATS,
        rows_per_arm=len(rows),
        budget=BUDGET,
        controls=sum(not g["rules"] for g in ORACLE),
        arms=arms,
        paired=diffs,
        physical_searches=len(seconds),
        dense_and_sparse=sum(s["bm25_hits"] > 0 for s in searches),
        median_search_seconds=statistics.median(seconds),
        p95_search_seconds=seconds[math.ceil(0.95 * len(seconds)) - 1],
        physical_search_seconds=sum(seconds),
        index_seconds=sum(b["seconds"] for b in trace["batches"]),
        archive=trace["archive"],
        trace_sha256=digest(trace),
        workload_sha256=digest([TASKS, ORACLE, json.loads((ROOT / "facts.json").read_text())]),
    )


def task_csv(trace):
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(
        ["task", "before", "category", "gold"]
        + [
            f"{arm}_{field}"
            for arm in ARMS
            for field in (
                "selected_rules",
                "rule_exact",
                "file_name_hits",
                "checklist",
                "blocked",
            )
        ]
    )
    for case, key in zip(TASKS, ORACLE, strict=True):
        row = [case["task"], case["before"][:12], case["category"], " ".join(key["rules"])]
        pairs = [r for r in trace["rows"] if r["task"] == case["task"]]
        for arm in ARMS:
            predictions = [" ".join(p["arms"][arm]["rules"]) for p in pairs]
            row.append(" / ".join(predictions))
            for field in ("exact", "names_hit", "checklist", "overflow"):
                row.append("/".join(str(metrics(p, arm)[field]) for p in pairs))
        writer.writerow(row)
    return output.getvalue()


def public_files(trace):
    summary = summarize(trace)
    return {
        "run.json": json.dumps(
            {k: v for k, v in trace.items() if k != "rows"}, indent=2, sort_keys=True
        )
        + "\n",
        "observations.jsonl": "".join(
            json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n" for r in trace["rows"]
        ),
        "summary.json": json.dumps(summary, sort_keys=True, indent=2) + "\n",
        "paired.csv": task_csv(trace),
    }


def recorded(directory):
    data = json.loads((directory / "run.json").read_text())
    data["rows"] = [
        json.loads(line) for line in (directory / "observations.jsonl").read_text().splitlines()
    ]
    for name, text in public_files(data).items():
        assert text == (directory / name).read_text(), name
    return data
