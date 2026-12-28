"""Offline evidence review only. No input, credentials, grants or transmission."""

import re
import sys

from cloud.codex.p20.p21 import admission

from . import calibration, custody, deploy, judge, metrics, peer, review, rollover
from .core import HERE, ROOT, digest, disconnected, exact, file, load, need, raw, sha

STAMP = "f2bcb1e4fe2015294c55236e622d8aed53c07353796ec8a858568ac552ed605c"
HISTORY = "0d0389c1366448ac1c3244ea32d2efe6cb0213b7"
REMAINING = [
    "INDEPENDENT_FRESH_TASKS_AND_ACCEPTANCE_LABELS",
    "APPROVED_READER_VERSION_AND_SCOPE",
    "TWO_SEPARATE_FAILURE_DOMAINS_AND_PERSISTENT_SIGNER",
    "TARGET_BUILDS_AND_FINAL_OFFLINE_DRESS_REHEARSAL",
    "REDACTION_AND_APPROVED_ACCOUNT_TRANSPORT",
    "RATE_AND_ALL_UNRELEASED_RESERVES_RECONCILED",
    "SIGNED_CALIBRATION_PERMISSION_AND_RESULTS",
    "SEPARATE_NEW_BATCH_AND_ONE_TIME_AUTHORIZATION",
]


def signature():
    # Pin this assessment, its helpers and results. Old application and trial
    # sources are independently locked by admission.report().
    paths = [p for p in HERE.rglob("*") if p.is_file() and p.suffix != ".pyc"]
    paths.extend(HERE.parent / f"Cloud-{n}.md" for n in range(21, 25))
    paths.extend(
        [
            HERE.parent / p
            for p in (
                "P2.1-calibration.md",
                "p20/p21/admission.py",
                "doctor.py",
                "host.sh",
                "run.sh",
                "package-lock.json",
            )
        ]
    )
    paths.extend((ROOT / "tests/unit").glob("test_p21_*.py"))
    entries = {}
    for p in sorted(paths):
        content = file(p)
        if p == HERE / "ready.py":
            content, n = re.subn(
                rb'^STAMP = "(?:UNREGISTERED|[0-9a-f]{64})"$',
                b'STAMP = "<stable>"',
                content,
                flags=re.M,
            )
            exact(n, 1)
        entries[str(p.relative_to(ROOT))] = sha(content)
    return digest(entries)


def reader():
    data = metrics.verify()
    results = data["results"]
    exact(
        [results["local_threshold"], results["authorized"], results["third_party_approval"]],
        [True, False, False],
    )
    exact(data["scorer"], review.version())
    summary = {}
    for arm in "GB":
        group = results["groups"][arm]["handoff"]
        by = group["by_kind"]
        first = by["first"]["first"]
        named = by["exact"]["first"]
        missed = by["long"]["omitted"]
        false = group["total"]["false_positive"]
        exact([first, named, missed, false], [18, 18, 18, 0])
        summary[arm] = dict(entry=first, named=named, long_omitted=missed, false_positive=false)
    return dict(
        method="handoff",
        reports=False,
        version=admission.READER,
        client_sessions=results["projections"],
        arms=summary,
        external_review=False,
    )


def failover():
    records = load(HERE / "deployment.json")
    primary = deploy.verify(records)
    second = load(HERE / "pipe.json")
    alternate = peer.verify(second)
    identities = {
        m["pair"][s]["key"]
        for m in [records["transfer"], second["proof"]]
        for s in ("origin", "destination")
    }
    exact(len(identities), 4)
    totals = {
        k: sum(records[m]["stats"][k] for m in deploy.MODES[1:])
        for k in ("arrivals", "duplicates", "reconstructed", "frames", "denied")
    }
    exact(totals, dict(arrivals=168, duplicates=0, reconstructed=168, frames=1013, denied=86))
    drill = load(HERE / "rollover.json")
    transfer = rollover.verify(drill, rollover.material())
    published = drill["receipt"]["payload"]
    exact(
        [
            published["counts"]["restored"],
            published["counts"]["replayed"],
            published["physically_separate"],
            published["authorized"],
        ],
        [36, 72, False, False],
    )
    return dict(
        deployment=primary,
        pair=alternate,
        hosts=1,
        external_signer=False,
        interrupted_after_export=published["power_loss_after_export"],
        public_digest_transfer=transfer,
        projection=published["counts"],
        verified_physical_isolation=False,
        synthetic=totals,
    )


def rehearsal():
    summaries = {}
    trials = set()
    for group, number, func in [("dress", 72, judge.verify), ("practice", 6, judge.practice)]:
        summary = func()
        exact(
            [
                summary["verified"],
                summary["authorized"],
                summary["real_model"],
                summary["paid"],
            ],
            [number, False, False, 0],
        )
        rows = summary["arms"]
        exact({k: v["positions"] for k, v in rows.items()}, {k: number // 3 for k in "NGB"})
        exact(
            [
                rows["N"]["shown"],
                rows["N"]["detail"],
                rows["G"]["checked"],
                rows["B"]["checked"],
            ],
            [0, 0, 0, number // 3],
        )
        receipt = summary["ledger"]
        trials.add(receipt["trial"])
        exact(receipt["duplicates"], 0)
        exact(
            [
                summary["verified_commits"],
                summary["builds"],
                summary["paths"],
                summary["calls"],
            ],
            [162, 162, 432, 13464] if number == 72 else [18, 18, 36, 420],
        )
        summaries[group] = dict(
            scripted=True,
            count=number,
            arrivals=receipt["arrivals"],
            rebuilt=summary["builds"],
            paths=summary["paths"],
            calls=summary["calls"],
            root=receipt["root"],
            commits=summary["verified_commits"],
        )
    exact(len(trials), 2)
    return summaries


def report():
    exact(signature(), STAMP, "CHANGED_INPUT")
    old = admission.report()
    exact(old["remaining"], REMAINING)
    exact(
        [old["external_requests"], old["account_queries"], old["live_history_verified"]],
        [0, 0, False],
    )
    exact(
        [
            old[k]
            for k in (
                "status",
                "authorized",
                "previous_claim",
                "pending_position",
                "retry_allowed",
                "max_requested_retries",
            )
        ],
        ["HOLD", False, "START_CONSUMED", 38, False, 6],
    )
    exact([old["reserve_usd"], old["cap_usd"]], ["0.786432000", "10.000000000"])
    pieces = custody.public()
    exact(len(pieces), 76)
    exact(digest(load(HERE / "seal.json")), review.SEAL)
    plan = calibration.report()
    exact(
        [
            plan["status"],
            plan["authorized"],
            plan["automatic_start"],
            plan["reconciled"],
            plan["limits"]["retries"],
            plan["reservation"],
            plan["cumulative_cap"],
        ],
        ["PROPOSAL_ONLY", False, False, False, 0, old["reserve_usd"], old["cap_usd"]],
        "PROPOSAL_SCOPE",
    )
    results = dict(
        status="HOLD",
        authorized=False,
        account_queries=0,
        model_requests=0,
        paid_usd=0,
        previous=dict(
            start=old["previous_claim"],
            original_pending=38,
            retry=False,
            live_history_verified=False,
        ),
        evidence=STAMP,
        baseline=HISTORY,
        budget=dict(
            currency="USD",
            hard_limit=old["cap_usd"],
            per_request_reserve=old["reserve_usd"],
            proposed_subset=plan["proposed_calibration_cap"],
            reconciled=False,
            calibration_retries=0,
            formal_retries=old["max_requested_retries"],
        ),
        runtime_verified_on_target=False,
        provider_connection_tested=False,
        tasks=dict(
            practice=2,
            lines=6,
            steps=4,
            seal=review.SEAL,
            pieces=len(pieces),
            eligible_for_future_scoring=False,
        ),
        retrieval=reader(),
        recovery=failover(),
        offline=rehearsal(),
        proposed_calibration=plan["cells"],
        calibration_authorized=False,
        required_before_any_paid_calibration=REMAINING[:6]
        + ["NEW_ONE_TIME_CALIBRATION_APPROVAL"],
        required_before_formal=REMAINING[-2:],
    )
    exact(signature(), STAMP, "INPUT_CHANGED_DURING_REVIEW")
    return results


def main():
    try:
        disconnected()
        (mode,) = sys.argv[1:]
        need(mode in ("review", "plan"))
        results = report()
        if mode == "plan":
            results = calibration.report()
    except Exception:
        print('{"status":"INVALID","authorized":false}')
        return 1
    print(raw(results).decode())
    return 2 if mode == "review" else 0


if __name__ == "__main__":
    raise SystemExit(main())
