"""Offline process checks. No estimate of model performance or live authorization."""

import re
from collections import Counter

from cairn_continuity.use import Grade, Trace, assess
from cloud.codex.p20.p21 import costs
from cloud.codex.p21.core import HASH, digest, exact, need

from . import counter, orders, plan, series

OFFLINE = "SCRIPTED_REHEARSAL_ONLY"


def observation(item, grades):
    row = item["row"]
    final = row["result"]
    trace = Trace.model_validate(final["trace"])
    delivered = digest(row["drafts"][-1]["delta"])
    resolved = assess(
        trace,
        trace.seal(),
        delivered,
        grade=Grade(trace=trace.seal(), artifact=delivered, passed=grades[-1]["passed"]),
    )
    observed = resolved.model_dump(mode="json")
    exact(observed.pop("accepted"), grades[-1]["passed"])
    exact(observed, {k: v for k, v in final["observed"].items() if k != "accepted"})
    lead = final["selection"]
    ack = row["prior"]
    tests = [q["passed"] for q in item["local"]["tests"]]
    return dict(
        position=item["job"]["cell"]["number"],
        closure=digest([item["stamp"], item["ordinary"], digest(grades)]),
        route=lead["route"],
        context=lead["context"],
        prior=ack["payload"]["value"]["result"] if ack else None,
        use=observed,
        start=row["claim"]["run"]["snapshot"],
        end=row["result"]["end"],
        regular=tests,
        installed=[d["check"]["example"] for d in row["drafts"] if d["check"] is not None],
        decisions=[d["result"] for d in grades],
        grouped=sum(d["count"] for d in grades),
        counter=row["closed"]["usage"],
    )


def inspect(rows, batch, earlier):
    cells = plan.schedule(batch)
    exact(len(rows), plan.BATCHES[batch], "INCOMPLETE")
    exact(len({r["closure"] for r in rows}), len(cells))
    history = {}
    spent = 0
    for cell, entry in zip(cells, rows, strict=True):
        n, p, i, arm = [cell[k] for k in ("number", "project", "step", "arm")]
        exact(entry["position"], n)
        grants = plan.policy(cell)
        for name in ("closure", "start", "end"):
            need(HASH.fullmatch(entry[name]))
        need(entry["start"] != entry["end"])
        if i == 1:
            exact(entry["start"], rows[(n - 1) // 4 * 4]["start"])
        use = entry["use"]
        exact(
            sorted(use),
            sorted(
                "shown detailed followed edited revised checks corrected stale verified".split()
            ),
        )
        for k, v in use.items():
            need(type(v) is (int if k == "checks" else bool))
        need(type(entry["context"]) is int and 0 <= entry["context"] <= grants["context"])
        need(re.fullmatch("[A-Z_]{1,35}", entry["route"]))
        exact(entry["route"] == "OFF", not grants["memory"])
        need(not use["shown"] or entry["context"] > 0)
        exact(use["shown"], use["detailed"])
        exact(use["shown"], use["followed"])
        need(not use["edited"] or use["followed"])
        if not grants["memory"]:
            need(not use["shown"])
        before = history.get(series.line(cell), "ACCEPTED" if series.prelude(cell) else None)
        exact(entry["prior"], before if grants["memory"] else None, "PRIOR")
        # Only after the grader has committed: compare observed exercise modes
        # against the mechanism controls, never use them to produce a verdict.
        first = dict(O="previous", H="fault", C="reference")[orders.DRAFTS[p - 1][i - 1]]
        changed = first == "previous" and grants["verification"]
        decisions = entry["decisions"]
        exact(decisions, [first] + (["reference"] if changed else []), "CONTROLS")
        local = [v != "previous" for v in decisions]
        exact(entry["regular"], local, "LOCAL")
        exact(entry["installed"], local if grants["verification"] else [], "FEEDBACK")
        exact(use["checks"], len(entry["installed"]))
        exact(use["verified"], grants["verification"])
        exact([use["revised"], use["corrected"], use["stale"]], [changed, changed, False])
        need(type(entry["grouped"]) is int and entry["grouped"] >= 14 * len(decisions))
        history[series.line(cell)] = "ACCEPTED" if decisions[-1] == "reference" else "FAILED"
        m = entry["counter"]
        exact(
            sorted(m),
            sorted(
                "messages input_bytes reply_bytes shadow_nusd changes actual_nusd provider_requests".split()
            ),
        )
        need(all(type(v) is int and v >= 0 for v in m.values()))
        exact([m["provider_requests"], m["actual_nusd"]], [0, 0])
        exact(m["changes"], 2 * len(decisions))
        exact(m["messages"], 3 + 2 * int(use["shown"]) + 5 * len(decisions))
        need(0 < m["messages"] <= plan.LIMITS["requests"])
        need(0 < m["input_bytes"] <= plan.LIMITS["request_bytes"] * m["messages"])
        need(
            0
            < m["reply_bytes"]
            <= min(plan.LIMITS["reply"] * m["messages"], plan.LIMITS["output"])
        )
        amount = costs.total((m["input_bytes"], 0, m["reply_bytes"]))
        exact(amount, m["shadow_nusd"])
        need(amount <= counter.guard(batch, spent, earlier))
        spent += amount
    return spent


def rates(entries):
    use = Counter()
    latest = Counter()
    for row in entries:
        labels = row["decisions"]
        first, last = labels[0] == "reference", labels[-1] == "reference"
        latest.update([labels[-1]])
        use.update(row["use"])
        extra = row["installed"]
        use.update(
            dict(
                delivered=1,
                prior=int(row["prior"] is not None),
                failed_prior=int(row["prior"] == "FAILED"),
                first=int(first),
                final=int(last),
                recovered=int(not first and last),
                lost=int(first and not last),
                source_checks=len(labels),
                source_passed=sum(row["regular"]),
                source_missed=int(row["regular"][-1] and not last),
                false_accept=int(bool(extra) and extra[-1] and not last),
                public_failed=extra.count(False),
                drafts=len(labels),
                grouped=row["grouped"],
                single_cases=5 * len(labels),
                local_messages=row["counter"]["messages"],
            )
        )
    return dict(**use, final_labels=dict(latest))


def subset(blocks):
    need(blocks)
    counts = {k: sum(row[k] for row in blocks) for k in plan.ARMS}
    n, g, v, b = [counts[k] for k in plan.ARMS]
    return dict(
        blocks=len(blocks),
        passes=counts,
        g_n=g - n,
        b_v=b - v,
        v_n=v - n,
        b_g=b - g,
        memory_numerator=(g - n) + (b - v),
        verification_numerator=(v - n) + (b - g),
        mean_denominator=2 * len(blocks),
        interaction=b - g - v + n,
    )


def contrast(blocks):
    exact(len(blocks), 16)
    eligible = [r for r in blocks if r["step"] >= 2]
    exact(len(eligible), 12)
    deltas = [row["B"] - row["V"] for row in eligible]
    net = sum(deltas)
    projects = [
        sum(row["B"] - row["V"] for row in eligible if row["project"] == i) for i in range(1, 5)
    ]
    return dict(
        kind=OFFLINE,
        b_only=deltas.count(1),
        v_only=deltas.count(-1),
        ties=deltas.count(0),
        net=net,
        denominator=12,
        projects=projects,
        omit_one=[net - k for k in projects],
        omit_denominator=9,
        all=subset(blocks),
        by_project=[subset([r for r in blocks if r["project"] == j]) for j in range(1, 5)],
        by_round=[subset([r for r in blocks if r["step"] == j]) for j in range(1, 5)],
        by_scope={v: subset([r for r in blocks if r["scope"] == v]) for v in ("D", "M")},
    )


def summarize(rows, batch, earlier):
    pressure_cost = inspect(rows, batch, earlier)
    table = list(zip(plan.schedule(batch), rows, strict=True))
    summary = dict(
        kind=OFFLINE,
        spend_nusd=0,
        provider_requests=0,
        retries=0,
        prior_shadow_nusd=earlier,
        shadow_nusd=pressure_cost,
        totals=rates(rows),
        arms={a: rates([r for c, r in table if c["arm"] == a]) for a in plan.ARMS},
        histories=dict(Counter(r["route"] for r in rows)),
        max_context=max(row["context"] for row in rows),
    )
    if batch == "study":
        blocks = []
        for i in range(0, len(table), 4):
            cells = table[i : i + 4]
            item = {k: cells[0][0][k] for k in ("project", "step", "scope")}
            blocks.append(
                dict(
                    **item,
                    **{c["arm"]: int(r["decisions"][-1] == "reference") for c, r in cells},
                )
            )
        summary["control_arithmetic"] = contrast(blocks)
        summary["starting_trees"] = [
            len({r["start"] for c, r in table[j : j + 4]}) for j in range(0, len(table), 4)
        ]
    return summary
