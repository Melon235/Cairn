"""Public calculations only. No route to an account, approval or interrupted trial."""

import json
import sys

import pytest

from cloud.codex.p20.p21 import costs
from cloud.codex.p21 import core
from cloud.codex.p22 import proposal, review


def test_pair_proposal_neither_an_extension_nor_an_authorization():
    plan = proposal.plan()
    assert plan["status"] == "PROPOSAL_ONLY"
    assert (
        plan["authorized"]
        is plan["prior_slots_reused"]
        is plan["current_costs_reconciled"]
        is False
    )
    assert plan["limits"]["retries"] == plan["approved_tasks"] == plan["automatic_retries"] == 0
    assert plan["account_queries"] == plan["model_requests"] == 0 and plan["must_reprice"]
    assert plan["model"] == "deepseek-flash" and plan["thinking"] == "disabled"
    initial = plan["initial"]
    assert len(initial) == 8 and len(plan["paired"]) == 64
    assert [v["arm"] for v in initial[:4]] == [v["arm"] for v in reversed(initial[4:])]
    assert len({(v["arm"], v["example"]) for v in initial}) == 8
    for step in range(1, 5):
        for project in range(1, 5):
            sequence = [
                c["arm"]
                for c in plan["paired"]
                if c["project"] == project and c["step"] == step
            ]
            assert sorted(sequence) == list("BGNV")


def test_cost_table_applies_the_reserve_and_original_ceiling():
    output = proposal.plan()
    examples = output["examples"]
    assert output["request_reservation"] == "0.786432000"
    assert output["cumulative_cap"] == "10.000000000"
    assert output["calibration_subcap"] == "1.250000000"
    assert [x["calibration"] for x in examples] == [
        "0.044070850",
        "0.235770292",
        "0.471540584",
        "1.178851460",
    ]
    assert [x["combined"] for x in examples] == [
        "0.396637648",
        "2.121932628",
        "4.243865255",
        "10.609663136",
    ]
    assert [x["warm_example_room"] for x in examples] == [True, True, False, False]
    assert [x["combined_example_room"] for x in examples] == [True, True, True, False]
    for history in (None, 0, costs.PEAK_OBSERVED - 1):
        assert not costs.fits(history, 0, 0, costs.LIMIT)
    for outstanding in (None, costs.LIMIT, False):
        assert not costs.fits(costs.PEAK_OBSERVED, 0, outstanding, costs.LIMIT)


def audited():
    return [
        review.published(name)
        for name in ("reports.json", "sessions.json", "factors.json", "release.json")
    ]


def test_rebuild_synopsis_and_all_denominators():
    result = review.measured(*audited())
    assert result["regression"] == 180 and result["guards"] == 24
    assert result["installed_checks"] == 1804 and result["controls"]["faults_detected"] == 10
    assert result["installed"] == {
        arm: dict(hits=n, n=8) for arm, n in zip("NGVB", [2, 3, 4, 6], strict=True)
    }
    assert result["effects"]["memory_sum"] == dict(numerator=3, denominator=16)
    assert result["effects"]["verification_sum"] == dict(numerator=5, denominator=16)
    assert result["effects"]["interaction"] == dict(numerator=1, denominator=8)
    assert result["local_only"] == 9


@pytest.mark.parametrize(
    "fault", ["table", "guard", "edit", "cell", "pair", "incoming", "accept", "error"]
)
def test_any_inconsistent_count_is_a_refusal(fault):
    a, b, c, d = audited()
    if fault == "table":
        a["table"] = "a" * 64
    elif fault == "guard":
        b["guards"] = 0
    elif fault == "edit":
        c["rows"][0]["edited"] = 1
    elif fault == "cell":
        c["rows"].pop()
    elif fault == "pair":
        d["rows"][0]["arm"] = "B"
    elif fault == "incoming":
        d["incoming"] = "0" * 64
    elif fault == "accept":
        d["rows"][0]["accepted"] ^= 1
    else:
        d["controls"]["entry"]["accepted"] = 1
    with pytest.raises((core.Stop, ValueError)):
        review.measured(a, b, c, d)


@pytest.mark.parametrize(
    "option", ["authorize", "resume", "release", "signed", "send", "", "Launch", "38"]
)
def test_review_can_never_accept_a_grant(monkeypatch, capsys, option):
    monkeypatch.setattr(sys, "argv", ["review", option])
    monkeypatch.setattr(review, "disconnected", lambda: None)
    assert review.main() == 1
    assert json.loads(capsys.readouterr().out) == {"status": "INVALID", "authorized": False}


def test_input_integrity_precedes_calculation(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["review", "plan"])
    monkeypatch.setattr(review, "disconnected", lambda: None)
    monkeypatch.setattr(review, "signature", lambda: "not the seal")
    assert review.main() == 1
    assert json.loads(capsys.readouterr().out) == {"status": "INVALID", "authorized": False}


def test_actions_are_joined_to_the_grade_on_all_keys():
    data = review.measured(*audited())
    assert data["joined"] == {
        "edited_after_open": dict(n=8, target=8, accepted=6),
        "changed_target_with_other_switch_fixed": dict(n=4, target=4, accepted=3),
        "corrected_after_failed_check": dict(n=8, target=5, accepted=5),
        "verified": dict(n=16, target=10, accepted=10),
    }
    stats = data["sensitivity"]
    assert [
        stats[k]["positive"] for k in ("memory_sum", "verification_sum", "interaction")
    ] == [2, 3, 1]
    assert stats["interaction"]["low"] == 0
    assert (stats["verification_sum"]["low"], stats["verification_sum"]["high"]) == (3, 5)


@pytest.mark.parametrize(
    "fault", ["group", "material", "compared", "local", "effect", "partial"]
)
def test_no_unpaired_effect_estimate(fault):
    _, _, c, d = audited()
    stats = d["results"]["differences"]["accepted"]
    if fault == "group":
        d["rows"][0]["arm"] = "V"
    if fault == "material":
        c["rows"][0]["material"] = "d" * 64
    if fault == "compared":
        c["rows"][0]["shown"] = 1
    if fault == "local":
        d["rows"][0]["local"] ^= 1
    if fault == "effect":
        stats["paired"][2]["interaction"] = 1
    if fault == "partial":
        stats["complete"] = False
    with pytest.raises(core.Stop):
        review.contribution.joined(c["rows"], d["rows"])
        review.contribution.sensitivity(stats)


@pytest.mark.parametrize("fault", ["code", "grade", "report", "control", "label", "order"])
def test_first_blind_cohort_is_independent_of_development_replay(fault):
    first = review.published("locations.json")
    group = review.published("upstream.json")
    if fault == "code":
        first["seal"]["code"] = "a" * 64
    elif fault == "grade":
        group["locations"] = "0" * 64
    elif fault == "report":
        first["results"]["replacement_retest"] = True
    elif fault == "control":
        group["rows"][0]["old_control_pass"] = 0
    elif fault == "label":
        group["rows"][0]["outcome"] = "VERIFIED"
    else:
        first["rows"].reverse()
    with pytest.raises((ValueError, core.Stop)):
        review.unseen(first, group)


def test_original_inconclusive_results_are_retained_as_such():
    first = review.published("locations.json")
    group = review.published("upstream.json")
    observed = review.unseen(first, group)
    assert observed["status"] == dict(OK=13, CLIENT=17)
    assert not observed["replacement_retest"] and not observed["default_changed"]
    assert observed["upstream"]["outcomes"] == dict(
        VERIFIED=10, INCOMPLETE=1, NO_REPRODUCTION=1
    )
    observations = review.published("events.json")
    assert observations["original"] == core.digest(group)
    one, three = observations["rows"]
    assert one["old"]["counts"][0] == dict(addError=2, startTest=1, stopTest=1)
    assert three["old"]["events"] == three["old"]["singles"] == ["ERROR", "PASS"]
    assert three["fixed"]["singles"] == ["PASS", "PASS"]


@pytest.mark.parametrize(
    "fault", ["previous", "code", "grade", "audit", "measure", "line", "missing"]
)
def test_repeat_cannot_substitute_for_or_change_the_first_result(fault):
    first = review.published("locations.json")
    repeated = review.published("recheck.json")
    if fault == "previous":
        repeated["previous"] = "a" * 64
    elif fault == "code":
        repeated["seal"]["code"] = first["seal"]["code"]
    elif fault == "grade":
        repeated["grader"] = "b" * 64
    elif fault == "audit":
        repeated["audit"] = "c" * 64
    elif fault == "measure":
        repeated["comparison"]["restored"] = -1
    elif fault == "line":
        repeated["transforms"][0] = "UNVERIFIED"
    else:
        repeated["rows"].pop()
    with pytest.raises(core.Stop):
        review.transport(first, repeated)


def confirmation():
    return [
        review.published("final-" + k + ".json")
        for k in ("reports", "sessions", "factors", "release")
    ]


def test_reinstallation_is_a_repeat_not_an_additional_block():
    original = review.measured(*audited())
    assert original == review.measured(*confirmation(), confirmation=True)
    first = review.published("locations.json")
    repeated = review.transport(first, review.published("recheck.json"))
    assert repeated["development"]
    assert first["results"]["status"]["CLIENT"] == 17
    assert (
        repeated["transitions"].get("restored", 0)
        + repeated["transitions"].get("still_unavailable", 0)
        == 17
    )


@pytest.mark.parametrize(
    "fault",
    ["version", "image", "count", "grader", "order", "omission", "opened", "control", "link"],
)
def test_a_new_holdout_requires_its_own_installation_and_every_row(fault):
    data = review.published("unseen.json")
    pairs = review.published("paired.json")
    image = review.published("final-reports.json")["evidence"]["installation"]
    if fault == "version":
        data["seal"]["version"] = "f" * 64
    elif fault == "image":
        image = None
    elif fault == "count":
        data["seal"]["count"] = 16
    elif fault == "grader":
        data["grader"] = "f" * 64
    elif fault == "order":
        data["rows"]["original"].reverse()
    elif fault == "omission":
        data["rows"]["missing"].pop()
    elif fault == "opened":
        data["results"]["actual_opens"] += 1
    elif fault == "control":
        pairs["rows"][0]["controls"] += 1
    else:
        pairs["locations"] = core.digest(review.published("locations.json"))
    with pytest.raises(core.Stop):
        review.fresh(data, pairs, image)


def test_controls_do_not_inflate_new_original_cases():
    image = review.published("final-reports.json")["evidence"]["installation"]
    data = review.fresh(review.published("unseen.json"), review.published("paired.json"), image)
    assert not data["default_changed"]
    received = data["navigation"]
    assert received["sessions"] == 48
    assert [v["counts"]["candidate"]["n"] for v in received["ranges"].values()] == [3, 13]
    assert received["probes"]["paired"] <= 16
    assert received["probes"]["missing"] <= 16


@pytest.mark.parametrize(
    "failure", ["guards", "installation", "version", "signatures", "results", "pair"]
)
def test_four_step_replay_requires_all_three_previous_deliveries(failure):
    evidence = review.published("journeys.json")
    installed = review.published("final-sessions.json")["installation"]
    observed = review.multistep(evidence, installed)
    assert (
        sum(
            sum(v for key, v in counts.items() if key != "requests")
            for counts in observed["groups"].values()
        )
        == 28
    )
    if failure == "results":
        evidence["results"]["helped"] += 1
    elif failure == "pair":
        evidence["rows"][-1]["cold"] = None
    else:
        evidence[failure] = None
    with pytest.raises(core.Stop):
        review.multistep(evidence, installed)


def test_lower_rank_is_not_an_observed_open_or_a_missing_target():
    def case(rank, n):
        return dict(
            status="OK",
            within=1,
            candidate=dict(rank=rank, count=n),
            detail=int(bool(n)),
            opened=int(bool(n)),
        )

    rows = [
        case(1, 2),
        case(2, 2),
        case(0, 1),
        case(0, 0),
        dict(case(0, 1), within=0),
        dict(status="INFRA"),
    ]
    assert review.reach.steps(rows) == dict(
        opened_target=1, lower_rank=1, wrong_only=1, empty=1, outside=1, technical=1
    )
    rows[0]["opened"] = 0
    with pytest.raises(core.Stop):
        review.reach.steps(rows)


def test_do_not_count_unavailable_interference_as_lost_rank():
    def case(rank):
        return dict(status="OK", candidate=dict(rank=rank))

    rows = [
        (case(1), case(2)),
        (case(2), case(0)),
        (case(0), case(1)),
        (case(1), dict(status="CLIENT")),
    ]
    assert review.reach.interference(rows, "candidate") == dict(
        complete=3, unknown=1, ranks={"1": dict(lost=1, gained=1), "5": dict(lost=1, gained=1)}
    )


def test_second_comparison_still_checks_all_other_views():
    from test_p22_unseen import table

    a = table()
    second = table()
    result = review.reach.compare(a, second)
    assert result["eligible"]
    assert result["groups"]["django"]["complete"] == 3
    assert result["groups"]["packages"]["complete"] == 13
    second["original"][0]["guided"]["bytes"] += 1
    with pytest.raises(core.Stop, match="INCONSISTENT_CONTROL"):
        review.reach.compare(a, second)


def test_one_lost_location_blocks_replacement_and_cannot_be_averaged_away():
    from test_p22_unseen import table

    a = table()
    second = table()
    for trial in ("original", "example"):
        second[trial][0]["candidate"].update(rank=0, other=62)
    result = review.reach.compare(a, second)
    assert not result["eligible"] and result["groups"]["packages"]["eligible"]
    group = result["groups"]["django"]
    assert not group["eligible"] and group["wrong_only_change"] == 1
    assert group["ranks"]["1"] == dict(lost=1, gained=0)
    assert review.reach.explain(second)["states"]["wrong_only"] == 1


def test_one_failed_scenario_is_not_a_new_passing_blind_trial():
    from test_p22_unseen import table

    a = table()
    second = table()
    second["example"][-1]["stable"] = 0
    result = review.reach.compare(a, second)
    assert not result["eligible"] and all(r["eligible"] for r in result["groups"].values())
    assert review.reach.explain(second)["confirmed_first_reads"] == 16


@pytest.mark.parametrize("position", ["guards", "first", "modalities"])
def test_history_gate_requires_abstention_and_the_right_route(position):
    from test_p22_journeys import example

    data = review.journeys.summary(example())
    assert review.reach.history_gate(data)
    if position == "guards":
        data["inappropriate"] = 1
    if position == "first":
        data["groups"]["receipt"]["misled"] = 1
    if position == "modalities":
        data["receipt_routes"] = 4
    assert not review.reach.history_gate(data)


def test_registered_revisions_are_distinct_and_pinned():
    for name in review.VERSION:
        assert review.identity(name, False) != review.identity(name, True)
        assert len(review.identity(name, True)) == 64
    review.check_versions()


def test_reader_proof_history_and_comparison_are_bound_together():
    old = review.measured(*confirmation(), confirmation=True)
    image = review.published("final-sessions.json")["installation"]
    a = review.fresh(review.published("unseen.json"), review.published("paired.json"), image)
    h = review.multistep(review.published("journeys.json"), image)
    assert h["groups"]["receipt"]["misled"] == 1
    result = review.comparison(old, h, a)
    assert result["extra_independent_issues"] == 0 and result["scripted_match"]
    assert result["previous_transition_errors"] == 1
    assert not result["replay"]["default_changed"]


@pytest.mark.parametrize("defect", ["duplicate", "missing", "position", "drift", "boolean"])
def test_heading_ablation_checks_the_original_30_and_the_full_denominator(defect):
    rows = [
        dict(n=r["n"], T=r["candidate"]["rank"], I=0, F=0, J=0)
        for r in review.published("recheck.json")["rows"]
    ]
    result = review.headings.summarize(rows)
    assert [result[k]["T"]["1"]["hits"] for k in ("django", "packages")] == [5, 8]
    assert [result[k]["I"]["3"]["lost"] for k in ("django", "packages")] == [10, 11]
    if defect == "missing":
        rows.pop()
    elif defect == "duplicate":
        rows[-1] = rows[0]
    elif defect == "boolean":
        rows[0]["F"] = False
    elif defect == "drift":
        rows[4]["T"] = (rows[4]["T"] + 1) % 4
    else:
        rows[12]["I"] = 4
    with pytest.raises(core.Stop):
        review.headings.summarize(rows)


def test_all_local_greens_and_hidden_faults_are_accounted_for():
    _, _, c, d = audited()

    def recompute():
        return review.contribution.layers(c["rows"], d["rows"], d["controls"])

    info = recompute()
    table = info["by_arm"]
    assert [table[k]["local_not_accepted"] for k in "NGVB"] == [2, 1, 4, 2]
    assert sum(r["verified_not_accepted"] for r in table.values()) == 6
    assert sum(r["wrong_module_among_them"] for r in table.values()) == 9
    assert info["missed_by_both"] == 8
    assert {k: v for k, v in info["unique"].items() if v} == dict(
        idempotency=["conflict"], recovery=["recovery"]
    )
    d["controls"]["conflict"]["failed"] = {}
    with pytest.raises(core.Stop):
        recompute()


@pytest.mark.parametrize(
    "fault", ["sample", "image", "count", "version", "grade", "positions", "pair"]
)
def test_final_published_evidence_must_belong_to_that_cohort(fault):
    a, b = [review.published("remaining-" + p + ".json") for p in ("unseen", "paired")]
    image = review.published("repair-sessions.json")["installation"]
    assessed = review.fresh(a, b, image, repair=True, cohort=review.remaining)
    assert assessed["navigation"]["sessions"] == 30
    assert not assessed["default_changed"]
    if fault == "sample":
        a["seal"]["sample"] = review.sample.PLAN
    if fault == "image":
        image = review.published("current-sessions.json")["installation"]
    if fault == "count":
        a["seal"]["count"] = 48
    if fault == "version":
        a["seal"]["version"] = review.SECOND["unseen"]
    if fault == "grade":
        a["grader"] = review.SECOND["paired"]
    if fault == "positions":
        a["rows"]["missing"].pop()
    if fault == "pair":
        b = review.published("repair-paired.json")
    with pytest.raises(core.Stop):
        review.fresh(a, b, image, repair=True, cohort=review.remaining)


@pytest.mark.parametrize(
    "fault",
    ["other_install", "order", "inputs", "invented_count", "local", "archive", "signature"],
)
def test_final_published_routing_has_no_extra_client_or_block(fault):
    a, b = [review.published("repair-" + p + ".json") for p in ("factors", "release")]
    r = review.published("routing.json")
    out = review.routing.reconstructed(a, b, r)
    assert out["post_hoc"] and out["extra_clients"] == out["extra_independent_blocks"] == 0
    assert out["original"]["drafts"] == out["manifest"]["drafts"] == 40
    assert out["original"]["final"] == b["results"]["differences"]["accepted"]
    if fault == "other_install":
        a = review.published("current-factors.json")
    if fault == "order":
        r["rows"].reverse()
    if fault == "inputs":
        r["incoming"].reverse()
    if fault == "invented_count":
        r["results"]["extra_independent_blocks"] = 1
    if fault == "local":
        r["rows"][0]["manifest"][0]["local"] ^= 1
    if fault == "archive":
        r["chain"] = "absent"
    if fault == "signature":
        r["code"] = "0" * 64
    with pytest.raises(core.Stop):
        review.routing.reconstructed(a, b, r)


def test_final_published_results_still_refuse_all_paid_work():
    # The public computation has no network or account operations, even when
    # historical private snapshots or release credentials are unavailable.
    report = review.report("review")
    assert report["status"] == "HOLD" and not report["authorized"]
    assert report["previous"]["original_pending"] == 38 and not report["previous"]["retry"]
    assert report["model_requests"] == report["account_queries"] == report["paid_usd"] == 0
    assert not report["now_reconciled"] and report["outstanding"]
    newer = report["after_opening"]
    assert not newer["default_changed"]
    assert newer["development"]["extra_independent_issues"] == 0
    groups = newer["last_questions"]["files"]
    assert [groups[key]["n"] for key in ("seen_file", "new_file")] == [9, 1]
    assert sum(groups["new_file"]["states"].values()) == 1
    assert sum(groups["seen_file"]["states"].values()) == 9


@pytest.mark.parametrize("unobserved", [0, 1, 4])
def test_bounds_are_for_missing_evidence_only(unobserved):
    counts = {
        "candidate": dict(n=6, complete=6 - unobserved, technical=unobserved, first=1, top5=2),
        "guided": dict(n=6, complete=6 - unobserved, technical=unobserved, first=2, top5=2),
    }
    measured = review.reach.uncertainty(dict(public=dict(counts=counts)))["public"]
    assert measured["assigned"] == 6 and measured["measured"] == 6 - unobserved
    assert measured["first"] == dict(
        possible_hits=[1, 1 + unobserved],
        possible_net_over_guided=[-1 - unobserved, -1 + unobserved],
    )
    assert measured["top5"]["possible_net_over_guided"] == [-unobserved, unobserved]
    counts["guided"]["complete"] += 1
    with pytest.raises(core.Stop):
        review.reach.uncertainty(dict(public=dict(counts=counts)))


def test_differences_are_paired_before_conditioning_on_directory_and_primary():
    from cloud.codex.p22 import contribution

    scores = review.published("release.json")["results"]["differences"]["accepted"]
    cells = contribution.conditions(scores)
    assert [cell["blocks"] for cell in cells] == [[1, 2], [3, 4], [5, 6], [7, 8]]
    for name, values in {
        "memory_sum": [0, 0, 0, 3],
        "verification_sum": [2, 0, 2, 1],
        "interaction": [0, 0, 0, 1],
    }.items():
        for cell, numerator in zip(cells, values, strict=True):
            assert cell["effects"][name] == {
                "numerator": numerator,
                "denominator": 2 if name == "interaction" else 4,
            }


@pytest.mark.parametrize("defect", ["complete", "missing", "changed", "totals"])
def test_subgroup_cannot_hide_an_incomplete_pair_or_misreported_effect(defect):
    from cloud.codex.p22 import contribution

    scores = review.published("release.json")["results"]["differences"]["accepted"]
    if defect == "complete":
        scores["complete"] = False
    if defect == "missing":
        scores["paired"].pop()
    if defect == "changed":
        scores["paired"][2]["G_N"] = 1
    if defect == "totals":
        scores["effects"]["memory_sum"]["numerator"] = 2
    with pytest.raises((ValueError, core.Stop)):
        contribution.conditions(scores)


@pytest.mark.parametrize(
    "change", ["row", "side", "status", "group", "test", "revision", "seal", "totals"]
)
def test_final_published_engineering_labels_preserve_each_group_and_each_single(change):
    data = review.published("labels.json")
    measured = review.labels.reviewed(data)
    cases = [measured[tag]["totals"] for tag in ("E", "G", "M")]
    assert [v["runs"] for v in cases] == [78, 24, 28]
    assert sum(v["controls"] for v in cases) == 76
    assert sum(v["agreements"] for v in cases) == 130
    assert sum(v["accepted"] for v in cases) == 128
    assert [v["qualifies"] for v in cases] == [10, 3, 4]
    if change == "row":
        data["rows"].pop(1)
    elif change == "side":
        data["rows"][0]["singles"]["old"].pop()
    elif change == "status":
        data["rows"][0]["singles"]["old"][0]["verdict"]["events"] = ["FAIL"]
    elif change == "group":
        data["rows"][-1]["pair"]["fixed"]["tests"] = "a" * 64
    elif change == "test":
        # Even a count that would not change a passing verdict is bound to this observation.
        data["rows"][-1]["singles"]["fixed"][0]["counts"][0]["subSuccess"] = 287
    elif change == "revision":
        data["version"] = "b" * 64
    elif change == "seal":
        data["seal"] = "0" * 64
    else:
        data["results"]["E"]["totals"]["qualifies"] = 12
    with pytest.raises(ValueError):
        review.labels.reviewed(data)


def test_final_published_manifest_and_weak_baseline_have_distinct_mechanisms():
    data = review.published("routing.json")["results"]
    scores = data["manifest"]["final"]
    assert scores["effects"]["memory_sum"] == {"numerator": 0, "denominator": 16}
    assert scores["effects"]["verification_sum"] == {"numerator": 8, "denominator": 16}
    assert all(row["memory_sum"] == row["interaction"] == 0 for row in scores["paired"])
    cells = review.contribution.conditions(scores)
    assert len(cells) == 4
    assert all(
        c["effects"]["verification_sum"] == {"numerator": 2, "denominator": 4} for c in cells
    )
    assert data["original"]["verified_without_acceptance"] == 6
    assert data["manifest"]["verified_without_acceptance"] == 0
    assert sum(c["gained"] for c in data["changes"].values()) == 9
    assert sum(c["lost"] for c in data["changes"].values()) == 0


@pytest.mark.parametrize(
    "module,artifact", [("ablation", "ablation.json"), ("cue_study", "cue_study.json")]
)
@pytest.mark.parametrize("mutation", ["inference", "clients", "subjects", "version", "derived"])
def test_final_published_development_projections_stay_separate(module, artifact, mutation):
    data = review.published(artifact)
    check = getattr(review, module).review
    assert check(data) == data["results"]
    if mutation == "inference":
        data["development"] = False
    elif mutation == "clients":
        data["clients"] = 1
    elif mutation == "subjects":
        data["rows"].pop()
    elif mutation == "version":
        data["version"] = "a" * 64
    elif mutation == "derived":
        data["results"] = {}
    with pytest.raises(core.Stop):
        check(data)
