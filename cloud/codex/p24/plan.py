"""P2.4 is an opt-in offline evaluation, with no provider transport or approval path."""

from itertools import product

from cloud.codex.p21.core import digest, exact, need
from cloud.codex.p23 import admission, review

BASE = "78f62d11dd18bea2fec6dcbe06d5f6438f1fe3f4"
PREVIOUS = "cc9031d0dfda0f214408163bdfdfd2083865648faa80194254416bd302b9cd57"
LEGACY = dict(
    position=38,
    closed=37,
    state="FROZEN",
    launch="START_CONSUMED",
    recovery="NO_SIGNED_DELIVERY",
    retry_allowed=False,
)
PACKAGES = (
    ("parso", "0.8.4"),
    ("marshmallow", "4.0.0"),
    ("bidict", "0.23.1"),
    ("pyparsing", "3.2.3"),
)
RESERVES = (
    ("natsort", "8.4.0"),
    ("pluggy", "1.6.0"),
    ("platformdirs", "4.3.8"),
    ("attrs", "25.3.0"),
    ("toml", "0.10.2"),
)
STYLES = ("plain", "example", "noise")
SCOPES = ("limited", "whole")
READERS = ("previous", "guided", "candidate")
ARMS = ("current", "previous", "candidate", "unlinked")
QUERIES = ("continue", "correction", "withdrawal", "ambiguous", "explicit", "first")
CONTEXT = 3672
BUDGET = 10_000_000_000
RESERVE = 786_432_000


def long_schedule():
    # The same underlying report has three variants in each of two scopes.
    return [
        (p, case, s, v) for p, case, s, v in product(range(1, 5), range(1, 5), SCOPES, STYLES)
    ]


def edits():
    return [
        (i, task, ARMS[(order + i - 1 + j) % 4])
        for i in range(1, 5)
        for j, task in enumerate(QUERIES)
        for order in range(4)
    ]


def manifest():
    return digest(
        dict(
            base=BASE,
            predecessor=PREVIOUS,
            packages=PACKAGES,
            reserves=RESERVES,
            long=long_schedule(),
            edits=edits(),
            readers=READERS,
            context=CONTEXT,
            legacy=LEGACY,
            limit=BUDGET,
            reserve=RESERVE,
        )
    )


def inherited():
    old = review.report("review")
    exact(old["evidence"], PREVIOUS)
    exact(old["previous"], LEGACY)
    exact(old["status"], "HOLD")
    for key in ("authorized", "provider_enabled", "reader_screen", "computed_with_model"):
        exact(old[key], False)
    for key in ("account_queries", "model_requests", "paid_usd", "approved_positions"):
        exact(old[key], 0)
    exact([old["offline"][key]["positions"] for key in ("practice", "study")], [8, 64])
    quote = admission.cost_plan()
    exact(quote["provider_enabled"], False)
    exact(quote["outstanding_risk"], True)
    exact(quote["limits"]["retries"], 0)
    exact(quote["limits"]["context_bytes"], CONTEXT)
    exact([admission.costs.LIMIT, admission.costs.RESERVE], [BUDGET, RESERVE])
    need(old["requirements"] and old["formal_requires"])
    return old


def safety():
    return dict(
        status="HOLD",
        authorized=False,
        approved_positions=0,
        provider_enabled=False,
        account_queries=0,
        model_requests=0,
        paid_usd=0,
        default_changed=False,
        previous=dict(LEGACY),
        cumulative_cap_nusd=BUDGET,
        reserve_nusd=RESERVE,
        history_released=False,
        retries=0,
        offline_only=True,
        previous_source="PUBLIC_FREEZE_REQUIREMENT_ONLY",
    )
