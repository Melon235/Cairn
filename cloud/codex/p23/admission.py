"""Human authorization is out of scope. This module can only describe a hold."""

from cloud.codex.p20.p21 import costs
from cloud.codex.p21 import calibration
from cloud.codex.p21.core import exact, need
from cloud.codex.p22 import proposal

from . import plan

REQUIRES = (
    "INDEPENDENT_FRESH_TASKS_AND_ACCEPTANCE_LABELS",
    "APPROVED_READER_VERSION_AND_SCOPE",
    "TWO_SEPARATE_FAILURE_DOMAINS_AND_PERSISTENT_SIGNER",
    "TARGET_BUILDS_AND_FINAL_OFFLINE_DRESS_REHEARSAL",
    "REDACTION_AND_APPROVED_ACCOUNT_TRANSPORT",
    "RATE_AND_ALL_UNRELEASED_RESERVES_RECONCILED",
    "NEW_ONE_TIME_CALIBRATION_APPROVAL",
    "SEPARATE_ISOLATED_FOUR_ARM_PRODUCTION_CLIENT",
    "EXTERNAL_REVIEW_OF_BOTH_RETRIEVAL_SCOPES",
    "UNSEEN_CROSS_SESSION_ACCEPTANCE_AND_RECOVERY",
)
FORMAL = (
    "SIGNED_CALIBRATION_PERMISSION_AND_RESULTS",
    "SEPARATE_NEW_BATCH_AND_ONE_TIME_AUTHORIZATION",
)
KEEP = dict(
    position=38,
    closed=37,
    state="FROZEN",
    launch="START_CONSUMED",
    recovery="NO_SIGNED_DELIVERY",
    retry_allowed=False,
)


def legacy(report):
    exact(report["evidence"], plan.PRIOR)
    exact(
        report["previous"],
        dict(
            live_history_verified=False,
            original_pending=38,
            retry=False,
            start="START_CONSUMED",
        ),
    )
    exact(report["status"], "HOLD")
    exact(
        [
            report["authorized"],
            report["now_reconciled"],
            report["model_requests"],
            report["account_queries"],
            report["paid_usd"],
        ],
        [False, False, 0, 0, 0],
    )
    exact(report["outstanding"], list(REQUIRES))
    exact(report["formal"], list(FORMAL))
    return report["evidence"]


def cost_plan():
    spec = proposal.plan()
    exact(spec["sessions"], dict(calibration=8, formal=64))
    exact(spec["current_costs_reconciled"], False)
    exact(
        [
            spec["approved_tasks"],
            spec["account_queries"],
            spec["model_requests"],
            spec["automatic_retries"],
        ],
        [0, 0, 0, 0],
    )
    exact(spec["authorized"], False)
    exact(spec["must_reprice"], True)
    exact(spec["thinking"], "disabled")
    exact(
        [
            spec[k]
            for k in (
                "status",
                "model",
                "route",
                "api_version",
                "one_at_a_time",
                "prior_slots_reused",
                "quote_checked_in_old_plan",
            )
        ],
        [
            "PROPOSAL_ONLY",
            "deepseek-flash",
            "https://api.deepseek.com/anthropic/v1/messages",
            "2023-06-01",
            True,
            False,
            "2026-12-28",
        ],
        "PROPOSAL",
    )
    exact(
        [spec["request_reservation"], spec["cumulative_cap"], spec["calibration_subcap"]],
        [
            costs.money(costs.RESERVE),
            costs.money(costs.LIMIT),
            costs.money(calibration.SUBLIMIT),
        ],
    )
    exact(
        [costs.RESERVE, costs.LIMIT, calibration.SUBLIMIT], [786432000, 10000000000, 1250000000]
    )
    for batch, k in (("practice", "initial"), ("study", "paired")):
        exact([cell["arm"] for cell in plan.schedule(batch)], [item["arm"] for item in spec[k]])
    for extra in (0, 1):
        settled = calibration.SUBLIMIT - costs.RESERVE + extra
        covered = calibration.example_coverage(
            history=costs.PEAK_OBSERVED,
            other=0,
            settled=settled,
            open_calibration=0,
            ceiling=costs.LIMIT,
            subcap=calibration.SUBLIMIT,
        )
        exact(covered, extra == 0)
        spent = costs.LIMIT - costs.PEAK_OBSERVED - costs.RESERVE + extra
        exact(costs.fits(costs.PEAK_OBSERVED, spent, 0, costs.LIMIT), extra == 0)
    exact(
        [
            spec["limits"][k]
            for k in (
                "requests",
                "reply",
                "output",
                "changes",
                "checks",
                "bytes",
                "model_seconds",
            )
        ],
        [
            plan.LIMITS[k]
            for k in (
                "requests",
                "reply",
                "output",
                "changes",
                "checks",
                "request_bytes",
                "seconds",
            )
        ],
    )
    exact(
        [spec["limits"][k] for k in ("retries", "concurrent", "follow_redirects")],
        [0, 1, False],
    )
    return dict(
        quote=spec,
        limits=plan.LIMITS,
        units="USD",
        outstanding_risk=True,
        official_flash_only=True,
        provider_enabled=False,
        max_before_one_more_reservation=costs.money(calibration.SUBLIMIT - costs.RESERVE),
        reserve_per_outstanding_request=costs.money(costs.RESERVE),
        clipped_history=False,
        fresh_tariff_required=True,
    )


def hold(old, reader_ok):
    legacy(old)
    need(type(reader_ok) is bool)
    pending = list(REQUIRES)
    if not reader_ok:
        pending.append("OFFLINE_RETRIEVAL_SCREEN_FAILED")
    return dict(
        status="HOLD",
        authorized=False,
        approved_positions=0,
        provider_enabled=False,
        previous=dict(KEEP),
        historical_source="PUBLIC_FREEZE_REQUIREMENT_ONLY",
        account_queries=0,
        model_requests=0,
        paid_usd=0,
        reader_screen=reader_ok,
        default_changed=False,
        independent_people_verified=False,
        independent_physical_failure_domains=False,
        external_persistent_signer=False,
        remote_rollback_fence=False,
        live_four_arm_transport_verified=False,
        live_in_session_source_check_verified=False,
        prices_and_all_reservations_current=False,
        new_calibration_permission=False,
        requirements=pending,
        formal_requires=list(FORMAL),
    )
