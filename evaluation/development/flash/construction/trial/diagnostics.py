"""Secondary diagnostics on reconciled Yard observations. No inference or reruns."""

from collections import Counter
from statistics import median


def evidence(raw, edits):
    """Match a successful tool result to a later *answered* main request, once.

    An earlier read of the same path, an unconsumed tool result or a changed
    display with the same id is insufficient. This measures visible text, never
    a model's reason for an edit.
    """
    events = raw["events"]
    answered = {e["n"] for e in events if e["type"] == "settled"}
    names = Counter()
    seen = {}
    paths = set()
    written = set()
    reads = set()
    pre_edit = set()
    delivered = Counter()
    for event in events:
        kind = event["type"]
        if kind == "result" and event["ok"]:
            tool, p = event["name"], event["path"]
            if tool in ("write", "edit"):
                written.add(p)
            names[tool] += 1
            seen[event["id"], event["digest"], event["bytes"]] = event
        if kind != "request" or event["n"] not in answered:
            continue
        if event["n"] == 1:
            paths.update(event.get("visible", ()))
        for item in event["delivered"]:
            result = seen.pop((item["id"], item["digest"], item["bytes"]), None)
            if not result:
                continue
            tool, p = result["name"], result["path"]
            delivered[tool] += 1
            if p and tool == "read" and result["full"]:
                reads.add(p)
                if p not in written:
                    pre_edit.add(p)

    changed = {p for p in edits if p.startswith("app/service/") and p.endswith(".py")}
    return dict(
        visible_paths=len(paths),
        edited_paths=len(changed),
        visible_edits=len(changed & paths),
        complete_reads=len(reads),
        read_edits=len(changed & reads),
        read_before_edit=len(changed & pre_edit),
        visible_read_before_edit=len(changed & paths & pre_edit),
        results=dict(names),
        delivered=dict(delivered),
    )


def observations(rows, group):
    """Use the final attempt for behavior, and all attempts for operating costs."""
    final = [r for r in rows if not r["bill"]["lost"]]
    details = [evidence(r["raw"], r["grade"]["edits"]) for r in final]
    stats = Counter()
    exposed = Counter()
    returned = Counter()
    delivered = Counter()
    times = []
    for item in details:
        returned.update(item.pop("results"))
        delivered.update(item.pop("delivered"))
        stats.update(item)
        exposed.update(k for k, v in item.items() if v)
    for row in final:
        raw = row["raw"]
        settled = [e for e in raw["events"] if e["type"] == "settled"]
        times.append(raw["elapsed_ms"] - sum(e["elapsed"] for e in settled))
    indices = [r["raw"]["index"] for r in final if r["raw"]["index"]]
    return dict(
        path_positions=dict(stats),
        positions_with=dict(exposed),
        successful_results=dict(returned),
        delivered_results=dict(delivered),
        indexed_files=[min(f), max(f)] if (f := [i["files"] for i in indices]) else None,
        recall_items=sum(r["raw"]["exposure"].get("items", 0) for r in final),
        degraded=sum(bool(r["raw"]["exposure"].get("degraded")) for r in final),
        partial=sum(bool(r["raw"]["exposure"].get("partial")) for r in final),
        cited=sum(r["raw"]["exposure"].get("cited", 0) for r in final),
        verdicts=dict(
            Counter(v for r in final for v in r["raw"]["exposure"].get("verdicts", []))
        ),
        quota=sum(
            any(e["type"] == "halt" and e["reason"] == "quota" for e in r["raw"]["events"])
            for r in final
        ),
        median_ms=median(r["elapsed_ms"] for r in group),
        median_host_excluding_answered_wait_ms=median(times),
        first_attempt_releases=sum(
            r["stage"] == 4 and not r["retried"] and all(r["gates"].values()) for r in group
        ),
        product_only=sum(
            all(r["gates"][g] for g in ("built", "public", "hidden", "regression"))
            and not all(r["gates"].values())
            for r in group
        ),
        only_failed_gate=dict(
            Counter(
                missing[0]
                for r in group
                if len(missing := [key for key, ok in r["gates"].items() if not ok]) == 1
            )
        ),
    )


def relative_per_release(treatment, control, measure):
    """All work, including failed lines. A missing denominator has no finite ratio."""
    if not treatment["released"] or not control["released"] or not control[measure]:
        return None
    return (treatment[measure] * control["released"]) / (
        control[measure] * treatment["released"]
    )


def contrasts(arms):
    output = {}
    for key in ("B-N", "B-G", "G-N"):
        left, right = (arms[arm] for arm in key.split("-"))
        low, high = left["first_line_bounds"]
        a, b = right["first_line_bounds"]
        output[key] = dict(
            first_line_net_bounds=[low - b, high - a],
            product_net=left["product_passed"] - right["product_passed"],
            per_release_ratio={
                k: relative_per_release(left, right, k)
                for k in (
                    "total_ms",
                    "without_import_ms",
                    "cold_ms",
                    "amortized4_ms",
                    "amortized24_ms",
                    "total_nusd",
                    "known_peak_nusd",
                    "estimate_nusd",
                )
            },
        )
    return output
