"""Read-only review of published P2.2 measurements. No grant, credentials or live route."""

import re
import sys
from pathlib import Path

from cloud.codex.p21 import ready
from cloud.codex.p21.core import ROOT, digest, disconnected, exact, file, load, need, raw, sha

from . import (
    ablation,
    candidate,
    contribution,
    cue_study,
    factors,
    fieldscore,
    headings,
    journeys,
    labels,
    outcomes,
    paired,
    proposal,
    reach,
    recheck,
    release,
    remaining,
    replay,
    routing,
    sample,
    sessions,
    upstream,
    verdict,
)
from . import (
    unseen as study,
)

HERE = Path(__file__).resolve().parent
STAMP = "d597d2f421fc2427a809431312249498b6619aaa5c96b47dda82951336c1112a"
EVIDENCE = {
    "reports.json": "fcfb5ba5ac89ba5d96607dc175ee46aeaa77da60e3abf3db25b30b17163442c4",
    "sessions.json": "d50557f8d070e4da9d06ca5b011615ad6119497b6de5c33f0137d6c75d7b4adc",
    "factors.json": "ea6c38413ec22de608f7bea81242188fa3733457cf9fd4143d3d66b482fdbe75",
    "release.json": "c4966657942a1ca4b08089feb9603e3d1486af903e1c81d9cccfec6c41bf091c",
    "locations.json": "db19692ee04f9259723ff0dc113d7ce7adc9fa72fc4d6f19c853f5cd05d88735",
    "upstream.json": "ad01b6121062d83efa2740518e680ba0595ce79ca10a24539fb4b827e418ef4d",
    "final-reports.json": "deb12f1609ec1b854b6da3f6f5243352b331a163a0fb397fe506af9bfec105c0",
    "final-sessions.json": "1e8d61c5700eb94ea5442cf6927ab6ba52b05de812802db589dc45c0ce85c510",
    "final-factors.json": "f966e744cc37cc3ec8e93a65f3b599ccb335b59f588af1be7795e9584c0341c5",
    "final-release.json": "5f335b297a6ca67af2665558bd1d31bc7976b70afcadd6968bfe41ae011499bd",
    "recheck.json": "915055409f56b08b2ae39c7ccf11536980685f466362633aa3be6c225b527e2e",
    "events.json": "46c3ac0de7a261743fbca06c894e8f9e0798c48543eaf3b4359905d40508e08b",
    "unseen.json": "f8d5778f12ed875efaf7a21203ef95b45c2df77878a32763de1a771b9956d2ba",
    "paired.json": "d8a4003385d7a0855945bb5d2ac55ece83d44a906ecf0f475f4aca4ee16c802b",
    "headings.json": "085ec7091c7ec8854e51cf704f3c32c9b3fa84f3393d83a261eac61d8ceac260",
    "labels.json": "e737113919e71b695c6f980e9eab55fc8b0c96b656c4cbb4e7a9a7dad90e984b",
    "ablation.json": "17b095a2d0d032ac203c926d375e11134de8825e948132bae0dc71790a9b92d0",
    "cue_study.json": "ee74e5c90792ab4d6f3d6ba96dbea3f69da3d94b6357a8ac50f55c6ff9c6586b",
    "routing.json": "98be03011361118d2018b9d125efe6cf0437c573bb5ba86c4ddc2e891cadf609",
    "repair-reports.json": "8bc30d7d9e8a73d50bc8da6cf36c0c382957dfc3b4449ac27c6bfc6900140053",
    "repair-sessions.json": "06264a636a41ffc5afb02b71876aa42eab28a6561159be980da56bc87c9ba3e1",
    "repair-factors.json": "cdeee05ecf42f70f761d7d67cee77a7cc7b2d9927d1c5c32fea5e25d4117438d",
    "repair-release.json": "1021166e9d292136a040737e48de05cd2f900083b19303f3760ca34c6ee1ff9d",
    "repair-journeys.json": "4d03d83c449145502e9c5e27cc110d4574cf6420b8a7e62e09d8ed5e6052a6c9",
    "repair-unseen.json": "7f34cc967878bfa2ca3908689e546c47d327594c15e031aee6383239e29de314",
    "repair-paired.json": "7ea9b11378c55016dc67b2715be09ced4428fe4d4612be0a096d5207142d45a6",
    "remaining-unseen.json": "4028d4e4465862fadaae569dca791284cb28c657658b8162874cee0f2a4867a5",
    "remaining-paired.json": "122f9f28c7b39e99ef5218b0970e6e8453232299ed789b13ba9012bc8a53758f",
    "journeys.json": "a552f989df1477ec2f2bab285b651fe6dff6e07f32d4fa04917a669d54ccce19",
    "current-reports.json": "2fbdf9cd6cdc4f271e2eb22f809ba361294b695bf09b41fe6e0417c7ceb84c14",
    "current-sessions.json": "5c294c144efefc68852a1463041f4ae734d6d84581eed7c66f8fc48524a327bc",
    "current-factors.json": "4a0a724e0f8b6b9d2c6e7529c480f18bb319942594afa59f6bd0f00557293c01",
    "current-release.json": "9d5d69ef3142a1bab48d2ca8c52f6b2ac1a5facd4d811a730229cad8f7893a11",
    "current-unseen.json": "e34aab2245f16fa6db07dbeb933f34a755ceaba7c75de5c6677e7f7bf9bf57bd",
    "current-paired.json": "dc36032c9cc19ca56442cca6fc6d8c1858ace468182aad0225335248ae5bd0bd",
    "current-journeys.json": "b92f42abf9cf18420267395539b7fd8809971307e8a7217812ea34e198383fb3",
}
# Frozen before the first disjoint-file observation, recorded across the two protocols.
REGISTERED = {
    "unseen": "e010a2ab20e3b3da5fa72e9b49bc35992d61fd3a7ea40eff9369c1e0c5a41c13",
    "paired": "cc4cdc431cdc8696cc47505ce4c7ceb7389917dc7759d8978cdb1e801e4a64af",
    "replay": "0d24ede889124721011703fbdd9141036144043a4a5b473f4d7ec91f7129a531",
    "sessions": "0b908d0f9c290dfc316caf8275e3edb8619e1f5bad4ef754cc767184e7c03565",
    "factors": "5e6fc5748066a95919d54b213b9f58d09e5c7916965eb2c41bdc41da398e1bce",
    "release": "6ca9e121afb649fa27b000744f51ff618deba90657a96bb4b701b9d074423b6d",
    "journeys": "ed9e26945fad6c8c7755065c2ff1f917938d3670e09545dc4552371c39323fca",
}
VERSION = {
    "replay": replay.identity,
    "factors": factors.version,
    "release": release.version,
    "sessions": sessions.version,
    "paired": paired.identity,
    "unseen": study.version,
    "journeys": journeys.version,
}


SECOND = {
    "unseen": "ca6eeca8abfb69b11bd01aa9d616c96f96662ff3e19fc671e6038a0fcc17eb73",
    "paired": "96a8e60dba13c5557c986c87deeda9f925c1efc50fb0a9b1e6f29b745c2a15f5",
    "replay": "970bf8415ec236a81ed4276eb806bb86b4d0fb555a34b1348d2a7882baa0c6d8",
    "sessions": "ae6366aa331c91f7220952cd08804ace117ff100bde1e98a3c5bb44efc67bfdb",
    "factors": "cc8452535b1077170b5c0a498488f28fd3a7e78a64b3a45c331558866a52973b",
    "release": "f6efa3db85fe4668a6b3996f300e6587f64e288dc4114f4fa243877020a08798",
    "journeys": "18fc558d76c66032f357694b55d3baa5835fc53f5c6df617328727c93d41222a",
}
REPAIR = {
    "unseen": "e490da1fe7fb2f446c9cc702bff6d1732558edd392dd17ec93dc5255cac971f9",
    "paired": "1d947ccbb74149b2200f86595c0e8a57e9d625062f9e759fb948b199048c9224",
    "replay": "bc5ac330ad562d45df6b89a4d2040bc53c7a7d742ff4f8774dff1e539dea81e9",
    "sessions": "550299a99576076b2597cb970d1352c45311b19ca1b65628b58d56596a65acbd",
    "factors": "b64145aea6bb3de56bab4be53ce3375c2953a0a7a3bc380def856d831c118bd3",
    "release": "4f53d585003dcb7a861a0994af60b5c3fd02a31ee5714b76d3f28f4706f7dfdb",
    "journeys": "a9c553cfa092eaae094d95415b3ac02171a229d7b02ad70cba33784e6a8b7bd3",
}


def identity(key, current, repair=False):
    need(not (current and repair))
    return REPAIR[key] if repair else SECOND[key] if current else REGISTERED[key]


def check_versions():
    exact(sha(file(HERE / "candidate.json")), candidate.REGISTERED)
    exact({k: f() for k, f in VERSION.items()}, REPAIR)
    for k in VERSION:
        need(len({REGISTERED[k], SECOND[k], REPAIR[k]}) == 3)
        need(SECOND[k].encode() in file(HERE / "second.md"))
        need(REPAIR[k].encode() in file(HERE / "narrative.md"))


def signature():
    paths = [p for p in HERE.rglob("*") if p.is_file() and p.suffix != ".pyc"]
    paths.extend((ROOT / "src/cairn_continuity").rglob("*.py"))
    paths.extend((ROOT / "tests/unit").glob("test_p22_*.py"))
    paths.extend(HERE.parent / f"Cloud-{n}.md" for n in range(26, 37))
    paths.extend([HERE.parent / "P2.2-validation.md", ROOT / "docs/continuity.md"])
    items = {}
    for path in sorted(paths):
        blob = file(path)
        if path == HERE / "review.py":
            blob, count = re.subn(
                rb'^STAMP\s*=\s*"[a-f0-9]{64}"$', b'STAMP = ""', blob, flags=re.M
            )
            exact(count, 1)
        items[path.relative_to(ROOT).as_posix()] = sha(blob)
    return digest(items)


def published(key):
    blob = file(HERE / key)
    exact(sha(blob), EVIDENCE[key], "EVIDENCE_CHANGED")
    return load(HERE / key)


def measured(a, b, c, d, *, confirmation=False, current=False, repair=False):
    need(sum([confirmation, current, repair]) <= 1)
    prefix = (
        "repair-" if repair else "current-" if current else "final-" if confirmation else ""
    )
    sheet = file(HERE / (prefix + "reports.csv"))
    if confirmation or current or repair:
        exact(a["evidence"]["installation"], b["installation"])
        exact(b["installation"], c["evidence"]["installation"])
        exact(a["evidence"]["code"], identity("replay", current, repair))
        exact(b["version"], identity("sessions", current, repair))
        exact(c["evidence"]["version"], identity("factors", current, repair))
        exact(d["code"], identity("release", current, repair))
    exact(sha(sheet), a["table"])
    exact(a["results"], replay.report(sheet))
    need(a["results"]["checklist"])
    exact(sessions.summarize(b["rows"]), b["groups"])
    exact([b["guards"], b["signatures"]], [24, 6])
    exact(factors.summary(c["rows"]), c["results"])
    exact(d["incoming"], digest(c))
    exact(release.summarize(c["rows"], d["rows"], d["controls"]), d["results"])
    effect = d["results"]["differences"]["accepted"]
    need(effect["complete"])
    return dict(
        regression=a["results"]["observations"],
        rows=[
            a["table"],
            digest(b["rows"]),
            digest(c["rows"]),
            digest([d["rows"], d["controls"]]),
        ],
        handover=b["groups"],
        guards=b["guards"],
        actions=c["results"]["actions"],
        installed=effect["arms"],
        effects=effect["effects"],
        joined=contribution.joined(c["rows"], d["rows"]),
        sensitivity=contribution.sensitivity(effect),
        conditions=contribution.conditions(effect),
        layers=contribution.layers(c["rows"], d["rows"], d["controls"]),
        local_only=d["results"]["local_only"],
        controls=d["results"]["controls"],
        installed_checks=d["results"]["checks"],
    )


def unseen(observed, pairs):
    # The original installed observer is a distinct earlier build. Its private
    # chain can only be recomputed with that historical code (archive.sh e).
    exact(
        observed["seal"]["code"],
        "3df5168431c1cee69a3c255554287012f8c52ef37cb48eac19fedc590b7267df",
    )
    exact(
        observed["grader"], "58b8ee25c9f3a462a113c3450269bab3e379b2b37f4d7d0f887fd1d2a45a7329"
    )
    exact(observed["grader"], upstream.grader())
    exact(fieldscore.summarize(observed["rows"]), observed["results"])
    exact(pairs["locations"], digest(observed))
    exact(upstream.summarize(pairs["rows"]), pairs["results"])
    return dict(
        ranges=observed["results"]["ranges"],
        upstream=pairs["results"],
        status=observed["results"]["status"],
        replacement_retest=observed["results"]["replacement_retest"],
        default_changed=False,
    )


def transport(previous, repeated):
    exact(
        repeated["seal"]["code"],
        "9f674bad600d2cbd3d068e5912d0cc267b34822bc4e64b6636f70e3ee5f91585",
    )
    exact(repeated["audit"], recheck.seal())
    exact(repeated["audit"], "1de08030e70c6e237cc448c0ddc9a9ed3715189b4db386b9e31f3f04c5e15109")
    exact(repeated["previous"], digest(previous))
    exact(repeated["previous"], recheck.FIRST)
    exact(repeated["grader"], previous["grader"])
    exact(fieldscore.summarize(repeated["rows"]), repeated["results"])
    comparison = recheck.classify(previous["rows"], repeated["rows"], repeated["transforms"])
    exact(comparison, repeated["comparison"])
    return dict(
        development=True,
        transitions=comparison,
        status=repeated["results"]["status"],
        ranges=repeated["results"]["ranges"],
    )


def fresh(data, controls, image, *, current=False, repair=False, cohort=sample):
    need(cohort is sample or (repair and cohort is remaining))
    if repair:
        exact(data["seal"]["sample"], cohort.PLAN)
    exact(data["seal"]["version"], identity("unseen", current, repair))
    exact(data["seal"]["installation"], image)
    exact(data["seal"]["count"], len(study.schedule(cohort)))
    exact(data["grader"], identity("paired", current, repair))
    exact(verdict.summarize(data["rows"], cohort), data["results"])
    exact(controls["locations"], digest(data))
    exact(paired.summary(controls["rows"], cohort), controls["results"])
    return dict(
        navigation=data["results"],
        upstream=controls["results"],
        default_changed=False,
        reading=reach.explain(data["rows"], cohort),
    )


def multistep(data, image, *, current=False, repair=False):
    exact(data["version"], identity("journeys", current, repair))
    exact(data["installation"], image)
    exact([data["guards"], data["signatures"]], [16, 12])
    exact(journeys.summary(data["rows"]), data["results"])
    return data["results"]


def guard():
    original = ready.report()
    exact(
        [
            original["status"],
            original["authorized"],
            original["model_requests"],
            original["account_queries"],
        ],
        ["HOLD", False, 0, 0],
    )
    exact(
        original["previous"],
        dict(
            start="START_CONSUMED",
            original_pending=38,
            retry=False,
            live_history_verified=False,
        ),
    )
    budgets = original["budget"]
    exact(
        [budgets["hard_limit"], budgets["per_request_reserve"], budgets["reconciled"]],
        ["10.000000000", "0.786432000", False],
    )
    plan = proposal.plan()
    exact(
        [
            plan["authorized"],
            plan["status"],
            plan["request_reservation"],
            plan["cumulative_cap"],
            plan["calibration_subcap"],
            plan["limits"]["retries"],
            plan["current_costs_reconciled"],
        ],
        [
            False,
            "PROPOSAL_ONLY",
            budgets["per_request_reserve"],
            budgets["hard_limit"],
            budgets["proposed_subset"],
            0,
            False,
        ],
    )
    return original, plan


def comparison(confirmed, previous, cohort):
    inputs = [
        published(f"current-{stem}.json")
        for stem in ("reports", "sessions", "factors", "release")
    ]
    repeated = measured(*inputs, current=True)
    exact(repeated, confirmed)
    image = inputs[1]["installation"]
    need(image != published("final-sessions.json")["installation"])
    history = multistep(published("current-journeys.json"), image, current=True)
    old_steps = published("journeys.json")["rows"]
    new_steps = published("current-journeys.json")["rows"]
    different = [
        dict(line=row["line"], step=row["step"])
        for a, row in zip(old_steps, new_steps, strict=True)
        if a != row
    ]
    old = published("unseen.json")
    new = published("current-unseen.json")
    current_pairs = published("current-paired.json")
    current_data = fresh(new, current_pairs, image, current=True)
    comparison = reach.compare(old["rows"], new["rows"])
    exact(published("paired.json")["rows"], current_pairs["rows"], "CONTROL_REPLAY")
    changes = {
        k: sum(a != b for a, b in zip(old["rows"][k], new["rows"][k], strict=True))
        for k in old["rows"]
    }
    return dict(
        extra_independent_issues=0,
        against_registered=comparison,
        historical_gate=reach.history_gate(history),
        scripted_match=repeated == confirmed,
        previous_transition_errors=previous["groups"]["receipt"]["misled"],
        changed_transitions=different,
        history=history,
        changed_navigation=changes,
        replay=current_data,
        previous_opened=cohort["reading"]["confirmed_first_reads"],
    )


def post_opening(confirmed):
    inputs = [
        published(f"repair-{stem}.json")
        for stem in ("reports", "sessions", "factors", "release")
    ]
    image = inputs[1]["installation"]
    need(image != published("current-sessions.json")["installation"])
    repeated = measured(*inputs, repair=True)
    exact(repeated, confirmed)
    previous = published("current-journeys.json")
    history = published("repair-journeys.json")
    timeline = multistep(history, image, repair=True)
    exact(previous["rows"], history["rows"])
    observed = published("repair-unseen.json")
    controls = published("repair-paired.json")
    check = fresh(observed, controls, image, repair=True)
    exact(controls["rows"], published("current-paired.json")["rows"])
    old = published("current-unseen.json")
    changed = reach.compare(old["rows"], observed["rows"])
    unused = published("remaining-unseen.json")
    external = fresh(
        unused, published("remaining-paired.json"), image, repair=True, cohort=remaining
    )
    overlap = {}
    for value, key in [(1, "seen_file"), (0, "new_file")]:
        cases = [
            r
            for r, seen in zip(unused["rows"]["original"], remaining.FAMILIAR, strict=True)
            if seen == value
        ]
        overlap[key] = dict(n=len(cases), states=reach.steps(cases))
    return dict(
        scripted_match=True,
        history=timeline,
        historical_gate=reach.history_gate(timeline),
        development=dict(extra_independent_issues=0, prior=changed, verification=check),
        last_questions=dict(files=overlap, verification=external),
        default_changed=False,
    )


def report(mode):
    need(mode in ("review", "plan"))
    exact(signature(), STAMP, "CHANGED")
    check_versions()
    original, plan = guard()
    findings = measured(
        *(
            published(name)
            for name in ("reports.json", "sessions.json", "factors.json", "release.json")
        )
    )
    confirmed = measured(
        *(
            published("final-" + name)
            for name in ("reports.json", "sessions.json", "factors.json", "release.json")
        ),
        confirmation=True,
    )
    exact(confirmed, findings)
    first = published("locations.json")
    blind = unseen(first, published("upstream.json"))
    diagnostic = published("events.json")
    exact(diagnostic["original"], EVIDENCE["upstream.json"])
    exact(diagnostic["version"], outcomes.identity())
    exact([r["n"] for r in diagnostic["rows"]], outcomes.STUDY)
    repeated = transport(first, published("recheck.json"))
    known = published("headings.json")
    exact([known["development"], known["clients"]], [True, 0])
    exact(known["results"], headings.summarize(known["rows"]))
    trajectory = multistep(
        published("journeys.json"), published("final-sessions.json")["installation"]
    )
    cohort = fresh(
        published("unseen.json"),
        published("paired.json"),
        published("final-reports.json")["evidence"]["installation"],
    )
    latest = comparison(confirmed, trajectory, cohort)
    final = post_opening(confirmed)
    packaging = routing.reconstructed(
        published("repair-factors.json"),
        published("repair-release.json"),
        published("routing.json"),
    )
    result = dict(
        status="HOLD",
        authorized=False,
        model_requests=0,
        account_queries=0,
        paid_usd=0,
        evidence=STAMP,
        old_review=original["evidence"],
        previous=original["previous"],
        cumulative_cap=plan["cumulative_cap"],
        now_reconciled=False,
        scripted=findings,
        confirmation_matches=True,
        stronger_baseline=packaging,
        manifest_conditions=contribution.conditions(packaging["manifest"]["final"]),
        manifest_sensitivity=contribution.sensitivity(packaging["manifest"]["final"]),
        blind=blind,
        transport=repeated,
        ranking_development=known["results"],
        ranking_controls=ablation.review(published("ablation.json")),
        reproduction_cues=cue_study.review(published("cue_study.json")),
        isolated_upstream_checks=labels.reviewed(published("labels.json")),
        supplemental_events=diagnostic["rows"],
        disjoint=cohort,
        correction=latest,
        after_opening=final,
        trajectories=trajectory,
        outstanding=[
            *original["required_before_any_paid_calibration"],
            "SEPARATE_ISOLATED_FOUR_ARM_PRODUCTION_CLIENT",
            "EXTERNAL_REVIEW_OF_BOTH_RETRIEVAL_SCOPES",
            "UNSEEN_CROSS_SESSION_ACCEPTANCE_AND_RECOVERY",
        ],
        formal=original["required_before_formal"],
    )
    exact(signature(), STAMP, "CHANGED_DURING_REVIEW")
    return result if mode == "review" else plan


def main():
    try:
        disconnected()
        (mode,) = sys.argv[1:]
        response = report(mode)
    except Exception:
        print('{"status":"INVALID","authorized":false}')
        return 1
    print(raw(response).decode())
    return 2 if mode == "review" else 0


if __name__ == "__main__":
    raise SystemExit(main())
