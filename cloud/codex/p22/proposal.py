"""Proposal only. No sending, credentials, account lookup, release or approval input."""

from cloud.codex.p20.p21 import costs
from cloud.codex.p21 import calibration
from cloud.codex.p21.core import exact, need

from .design import ARMS, ORDERS


def design():
    calibration_order = ("NGBV", "VBGN")
    exact(calibration_order[0], calibration_order[1][::-1])
    warm = [
        dict(example=n, arm=a) for n, order in enumerate(calibration_order, 1) for a in order
    ]
    rows = []
    for step in range(1, 5):
        for i in range(4):
            order = ORDERS[(i + step - 1) % 4]
            rows.extend(dict(project=i + 1, step=step, arm=a) for a in order)
    distinct = {(r["project"], r["step"], r["arm"]) for r in rows}
    need(len(warm) == 8 and len(rows) == len(distinct) == 64)
    for i in range(4):
        for col in ("project", "step"):
            group = [r for r in rows if r[col] == i + 1]
            for j in range(4):
                exact(sorted(r["arm"] for r in group[j::4]), sorted(ARMS))
    return warm, rows


def estimate(n, m):
    return costs.estimate(n, multiple=m.multiple, cold=m.cold)


def estimates():
    costs.tariff()
    result = []
    for m in costs.EXAMPLES:
        warm = estimate(8, m)
        whole = estimate(72, m)
        result.append(
            dict(
                scenario=m.name,
                calibration=costs.money(warm),
                formal=costs.money(estimate(64, m)),
                combined=costs.money(whole),
                warm_plus_reserve=costs.money(warm + costs.RESERVE),
                warm_example_room=calibration.example_coverage(
                    history=costs.PEAK_OBSERVED,
                    other=0,
                    settled=warm,
                    open_calibration=0,
                    ceiling=costs.LIMIT,
                    subcap=calibration.SUBLIMIT,
                ),
                combined_example_room=costs.fits(costs.PEAK_OBSERVED, whole, 0, costs.LIMIT),
            )
        )
    exact([v["warm_example_room"] for v in result], [True, True, False, False])
    exact([v["combined_example_room"] for v in result], [True, True, True, False])
    return result


def plan():
    old = calibration.report()
    warm, study = design()
    exact([old["authorized"], old["account_queries"], old["model_requests"]], [False, 0, 0])
    return dict(
        status="PROPOSAL_ONLY",
        authorized=False,
        account_queries=0,
        model_requests=0,
        alternative_to_prior_six=True,
        prior_slots_reused=False,
        approved_tasks=0,
        model=old["quote"]["model"],
        route=old["route"],
        api_version=old["api_version"],
        quote_checked_in_old_plan=old["quote"]["checked"],
        must_reprice=True,
        thinking="disabled",
        one_at_a_time=True,
        sessions=dict(calibration=8, formal=64),
        initial=warm,
        paired=study,
        limits=old["limits"],
        automatic_retries=0,
        cumulative_cap=old["cumulative_cap"],
        calibration_subcap=old["proposed_calibration_cap"],
        request_reservation=old["reservation"],
        current_costs_reconciled=False,
        examples=estimates(),
    )
