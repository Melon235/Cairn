"""Separate retrieval coverage, first-file choice and observed use. Public rows only."""

from cloud.codex.p21.core import exact, need

from . import field, sample, verdict


def steps(rows):
    """Disjoint failure categories. An out-of-scope target cannot be scored as retrieval failure."""
    counts = dict(technical=0, outside=0, empty=0, wrong_only=0, lower_rank=0, opened_target=0)
    for r in rows:
        if r["status"] != "OK":
            group = "technical"
        elif not r["within"]:
            group = "outside"
        else:
            hit = r["candidate"]
            if not hit["count"]:
                group = "empty"
            elif not hit["rank"]:
                group = "wrong_only"
            elif hit["rank"] > 1:
                group = "lower_rank"
            else:
                exact([r["detail"], r["opened"]], [1, 1])
                group = "opened_target"
        counts[group] += 1
    exact(sum(counts.values()), len(rows))
    return counts


def interference(pairs, method):
    """Compare presence and rank, not the full text of baseline views."""

    def at(arm, n):
        return 0 < arm[method]["rank"] <= n

    complete = [(a, b) for a, b in pairs if a["status"] == b["status"] == "OK"]
    delta = {}
    for depth in (1, 5):
        delta[str(depth)] = dict(
            lost=sum(at(a, depth) and not at(b, depth) for a, b in complete),
            gained=sum(at(b, depth) and not at(a, depth) for a, b in complete),
        )
    return dict(complete=len(complete), unknown=len(pairs) - len(complete), ranks=delta)


def uncertainty(ranges):
    """Extrema for missing observations only. No imputation or sampling claim."""
    bounds = {}
    for key, group in ranges.items():
        counts = group["counts"]
        a, b = counts["candidate"], counts["guided"]
        n = a["n"]
        observed = a["complete"]
        m = a["technical"]
        exact(n, observed + m)
        exact([b["n"], b["complete"], b["technical"]], [n, observed, m])
        need(0 <= observed <= n)
        totals = dict(assigned=n, measured=observed, unknown=m)
        for label in ("first", "top5"):
            need(all(0 <= v[label] <= observed for v in (a, b)))
            hits = a[label]
            contrast = hits - b[label]
            totals[label] = dict(
                possible_hits=[hits, hits + m],
                possible_net_over_guided=[contrast - m, contrast + m],
            )
        bounds[key] = totals
    return bounds


def explain(rows, cohort=sample):
    # Secondary summaries cannot rescue a failed primary threshold.
    result = verdict.summarize(rows, cohort)
    records = rows["original"]
    pairs = list(zip(records, rows["example"], strict=True))
    projects = sorted({v["project"] for v in records})
    groups = {name: steps([v for v in records if v["project"] == name]) for name in projects}
    effect = {method: interference(pairs, method) for method in field.METHODS}
    latest = effect["candidate"]
    probes = result["probes"]
    exact(latest["complete"], probes["paired"])
    exact(latest["ranks"]["1"], dict(lost=probes["first_lost"], gained=probes["first_gained"]))
    exact(latest["ranks"]["5"]["lost"], probes["top5_lost"])
    counts = steps(records)
    exact(
        counts["opened_target"],
        sum(group["opened_target"] for group in result["ranges"].values()),
    )
    all_opened = sum(v["opened"] or 0 for v in records)
    need(all_opened >= sum(counts[k] for k in ("wrong_only", "lower_rank", "opened_target")))
    return dict(
        confirmed_first_reads=all_opened,
        states=counts,
        projects=groups,
        example_changes=effect,
        incomplete_bounds=uncertainty(result["ranges"]),
    )


def compare(rows, updated):
    """Same inputs, two isolated observers. Keep each paired denominator and both losses."""
    reference = verdict.summarize(rows)
    current = verdict.summarize(updated)
    for t in rows:
        for a, b in zip(rows[t], updated[t], strict=True):
            for key in ("n", "project", "files", "within", "trial"):
                exact(a[key], b[key])
            if a["status"] == b["status"] == "OK":
                for method in ("report", "guided", "strict"):
                    exact(a[method], b[method], "INCONSISTENT_CONTROL")
    results = {}
    start = 0
    for name, scope in reference["ranges"].items():
        k = scope["counts"]["candidate"]["n"]
        end = start + k
        before = rows["original"][start:end]
        after = updated["original"][start:end]
        pairs = list(zip(before, after, strict=True))
        answer = interference(pairs, "candidate")
        first = answer["ranks"]["1"]
        fifth = answer["ranks"]["5"]
        earlier = scope["counts"]["candidate"]
        latest = current["ranges"][name]["counts"]["candidate"]
        passed = (
            not answer["unknown"]
            and first["gained"] >= first["lost"]
            and fifth["gained"] >= fifth["lost"]
            and latest["wrong_only"] <= earlier["wrong_only"]
        )
        if not answer["unknown"]:
            for label, delta in (("first", first), ("top5", fifth)):
                exact(latest[label] - earlier[label], delta["gained"] - delta["lost"])
        results[name] = dict(
            **answer,
            eligible=passed,
            wrong_only_change=latest["wrong_only"] - earlier["wrong_only"],
        )
        start = end
    exact(start, len(rows["original"]))
    return dict(
        groups=results,
        eligible=current["eligible"] and all(v["eligible"] for v in results.values()),
    )


def history_gate(observation):
    row = observation["groups"]["receipt"]
    return (
        row["read"] == 8
        and row["abstained"] == 4
        and not row["misled"]
        and not row["missed"]
        and observation["receipt_routes"] == 5
        and not observation["inappropriate"]
        and not observation["missed_route"]
    )
