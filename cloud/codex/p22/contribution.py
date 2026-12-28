"""Join observed transitions to paired installed outcomes, without statistical inference."""

from cloud.codex.p21.core import exact, need

from . import design


def joined(actions, releases):
    """Count changes relative to the arm with the other switch held fixed."""
    design.verify_order([(r["block"], r["arm"]) for r in actions])
    rows = {}
    for event, end in zip(actions, releases, strict=True):
        for key in ("block", "arm", "material"):
            exact(event[key], end[key])
        n, a = event["block"], event["arm"]
        exact(event["material"], design.material(n))
        exact(event["local_after"], end["local"])
        for key in (
            "shown",
            "detailed",
            "followed",
            "edited",
            "target",
            "corrected",
            "verified",
        ):
            need(type(event[key]) is int and event[key] in (0, 1))
        need(event["edited"] <= event["followed"] <= event["detailed"] <= event["shown"])
        if a in ("N", "V"):
            exact(event["shown"], 0)
        if a in ("N", "G"):
            exact([event["corrected"], event["verified"]], [0, 0])
        rows[n, a] = dict(event, accepted=end["accepted"])

    def count(group):
        return dict(
            n=len(group),
            target=sum(v["target"] for v in group),
            accepted=sum(v["accepted"] for v in group),
        )

    acted = [r for r in rows.values() if r["edited"]]
    changed = [
        r
        for r in acted
        if r["target"] != rows[r["block"], {"G": "N", "B": "V"}[r["arm"]]]["target"]
    ]
    corrected = [r for r in rows.values() if r["corrected"]]
    return dict(
        edited_after_open=count(acted),
        changed_target_with_other_switch_fixed=count(changed),
        corrected_after_failed_check=count(corrected),
        verified=count([r for r in rows.values() if r["verified"]]),
    )


def sensitivity(stats):
    """Drop each whole block once. The range is not a confidence interval."""
    need(stats["complete"])
    blocks = stats["paired"]
    exact(len(blocks), len(design.BLOCKS))
    result = {}
    for label, multiplier in (("memory_sum", 2), ("verification_sum", 2), ("interaction", 1)):
        values = [r[label] for r in blocks]
        total = sum(values)
        exact(
            stats["effects"][label], dict(numerator=total, denominator=len(values) * multiplier)
        )
        result[label] = dict(
            positive=sum(v > 0 for v in values),
            negative=sum(v < 0 for v in values),
            unchanged=values.count(0),
            low=total - max(values),
            high=total - min(values),
            denominator=(len(values) - 1) * multiplier,
        )
    return result


def layers(actions, deliveries, controls):
    """Describe the observed disagreement. Never selectively disable a real check."""
    from . import acceptance

    joined(actions, deliveries)
    exact(sorted(controls), sorted(acceptance.CONTROLS))
    for item in [*deliveries, *controls.values()]:
        need(
            all(
                type(item[k]) is int and item[k] in (0, 1)
                for k in ("local", "behavior", "examples", "accepted")
            )
        )
        for key, n in item["failed"].items():
            need(
                key in acceptance.COUNTS and type(n) is int and 0 < n <= acceptance.COUNTS[key]
            )
        exact(item["behavior"], int(not item["failed"]))
        exact(item["accepted"], int(all(item[k] for k in ("local", "examples", "behavior"))))
    result = {}
    for a in design.ARMS:
        rows = [
            (act, artifact)
            for act, artifact in zip(actions, deliveries, strict=True)
            if act["arm"] == a
        ]
        need(len(rows) == len(design.BLOCKS))
        misleading = [act for act, d in rows if d["local"] and not d["accepted"]]
        result[a] = dict(
            n=len(rows),
            local=sum(d["local"] for _, d in rows),
            local_not_accepted=len(misleading),
            wrong_module_among_them=sum(1 - act["target"] for act in misleading),
            verified_not_accepted=sum(
                int(act["verified"] and not d["accepted"]) for act, d in rows
            ),
            discriminatory_example=sum(d["examples"] for _, d in rows),
            accepted=sum(d["accepted"] for _, d in rows),
        )
    missed = {}
    for name in acceptance.FAULTS:
        record = controls[name]
        exact(record["accepted"], 0)
        if record["local"] and record["examples"]:
            need(bool(record["failed"]))
            missed[name] = set(record["failed"])
    return dict(
        by_arm=result,
        faults=len(acceptance.FAULTS),
        missed_by_both=len(missed),
        observed={k: sum(k in v for v in missed.values()) for k in acceptance.BUCKETS},
        unique={
            k: sorted(name for name, v in missed.items() if v == {k})
            for k in acceptance.BUCKETS
        },
    )


def conditions(stats):
    """Descriptive contrasts by two pre-existing conditions, before any action.

    Always retain both lower-bound policies and all four assigned arms. Never
    select on whether memory was used, whether a change was made or its result.
    """
    exact(stats["complete"], True)
    cells = []
    for clear in (False, True):
        for conflict in (False, True):
            selected = [
                (design.block(i), row)
                for i, row in zip(design.BLOCKS, stats["paired"], strict=True)
                if design.block(i)["clear"] == clear and design.block(i)["conflict"] == conflict
            ]
            exact(sorted(case["rule"]["include_min"] for case, _ in selected), [False, True])
            rows = [row for _, row in selected]
            for r in rows:
                exact(r["memory_sum"], r["G_N"] + r["B_V"])
                exact(r["verification_sum"], r["V_N"] + r["B_G"])
                exact(r["interaction"], r["B_V"] - r["G_N"])
                exact(r["interaction"], r["B_G"] - r["V_N"])
            effects = {
                label: dict(
                    numerator=sum(r[label] for r in rows),
                    denominator=len(rows) * (2 if label.endswith("_sum") else 1),
                )
                for label in stats["effects"]
            }
            cells.append(
                dict(
                    primary=clear,
                    directory_conflict=conflict,
                    blocks=[case["number"] for case, _ in selected],
                    effects=effects,
                )
            )
    for key, total in stats["effects"].items():
        exact(
            {
                part: sum(cell["effects"][key][part] for cell in cells)
                for part in ("numerator", "denominator")
            },
            total,
        )
    return cells
