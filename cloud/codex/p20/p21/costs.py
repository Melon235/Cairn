"""Read-only estimates at the reviewed peak tariff, in billionths of a US dollar."""

import json
from dataclasses import dataclass
from pathlib import Path

from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.pilot import billing

USD = billing.USD
RESERVE = ledger.CAP
LIMIT = ledger.LIMIT
SETTLED = 37
POSITIONS = 72
CALIBRATION = 6
RETRIES = 6
# Published rows of Cloud-04, with a single closed case in round three.
ROUNDS = (
    (18, 154, 94626, 689536, 29962),
    (18, 262, 153596, 2057728, 54626),
    (1, 24, 14138, 268416, 4600),
)
CLOSED = (262360, 3015680, 89188)
OPEN = (8236, 64128, 2692)
LAST = 609204
PEAK = (300, 6, 1200)


def valid(n):
    return type(n) is int and n >= 0


def require(ok):
    if not ok:
        raise ValueError("Cost assumptions changed")


def tariff():
    require(
        len(ledger.SCHEDULE) == POSITIONS
        and ledger.RETRIES == RETRIES
        and ledger.STARTS == POSITIONS + RETRIES
        and LIMIT == 10 * USD == 10_000_000_000
        and RESERVE == 786_432_000 == 300 * 1_048_576 + 1200 * 393_216
    )
    trial = json.loads(Path(ledger.__file__).with_name("protocol.json").read_bytes())
    require(billing.MAX_INPUT == 1_048_576 and billing.MAX_OUTPUT == 2048)
    require(
        trial["provider"] == "deepseek-official"
        and trial["model"] == "deepseek-flash"
        and trial["thinking"] == "disabled"
        and trial["pricing"]["peak_nusd"] == dict(miss=300, hit=6, output=1200)
    )
    require(
        trial["limits"]
        == dict(
            planned=72,
            max_sessions=78,
            retries=6,
            per_position=1,
            first_only=True,
            per_request_reserve_nusd=RESERVE,
            total_nusd=LIMIT,
            requests=24,
            per_reply=2048,
            output=24576,
            checks=2,
            payload_bytes=131072,
            wall_seconds=1200,
            changes=32,
        )
    )
    require(
        tuple(
            billing.price({"input_tokens": a, "cache_read_input_tokens": b, "output_tokens": c})
            - 300
            for a, b, c in ((2, 0, 0), (1, 1, 0), (1, 0, 1))
        )
        == PEAK
    )
    require(
        billing.price({"input_tokens": 0, "cache_creation_input_tokens": 1, "output_tokens": 0})
        == 300
    )


def total(usage):
    require(len(usage) == 3 and all(valid(n) for n in usage))
    return sum(v * rate for v, rate in zip(usage, PEAK, strict=True))


KNOWN = total(CLOSED) + total(OPEN)
PEAK_OBSERVED = KNOWN - LAST + RESERVE


def money(n):
    require(valid(n))
    return f"{n // USD}.{n % USD:09d}"


def estimate(n, *, multiple=1, cold=False):
    """Round a projected block up once, not each token, response or session."""
    require(
        valid(n)
        and n <= POSITIONS + CALIBRATION
        and valid(multiple)
        and 1 <= multiple <= 5
        and type(cold) is bool
    )
    fresh, hit, output = CLOSED
    basis = total((fresh + hit, 0, output) if cold else CLOSED)
    return (n * multiple * basis + SETTLED - 1) // SETTLED


def fits(history, known, outstanding, ceiling):
    """Disjoint, reconciled inputs only. None never means free. This is not an authorization."""
    tariff()
    if any(not valid(n) for n in (history, known, outstanding, ceiling)):
        return False
    # Keep the original last-dispatch exposure floor while its delivery remains missing.
    if history < PEAK_OBSERVED or ceiling > LIMIT:
        return False
    return history + known + outstanding + RESERVE <= ceiling


@dataclass(frozen=True)
class Example:
    name: str
    multiple: int
    cold: bool

    def summary(self, losses):
        require(valid(losses) and losses <= RETRIES)
        setup = estimate(CALIBRATION, multiple=self.multiple, cold=self.cold)
        study = estimate(POSITIONS, multiple=self.multiple, cold=self.cold)
        block = estimate(CALIBRATION + POSITIONS, multiple=self.multiple, cold=self.cold)
        # A retried session is already counted among the 72 normal completions.
        # Every eligible lost first body consumes a full additional reservation.
        consumed = block + losses * RESERVE
        return {
            "calibration": money(setup),
            "formal": money(study),
            "combined": money(block),
            "losses": losses,
            "with_losses": money(consumed),
            "scenario_plus_next": money(PEAK_OBSERVED + consumed + RESERVE),
            "fits_example_only": fits(PEAK_OBSERVED, consumed, 0, LIMIT),
        }


EXAMPLES = (
    Example("observed_mix", 1, False),
    Example("no_cache", 1, True),
    Example("twice_cold", 2, True),
    Example("fivefold_cold", 5, True),
)


def phases():
    """Only one third-round position was closed, in the memory-only group."""
    require(
        [(p["stage"], p["arm"]) for p in ledger.SCHEDULE[SETTLED - 1 : SETTLED + 1]]
        == [(3, "G"), (3, "N")]
    )
    require(tuple(map(sum, zip(*ROUNDS, strict=True))) == (SETTLED, 440, *CLOSED))
    first, second, single = (total(r[2:]) for r in ROUNDS)
    require((first, second, single) == (68479416, 123976368, 11371896))
    return dict(
        repeat_second=money(first + 3 * second),
        repeat_single=money(first + second + 36 * single),
    )


def report():
    tariff()
    require(
        total(CLOSED) == 203827680
        and total(OPEN) == 6085968
        and KNOWN == 209913648
        and PEAK_OBSERVED == 995736444
    )
    return {
        "known_at_peak": money(KNOWN),
        "last_dispatch_peak_not_balance": money(PEAK_OBSERVED),
        "reserve": money(RESERVE),
        "hard_cap": money(LIMIT),
        "current_history_confirmed": False,
        "authorized": False,
        "formal_by_round": phases(),
        "examples": {
            e.name: [e.summary(loss) for loss in range(RETRIES + 1)] for e in EXAMPLES
        },
    }


if __name__ == "__main__":
    print(json.dumps(report(), sort_keys=True, indent=2))
