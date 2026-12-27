"""Offline P2.1 readiness review. Never consume approval, access an account, or start a job."""

import hashlib
import json
import os
import re
import sys
from pathlib import Path

from cloud.codex.p15 import claim, gate
from cloud.codex.p15b.common import ROOT
from cloud.codex.p20 import blind_report, client_report, quality
from cloud.codex.p20.follow import review, run
from cloud.codex.p20.recovery import audit
from cloud.codex.p20.recovery import run as lab
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest, encode
from evaluation.development.flash.construction.trial.ledger import require

from . import costs, design

HERE = Path(__file__).resolve().parent
START = "63ef4aadb407143e9dd5cbfbb57b118952f5dd1d98d986b0c4711b1b46934176"
REGISTER = "6c15656348e56fed9784d5cbdccc703bba9648a0a526562ed399e12b36c54eae"
PARENT = "e399990f4a59644a0c7327e2bc6dbe86c566dd04"
READER = "584b79f35514a05ce93b77c10c82a5619a6b7fa23e5de14a04e0d9fb7b62e8d3"
PUBLIC = "93858ab8aa9f2751dc278fb5185dadb26caaca3f1aa6dbf75906813671e7aa60"
DOCUMENTS = (
    "opening.tsv",
    "opening.csv",
    "regression.csv",
    "clients.csv",
    "blind/rank.csv",
    "blind/checks.csv",
    "follow/contrast.csv",
    "follow/narratives.csv",
    "bridge.sh",
    "acceptance/run.py",
    "acceptance/examples.py",
    "rehearsal.json",
    "blind-plan.md",
    "confirm-plan.md",
    "../Cloud-04.md",
    "../Cloud-05.md",
    "../Cloud-16.md",
    "../Cloud-17.md",
    "../Cloud-18.md",
    "../Cloud-18b.md",
    "../Cloud-19.md",
    "p21.sh",
    "p21/costs.py",
    "p21/design.py",
    "../P2.1-validation.md",
)
MISSING = (
    "INDEPENDENT_FRESH_TASKS_AND_ACCEPTANCE_LABELS",
    "APPROVED_READER_VERSION_AND_SCOPE",
    "TWO_SEPARATE_FAILURE_DOMAINS_AND_PERSISTENT_SIGNER",
    "TARGET_BUILDS_AND_FINAL_OFFLINE_DRESS_REHEARSAL",
    "REDACTION_AND_APPROVED_ACCOUNT_TRANSPORT",
    "RATE_AND_ALL_UNRELEASED_RESERVES_RECONCILED",
    "SIGNED_CALIBRATION_PERMISSION_AND_RESULTS",
    "SEPARATE_NEW_BATCH_AND_ONE_TIME_AUTHORIZATION",
)


def sha(path):
    require(
        path.resolve() == Path(os.path.abspath(path))
        and path.resolve().is_relative_to(ROOT)
        and path.is_file()
        and not path.is_symlink(),
        "Expected regular evidence",
    )
    return hashlib.sha256(path.read_bytes()).hexdigest()


def public_manifest():
    entries = {name: sha(HERE.parent / name) for name in DOCUMENTS}
    # Normalize only the self-referential digest field. No other code is ignored.
    source = HERE / "admission.py"
    sha(source)
    raw, count = re.subn(
        rb'^PUBLIC[ \t]*=[ \t]*"(?:REPLACE_EVIDENCE|[0-9a-f]{64})"$',
        b'PUBLIC = "<registered>"',
        source.read_bytes(),
        flags=re.M,
    )
    require(count == 1, "Bad registration")
    entries["p21/admission.py"] = hashlib.sha256(raw).hexdigest()
    return digest(entries)


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=gate.no_duplicates)


def history():
    registration = ROOT / "cloud/codex/p15b/registration.json"
    started = ROOT / "cloud/codex/p15/STARTED.json"
    require(sha(registration) == REGISTER and sha(started) == START, "Old trial changed")
    original, marker = read(registration), read(started)
    require(re.fullmatch("[a-f0-9]{64}", marker["payload"]["instance"]), "Invalid claim")
    claim.verify(
        marker,
        original["identity"]["public"],
        dict(
            parent=PARENT, registration=digest(original), instance=marker["payload"]["instance"]
        ),
    )
    protocol = read(Path(ledger.__file__).with_name("protocol.json"))
    for field in ("limits", "model", "thinking"):
        require(encode(original[field]) == encode(protocol[field]), "Budget or model changed")
    traffic = original["traffic"]
    require(
        traffic["endpoint"] == gate.ENDPOINT == "https://api.deepseek.com/anthropic/v1/messages"
        and traffic["method"] == "POST"
        and traffic["concurrency"] == 1
        and traffic["redirects"] == traffic["retries"] == 0
        and original["pricing"]["peak_nusd"] == protocol["pricing"]["peak_nusd"],
        "Route drift",
    )
    return "START_CONSUMED"


def opening():
    scores = quality.scores()
    rows = quality.opening()
    summary = {}
    for arm in ("G", "B"):
        counts = []
        for answer in ("1", "0"):
            ids = [i for i, r in rows.items() if r["answer"] == answer]
            outcome = quality.summarize(scores["opening"], ids, arm, "handoff")
            counts.append((outcome["first"], outcome["empty"], outcome["wrong_only"]))
        require(counts == [(18, 0, 0), (0, 18, 0)], "First contact baseline changed")
        known = quality.summarize(scores["regression"], list(quality.cases()), arm, "handoff")
        require(
            (known["first"], known["top5"], known["locator"]) == (108, 119, 100),
            "Regression drift",
        )
        summary[arm] = dict(initial=18, negative_empty=18, regression_first=108)
    return summary


def clients():
    sample = client_report.summary(client_report.validate())
    require(
        [
            sample[k]
            for k in ("N", "G", "B", "initial", "later", "checked", "detail", "loopback")
        ]
        == [24, 24, 24, 12, 36, 24, 48, 360],
        "Missing client evidence",
    )
    return dict(offline_positions=72, real_model=False)


def independent():
    rank = blind_report.ranks(blind_report.ROOT / "rank.csv")
    stats = blind_report.summary(rank)
    checks = blind_report.checks(blind_report.ROOT / "checks.csv")
    failures = [int(r["n"]) for r in checks if r["outcome"] != "VERIFIED"]
    require(
        failures == [21] and (stats["guided"]["first"], stats["handoff"]["first"]) == (16, 14),
        "First observations changed",
    )
    review.load("contrast")
    follow = review.load("narratives")
    require(
        review.verdict(follow, "handoff")
        and not review.verdict(follow, "guided")
        and [tuple(review.stats(follow, m).values()) for m in review.METHODS]
        == [(11, 19, 5, 0, 0, 5588), (3, 3, 8, 13, 0, 2588), (11, 18, 5, 1, 0, 5342)],
        "Correction study drift",
    )
    return dict(
        negative_controls_verified=24 - len(failures),
        unresolved=failures,
        new_projects={method: review.stats(follow, method) for method in review.METHODS},
        supports_vs_guided=review.verdict(follow, "guided"),
        supports_vs_strict=review.verdict(follow, "handoff"),
    )


def recovery():
    data = read(HERE.parent / "rehearsal.json")
    require(
        data["program"] == lab.identity()
        and type(data["physical_hosts"]) is int
        and data["physical_hosts"] == 1
        and data["external_signer"] is False,
        "Unexpected lab",
    )
    require(
        all(
            type(v) is int and v > 0
            for k, v in data["memory"].items()
            if k not in {"wheel", "environment", "image"}
        )
        and data["memory"]["installed_entries"] == 1461
        and data["memory"]["boots"] == data["memory"]["receipts"] == 2
        and data["memory"]["identical_builds"] == 3
        and data["memory"]["workspace_blocks"] == 4
        and data["memory"]["fresh_indices"] == 1
        and all(
            re.fullmatch("[0-9a-f]{64}", data["memory"][k])
            for k in ("wheel", "environment", "image")
        )
        and data["memory"]["excluded"] == 1
        and data["memory"]["denied"] == 5,
        "Cold restore not reproduced",
    )
    expected = {"cuts": 12, "synthetic": 47, "headroom": 31, "schedule": 78}
    require(
        set(data["cases"]) == set(expected) and expected == audit.COUNTS, "Missing scenario"
    )
    boots = {"cuts": 7, "synthetic": 4, "headroom": 4, "schedule": 3}
    denied = {"cuts": 72, "synthetic": 8, "headroom": 3, "schedule": 3}
    for mode, n in expected.items():
        row = data["cases"][mode]
        events = [audit.sequence(mode, s) for s in audit.SLOTS[mode]]
        dispatches = sum(seq.count("dispatch") for seq in events)
        require(
            all(type(v) is int for v in row.values())
            and dispatches == n + (mode == "cuts")
            and row["boots"] == boots[mode]
            and row["denied"] == denied[mode]
            and row["frames"] == sum(map(len, events))
            and row["arrivals"] == row["reconstructed"] == n
            and row["duplicates"] == 0,
            "Missing recovery evidence",
        )
    return dict(
        physical_hosts=1,
        lab_arrivals=sum(expected.values()),
        duplicates=0,
        separate_infrastructure=False,
    )


def report():
    require(
        __debug__ and public_manifest() == PUBLIC and run.identity() == READER,
        "Changed package",
    )
    proposal = costs.report()
    return dict(
        status="HOLD",
        authorized=False,
        external_requests=0,
        account_queries=0,
        previous_claim=history(),
        pending_position=38,
        retry_allowed=False,
        live_history_verified=False,
        proposed_positions=design.verify(list(design.plan())),
        max_requested_retries=ledger.RETRIES,
        cap_usd=proposal["hard_cap"],
        reserve_usd=proposal["reserve"],
        opening=opening(),
        client=clients(),
        blind=independent(),
        recovery=recovery(),
        remaining=list(MISSING),
    )


def main():
    try:
        require(len(sys.argv) == 1, "No options")
        data = report()
    except Exception:
        print('{"status":"INVALID","authorized":false}')
        return 1
    print(json.dumps(data, sort_keys=True, indent=2))
    return 2


if __name__ == "__main__":
    sys.exit(main())
