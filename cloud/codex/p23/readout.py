"""Describe scripted pairs using only the published, already closed observations."""

from cloud.codex.p21.core import exact, need

from . import plan


def compare(left, right):
    def passed(row):
        return row["decisions"][-1] == "reference"

    return dict(
        pairs=1,
        same_start=int(left["start"] == right["start"]),
        same_delivery=int(left["end"] == right["end"]),
        left_only=int(passed(left) and not passed(right)),
        right_only=int(not passed(left) and passed(right)),
        both=int(passed(left) and passed(right)),
        neither=int(not passed(left) and not passed(right)),
    )


def aggregate(items):
    need(len(items) > 0)
    return {k: sum(r[k] for r in items) for k in items[0]}


def observations(group):
    flags = ("shown", "detailed", "followed", "edited")
    return dict(
        slots=len(group),
        **{k: sum(r["use"][k] for r in group) for k in flags},
        passed=sum(r["decisions"][-1] == "reference" for r in group),
        missed_by_both=sum(
            bool(r["installed"])
            and r["installed"][-1]
            and r["regular"][-1]
            and r["decisions"][-1] != "reference"
            for r in group
        ),
    )


def summarize(batch, rows):
    blocks = {}
    memory_rows = []
    for cell, entry in zip(plan.schedule(batch), rows, strict=True):
        exact(entry["position"], cell["number"])
        key = cell["project"], cell["step"]
        arm = cell["arm"]
        block = blocks.setdefault(key, {})
        need(arm not in block)
        block[arm] = entry
        if arm in "GB":
            memory_rows.append(entry)
    exact(len(blocks), 2 if batch == "practice" else 16)
    for group in blocks.values():
        exact(sorted(group), sorted(plan.ARMS))
    pairs = {
        a + "_" + b: aggregate([compare(v[a], v[b]) for v in blocks.values()])
        for a, b in ("GN", "BV", "VN", "BG")
    }
    memory = {
        label: observations([r for r in memory_rows if r["prior"] == value])
        for label, value in (
            ("no_receipt", None),
            ("failed", "FAILED"),
            ("accepted", "ACCEPTED"),
        )
    }
    exact(sum(r["slots"] for r in memory.values()), len(rows) // 2)
    extra = {}
    if batch == "study":
        # Compare observed bytes, even for failures. A paired tie in the grade
        # does not imply that the two delivered trees are the same.
        main = aggregate(
            [compare(v["B"], v["V"]) for (_, step), v in blocks.items() if step > 1]
        )
        exact(main["pairs"], 12)
        changes = [v for (_, step), v in blocks.items() if step == 3]
        retained = {
            a: sum(v[a]["decisions"][-1] == "previous" for v in changes) for a in plan.ARMS
        }
        extra = dict(b_v_later=main, round_three_old_rule_outputs=retained)
    return dict(
        comparisons=pairs,
        memory_by_receipt=memory,
        failed_despite_both_public_checks=observations(rows)["missed_by_both"],
        **extra,
    )
