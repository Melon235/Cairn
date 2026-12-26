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
