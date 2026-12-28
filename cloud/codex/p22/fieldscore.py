"""Publish only redacted measurements. Do not remove out-of-scope or failed observations."""

from collections import Counter

from cloud.codex.p20.blind import results
from cloud.codex.p21.core import exact, need, sha

from . import field, selection


def row(n, case, tree, item):
    field.validate(item, case["text"], tree)
    status = item["status"]
    data = dict(status=status, **item.get("row", {}))
    target = sha(case["target"].encode())
    return dict(
        n=n,
        project=case["project"],
        files=len(tree),
        within=int(case["target"] in tree),
        status=status,
        route=data.get("route"),
        requests=data.get("messages"),
        shown=data.get("shown"),
        detail=data.get("detail"),
        **{k: results.rank(data, target, k) for k in field.METHODS},
    )


def validate(rows):
    exact([r["n"] for r in rows], field.CASES)
    expected = [selection.DJ] * 12 + [
        k for k, v in selection.QUOTAS.items() if k in field.confirm.ROOTS for _ in range(v)
    ]
    exact([r["project"] for r in rows], expected)
    for r in rows:
        exact(
            sorted(r),
            sorted(
                [
                    *field.METHODS,
                    "n",
                    "project",
                    "files",
                    "within",
                    "status",
                    "route",
                    "requests",
                    "shown",
                    "detail",
                ]
            ),
        )
        need(r["status"] in field.STATES and type(r["files"]) is int and 0 < r["files"] <= 4096)
        need(type(r["within"]) is int and r["within"] in (0, 1))
        for m in field.METHODS:
            info = r[m]
            if r["status"] != "OK":
                exact(info, dict(rank=0, bytes="", count="", other=""))
                continue
            exact(sorted(info), ["bytes", "count", "other", "rank"])
            need(all(type(v) is int for v in info.values()))
            need(0 <= info["rank"] <= info["count"] <= min(8, r["files"]))
            need(0 <= info["other"] < info["bytes"] <= 3672)
            need((info["other"] > 0) == (info["count"] > int(bool(info["rank"]))))
            if not r["within"]:
                exact(info["rank"], 0)
        if r["status"] == "OK":
            detail = int(bool(r["candidate"]["count"]))
            exact([r["requests"], r["detail"]], [1 + detail, detail])
            need(type(r["shown"]) is int and detail <= r["shown"] <= 1)
            need(r["route"] in field.ROUTES)
        else:
            exact([r[k] for k in ("requests", "shown", "detail", "route")], [None] * 4)
    exact(sum(r["files"] for r in rows), 3912)


def tally(data, method):
    ok = [r[method] for r in data if r["status"] == "OK"]
    return dict(
        n=len(data),
        complete=len(ok),
        technical=len(data) - len(ok),
        first=sum(i["rank"] == 1 for i in ok),
        top5=sum(0 < i["rank"] <= 5 for i in ok),
        any=sum(i["rank"] > 0 for i in ok),
        first_wrong=sum(bool(i["count"]) and i["rank"] != 1 for i in ok),
        wrong_only=sum(bool(i["count"]) and i["rank"] == 0 for i in ok),
        empty=sum(i["count"] == 0 for i in ok),
        other_bytes=sum(i["other"] for i in ok),
        total_bytes=sum(i["bytes"] for i in ok),
    )


def pairs(data, baseline, depth):
    eligible = [r for r in data if r["status"] == "OK"]

    def hits(method):
        return {r["n"] for r in eligible if 0 < r[method]["rank"] <= depth}

    study = hits("candidate")
    control = hits(baseline)
    return dict(
        candidate_only=len(study - control),
        baseline_only=len(control - study),
        both=len(control & study),
        neither=len(eligible) - len(control | study),
        technical=len(data) - len(eligible),
    )


def group(rows):
    counts = {m: tally(rows, m) for m in field.METHODS}
    reader = counts["candidate"]
    status = not reader["technical"] and all(
        reader["first"] >= counts[other]["first"]
        and reader["top5"] >= counts[other]["top5"]
        and reader["wrong_only"] <= counts[other]["wrong_only"]
        for other in ("guided", "report")
    )
    return dict(
        out_of_scope=sum(1 - r["within"] for r in rows),
        counts=counts,
        pairs={
            m: {str(depth): pairs(rows, m, depth) for depth in (1, 5)}
            for m in field.METHODS
            if m != "candidate"
        },
        eligible=status,
    )


def summarize(rows):
    validate(rows)
    ranges = dict(django=group(rows[:12]), packages=group(rows[12:]))
    breakdown = {
        p: {m: tally([r for r in rows if r["project"] == p], m) for m in field.METHODS}
        for p in dict.fromkeys(r["project"] for r in rows)
    }
    return dict(
        ranges=ranges,
        projects=breakdown,
        status=dict(Counter(r["status"] for r in rows)),
        decisions=dict(Counter(r["route"] for r in rows if r["route"])),
        confirmed_requests=sum(r["requests"] or 0 for r in rows),
        confirmed_details=sum(r["detail"] or 0 for r in rows),
        replacement_retest=all(group["eligible"] for group in ranges.values()),
    )
