"""Recompute the public CSV summaries. These checks have no access to experiment state."""

import csv
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from statistics import median

from evaluation.development.flash.construction.trial import ledger
from tests.integration.p16_stress import CUTS, LOSSES

CLOUD = Path(__file__).resolve().parents[2] / "cloud" / "codex"


def rows(name, header):
    with (CLOUD / "p17" / name).open(newline="", encoding="utf-8") as stream:
        parsed = csv.reader(stream, strict=True)
        assert next(parsed) == header.split(",")
        return list(parsed)


def test_import_samples_and_published_medians():
    pairs = defaultdict(dict)
    for dataset, phase, run, *numbers in rows(
        "timings.csv",
        "dataset,phase,round,original_import_ms,original_query_ms,"
        "candidate_import_ms,candidate_query_ms",
    ):
        group = pairs[dataset, phase]
        assert run not in group and len(numbers) == 4
        group[run] = tuple(map(Decimal, numbers))
        assert all(ms.is_finite() and ms > 0 for ms in group[run])
    phases = ("cold", "repeat", "edit", "branch", "return")
    assert set(pairs) == {
        (name, phase)
        for name in ("Cairn-prototype", "Cairn", "Yard")
        for phase in (phases[:2] if name == "Yard" else phases)
    }
    table = (CLOUD / "Cloud-09.md").read_text(encoding="utf-8").splitlines()
    for (name, phase), group in pairs.items():
        assert set(group) == {"1", "2", "3", "4", "5"}
        if name == "Cairn-prototype":
            continue
        before, _, after, _ = zip(*group.values(), strict=True)
        saved = 100 * (1 - median(after) / median(before))
        if phase == "repeat":
            assert saved >= 30
        if phase == "cold":
            assert saved >= -10
        # Add each query to its own import before taking the median.
        expected = [
            *(f"{median(col):.1f} ({min(col):.1f}–{max(col):.1f})" for col in (before, after)),
            f"{saved:.1f}%",
            *(f"{median(sum(row[i : i + 2]) for row in group.values()):.1f}" for i in (0, 2)),
        ]
        suffix = " | " + " | ".join(expected) + " |"
        assert sum(line.endswith(suffix) for line in table) == 1


def test_rehearsal_pairs_and_worst_case_authorizations():
    published = rows(
        "stress.csv",
        "position,attempt,event,cumulative_simulated_nusd,"
        "p16_cumulative_seconds,p17_cumulative_seconds",
    )
    assert len(published) == ledger.STARTS == 78
    cuts = {p: kind for kind, slots in CUTS.items() for p in slots}
    # Position 72 loses its first send, then exits after closing the retry.
    assert len(cuts) == 20 and cuts.keys() & LOSSES == {72} and cuts[72] == "closed"
    attempts = Counter()
    done = extras = spent = peak = arrivals = 0
    retry = False
    times = (Decimal(0), Decimal(0))
    for attempt, (p, a, event, total, *seconds) in enumerate(published, 1):
        pos = done + 1
        assert (p, a) == (str(pos), str(attempt))
        ledger.check_position(done, attempt, extras, retry, spent)
        attempts[ledger.SCHEDULE[done]["arm"]] += 1
        lost = pos in LOSSES and not retry
        assert event == ("loss" if lost else cuts.get(pos, "normal"))
        # The loopback fixture sends 100+n input and 5 output tokens per metered reply.
        for n in range(1, 2 if lost else 6):
            peak = max(peak, spent + ledger.CAP)
            assert peak <= ledger.LIMIT
            spent += (
                ledger.CAP
                if lost
                else ledger.price(dict(input_tokens=100 + n, output_tokens=5))
            )
            arrivals += 1
        assert total == str(spent)
        current = tuple(map(Decimal, seconds))
        assert len(current) == 2
        assert all(b.is_finite() and b > a for a, b in zip(times, current, strict=True))
        times = current
        done += int(not lost)
        extras += int(retry)
        retry = lost
    assert attempts == {"N": 26, "G": 26, "B": 26}
    assert (done, extras, retry, arrivals) == (72, 6, False, 366)
    assert (spent, peak) == (4_731_876_000, 5_518_270_500)


def test_wheel_controls_and_rebuilds():
    records = rows(
        "tasks/wheels.csv",
        "project,variant,wheel_sha256,build_environment_ms,acceptance_environment_ms,"
        "version_ms,upstream_passed,new_cases_passed,new_cases_failed,reference,"
        "missing_entry,broken_upgrade",
    )
    faults = {
        "baseline": 6,
        "patched": 0,
        "paths-only": 2,
        "empty-only": 4,
        "missing-paths-write": 2,
        "missing-paths-read": 4,
        "missing-empty-get": 2,
        "missing-empty-comment": 1,
    }
    assert len(records) == 11
    digests = defaultdict(set)
    for (
        project,
        variant,
        wheel,
        build,
        accept,
        version,
        upstream,
        passed,
        failed,
        *orders,
    ) in records:
        assert len(wheel) == 64 and bytes.fromhex(wheel).hex() == wheel
        assert int(build) > 0 and 0 < int(version) < int(accept)
        digests[project].add(wheel)
        if project == "python-dotenv":
            assert int(upstream) == 219 and orders == ["", "", ""]
            assert int(passed) + int(failed) == 8 and int(failed) == faults.pop(variant)
        else:
            assert project == "sqlite-utils" and int(upstream) == 1011
            assert passed == failed == "" and orders == ["PASS", "ENTRY", "MIGRATION"]
    assert not faults and len(digests["python-dotenv"]) == 8
    assert {r[1] for r in records if r[0] == "sqlite-utils"} == {
        "clean-1",
        "clean-2",
        "clean-3",
    }
    assert len(digests["sqlite-utils"]) == 1


def test_retrieval_diagnostics_do_not_pool_development_and_transfer():
    scores = rows(
        "tasks/search.csv",
        "cohort,project,question,input,target_count,target_1_rank,target_2_rank,sources_shown",
    )
    assert len(scores) == len({tuple(row[:4]) for row in scores}) == 56
    by_project = Counter()
    hits = Counter()
    totals = Counter()
    for cohort, project, question, mode, n, first, second, displayed in scores:
        ranks = [int(x) for x in (first, second) if x]
        assert len(ranks) == int(n) == (2 if cohort == "development" else 1)
        assert all(0 <= rank <= int(displayed) for rank in ranks)
        found = sum(1 for rank in ranks if rank)
        hits[cohort, mode] += found
        totals[cohort, mode] += len(ranks)
        if cohort == "transfer" and mode == "terms":
            assert question in {"1", "2", "3", "4"}
            by_project[project] += found
    assert by_project == {"dotenv": 2, "sqlite": 2, "cairn": 2}
    assert {key: (hits[key], total) for key, total in totals.items()} == {
        ("development", "raw"): (0, 10),
        ("development", "terms"): (10, 10),
        ("development", "cli"): (7, 10),
        ("development", "combined"): (10, 10),
        ("transfer", "raw"): (0, 12),
        ("transfer", "terms"): (6, 12),
        ("transfer", "symbol"): (12, 12),
    }


def test_two_orderings_of_cold_probes_use_the_same_budget():
    from cloud.codex.p17.tasks.variant import AFTER, BEFORE

    published = rows(
        "tasks/interface.csv",
        "build,version,worker_sha256_prefix,repetition,inventory,inventory_ms,"
        "fixture,fixture_ms,within_3000ms",
    )
    assert len(published) == 20
    passed = Counter()
    first = defaultdict(list)
    total = defaultdict(list)
    for index, (build, version, prefix, rep, inventory, ms, fixture, elapsed, ok) in enumerate(
        published
    ):
        assert int(build) == 1 + index // 5 and int(rep) == 1 + index % 5
        assert version == ("stock" if int(build) in (1, 4) else "candidate")
        assert prefix == (BEFORE if version == "stock" else AFTER)[:12]
        assert inventory == "OBSERVED" and fixture in ("OBSERVED", "TIMEOUT")
        assert 0 < int(ms) <= 3000 and int(elapsed) > 0
        duration = int(ms) + int(elapsed)
        assert int(ok) == int(fixture == "OBSERVED" and duration <= 3000)
        passed[version] += int(ok)
        first[version].append(int(ms))
        total[version].append(duration)
    assert passed == {"stock": 4, "candidate": 10}
    assert median(first["stock"]) == 2717.5 and median(first["candidate"]) == 1622
    assert median(total["candidate"]) == 2023 and max(total["candidate"]) == 2167
