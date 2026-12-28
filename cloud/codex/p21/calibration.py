"""Proposal and risk examples only. No sender, account client, approval or live switches."""

from copy import deepcopy

from cloud.codex.p20.p21 import costs

from . import warmup
from .core import exact, need

SUBLIMIT = 1_250_000_000
QUOTE = dict(
    checked="2026-12-28",
    page="https://api-docs.deepseek.com/quick_start/pricing/",
    html="8cdf5407047494abfb3405e1cad6a4f5675b836e171a11a1271bdc0335802d00",
    model="deepseek-flash",
    release="DeepSeek-V4.1-Flash-1214",
    peak_nusd=dict(miss=300, hit=6, output=1200),
    context=1048576,
    output=393216,
    thinking="disabled",
    recheck_before_use=True,
)


def example_coverage(*, history, other, settled, open_calibration, ceiling, subcap):
    """Disjoint exposures only. This arithmetic check cannot approve any transmission."""
    values = (history, other, settled, open_calibration, ceiling, subcap)
    if not all(costs.valid(v) for v in values):
        return False
    return (
        subcap <= min(SUBLIMIT, ceiling)
        and settled + open_calibration + costs.RESERVE <= subcap
        and costs.fits(history, settled, other + open_calibration, ceiling)
    )


def plan():
    # No assignment of prior or dry-run material to a future experiment.
    cells = []
    for ticket, order in (("K1", "NGB"), ("K2", "BGN")):
        for arm in order:
            cells.append(dict(order=len(cells) + 1, ticket=ticket, arm=arm))
    exact("".join(r["arm"] for r in cells), "NGBBGN")
    exact([x["arm"] for x in warmup.PLAN], [x["arm"] for x in cells])
    return cells


def estimates():
    costs.tariff()
    rates = QUOTE["peak_nusd"]
    exact([rates["miss"], rates["hit"], rates["output"]], list(costs.PEAK))
    exact(rates["miss"] * QUOTE["context"] + rates["output"] * QUOTE["output"], costs.RESERVE)
    rows = []
    for item in costs.EXAMPLES:
        amount = costs.estimate(6, multiple=item.multiple, cold=item.cold)
        rows.append(
            dict(
                scenario=item.name,
                calibration_usd=costs.money(amount),
                with_one_reservation=costs.money(amount + costs.RESERVE),
                room_for_reservation=example_coverage(
                    history=costs.PEAK_OBSERVED,
                    other=0,
                    settled=amount,
                    open_calibration=0,
                    ceiling=costs.LIMIT,
                    subcap=SUBLIMIT,
                ),
            )
        )
    exact(
        [r["calibration_usd"] for r in rows],
        ["0.033053138", "0.176827719", "0.353655438", "0.884138595"],
    )
    exact([r["room_for_reservation"] for r in rows], [True, True, True, False])
    return rows


def report():
    proposal = plan()
    need(len(proposal) == costs.CALIBRATION == 6)
    return dict(
        status="PROPOSAL_ONLY",
        authorized=False,
        account_queries=0,
        model_requests=0,
        quote=deepcopy(QUOTE),
        route="https://api.deepseek.com/anthropic/v1/messages",
        api_version="2023-06-01",
        fallback=False,
        auto_retries=False,
        cells=proposal,
        uses_prior_tickets=False,
        scored=False,
        automatic_start=False,
        limits=dict(
            retries=0,
            concurrent=1,
            follow_redirects=False,
            requests=24,
            reply=2048,
            output=24576,
            changes=32,
            checks=2,
            bytes=131072,
            model_seconds=1200,
        ),
        aggregate=dict(sessions=6, requests=144, output=147456),
        proposed_calibration_cap=costs.money(SUBLIMIT),
        cumulative_cap=costs.money(costs.LIMIT),
        reservation=costs.money(costs.RESERVE),
        reconciled=False,
        example_history_floor=costs.money(costs.PEAK_OBSERVED),
        examples=estimates(),
    )
