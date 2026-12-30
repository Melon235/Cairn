"""Paired end points for the public offline edit report. No task text or source paths."""

from collections import Counter

from cloud.codex.p20.p21 import costs
from cloud.codex.p21.core import HASH, exact, need
from cloud.codex.p23 import plan as limits

from . import plan, witness

METRICS = (
    "linked",
    "required",
    "shown",
    "opened",
    "relevant",
    "matched",
    "changed",
    "written",
    "accepted",
    "effect",
    "harm",
    "miss",
    "safe",
)
USAGE = (
    "messages",
    "input_bytes",
    "reply_bytes",
    "changes",
    "shadow_nusd",
    "actual_nusd",
    "provider_requests",
)
BASELINES = tuple(k for k in plan.ARMS if k != "candidate")


def indicators(*, linked, target, shown, opened, selected, baseline, accepted):
    """A compatible recommendation alone is not an intervention."""
    need(opened is None or opened == shown)
    changed = selected != baseline
    matched = bool(selected and selected == opened)
    return dict(
        linked=linked,
        required=bool(target),
        shown=bool(shown),
        opened=bool(opened),
        relevant=bool(opened and opened == target),
        matched=matched,
        changed=changed,
        written=bool(selected),
        accepted=accepted,
        effect=changed and matched and accepted,
        harm=bool(selected) and not accepted,
        miss=bool(target) and not selected,
        safe=not target and not selected and accepted,
    )


def check(row, expected):
    exact(
        sorted(row),
        sorted(
            (
                "project",
                "kind",
                "reader",
                "reason",
                "route",
                "context",
                "failures",
                "delivery",
                "judgment",
                *METRICS,
                *USAGE,
            )
        ),
    )
    p, k, arm = expected
    exact([row["project"], row["kind"], row["reader"]], [p, k, arm])
    need(all(type(row[m]) is bool for m in METRICS))
    need(all(type(row[m]) is int and row[m] >= 0 for m in (*USAGE, "context", "failures")))
    need(all(HASH.fullmatch(row[m]) for m in ("delivery", "judgment")))
    exact(row["required"], k not in ("withdrawal", "ambiguous"))
    exact(row["linked"], arm in ("candidate", "previous") and k != "first")
    need(
        row["route"]
        in (
            "OFF",
            "DIRECT",
            "SYMBOL",
            "AMBIGUOUS",
            "ABSENT",
            "MATCH",
            "PREVIOUS",
            "ENTRY",
            "CONTINUATION",
            "REPORT",
        )
    )
    need(
        row["reason"]
        in (
            "withdrawn",
            "uncertain",
            "path",
            "symbol",
            "missing",
            "public",
            "conflict",
            "public_words",
            "resume",
            "report",
            "unresolved",
        )
    )
    exact(row["reason"] == "withdrawn", k == "withdrawal")
    exact(
        row["written"],
        row["reason"] in ("path", "symbol", "public", "public_words", "resume", "report"),
    )
    exact(row["route"] == "OFF", arm == "current")
    need(row["context"] <= plan.CONTEXT)
    need(not row["shown"] or (arm != "current" and row["context"] > 0))
    if arm == "current":
        exact([row["context"], row["changed"]], [0, False])
    exact(row["opened"], row["shown"] and k != "withdrawal")
    need(not row["matched"] or (row["opened"] and row["written"]))
    need(not row["relevant"] or (row["opened"] and row["required"]))
    exact(row["effect"], row["changed"] and row["matched"] and row["accepted"])
    exact(row["changed"], row["reason"] in ("report", "resume"))
    need(not row["changed"] or row["matched"])
    exact(row["harm"], row["written"] and not row["accepted"])
    exact(row["miss"], row["required"] and not row["written"])
    exact(row["safe"], not row["required"] and not row["written"] and row["accepted"])
    exact(row["accepted"], row["failures"] == 0)
    if row["matched"]:
        exact(row["accepted"], row["relevant"])
    if not row["written"]:
        exact(row["accepted"], not row["required"])
    if not row["required"]:
        exact(row["accepted"], not row["written"])
    exact(row["failures"], int(row["miss"]) + (1 + int(row["required"])) * int(row["harm"]))
    exact(row["changes"], 2 * int(row["written"]))
    exact(
        row["messages"],
        1 if k == "withdrawal" else 3 + 2 * int(row["opened"]) + 5 * int(row["written"]),
    )
    need(0 < row["input_bytes"] <= row["messages"] * limits.LIMITS["request_bytes"])
    need(
        0
        < row["reply_bytes"]
        <= min(limits.LIMITS["output"], row["messages"] * limits.LIMITS["reply"])
    )
    exact(row["shadow_nusd"], costs.total((row["input_bytes"], 0, row["reply_bytes"])))
    need(row["shadow_nusd"] <= plan.RESERVE)
    exact([row["provider_requests"], row["actual_nusd"]], [0, 0])


def validate(rows):
    spent = 0
    groups = {}
    exact(len(rows), len(plan.edits()))
    for expected, row in zip(plan.edits(), rows, strict=True):
        check(row, expected)
        witness.guard(spent)
        spent += row["shadow_nusd"]
        groups.setdefault(expected[:2], {})[expected[2]] = row
    # Every task gets the same current-only decision when the opened lead is hidden.
    for arms in groups.values():
        base = arms["current"]
        need(len(arms) == 4)
        for item in arms.values():
            exact(item["changed"], item["delivery"] != base["delivery"])
            if not item["changed"]:
                for metric in ("judgment", "written", "accepted", "failures"):
                    exact(item[metric], base[metric])
            else:
                need(not base["written"] and item["written"])
        if base["kind"] == "first":
            for metric in ("shown", "opened", "matched", "delivery", "judgment", "route"):
                exact(arms["unlinked"][metric], arms["candidate"][metric])
    return spent


def compare(rows):
    totals = {}
    indexed = {}
    for arm in plan.ARMS:
        data = [r for r in rows if r["reader"] == arm]
        need(data)
        totals[arm] = dict(n=len(data), **{k: sum(r[k] for r in data) for k in METRICS})
        indexed[arm] = {(r["project"], r["kind"]): r for r in data}
        exact(len(data), len(indexed[arm]))
    contrasts = {}
    candidate = indexed["candidate"]
    for name in BASELINES:
        base = indexed[name]
        exact(sorted(base), sorted(candidate))
        pairs = Counter((base[i]["accepted"], v["accepted"]) for i, v in candidate.items())
        contrasts[name] = dict(
            gains=pairs[False, True],
            losses=pairs[True, False],
            both=pairs[True, True],
            neither=pairs[False, False],
            different=sum(base[i]["delivery"] != v["delivery"] for i, v in candidate.items()),
        )
    return dict(arms=totals, vs=contrasts)


def summarize(rows):
    spent = validate(rows)
    total = compare(rows)
    by_kind = {k: compare([r for r in rows if r["kind"] == k]) for k in plan.QUERIES}
    projects = {str(p): compare([r for r in rows if r["project"] == p]) for p in range(1, 5)}
    without = {str(p): compare([r for r in rows if r["project"] != p]) for p in range(1, 5)}
    candidate = total["arms"]["candidate"]
    totals = {k: sum(r[k] for r in rows) for k in USAGE}
    exact(totals["shadow_nusd"], spent)
    vs = total["vs"]
    # This screen is evidence of an offline effect only. It does not select a default.
    screen = (
        vs["current"]["gains"] > 0
        and vs["unlinked"]["gains"] > 0
        and all(v["losses"] == 0 for v in vs.values())
        and candidate["effect"] > 0
        and not any(r["harm"] for r in rows)
    )
    return dict(
        total=total,
        by_kind=by_kind,
        projects=projects,
        without=without,
        usage=totals,
        screen=screen,
        dsh_sessions=len(rows) + totals["changes"] // 2,
        context_max=max(r["context"] for r in rows),
        installed_per_round=len(rows),
        checks_per_round=18 * len(rows),
    )
