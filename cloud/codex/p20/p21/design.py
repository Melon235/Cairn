"""Unassigned order and paired analysis. No ticket or start operation is defined here."""

from dataclasses import dataclass
from fractions import Fraction
from itertools import permutations
from math import comb

ARMS = ("N", "G", "B")
PERMUTATIONS = tuple(permutations(ARMS))
LINES = tuple(range(1, 7))


def require(ok):
    if not ok:
        raise ValueError("Invalid experimental design or incomplete result")


@dataclass(frozen=True)
class Cell:
    step: int
    line: int
    arm: str
    rank: int


def plan():
    """The six public line numbers are placeholders. Assignment requires an independent seal."""
    for step in range(1, 5):
        for i in range(6):
            line = LINES[(i + step - 1) % 6]
            arms = PERMUTATIONS[line - 1]
            for rank in range(1, 4):
                yield Cell(step, line, arms[(rank + step - 2) % 3], rank)


def verify(rows):
    require(len(rows) == 72 and len(set(rows)) == 72)
    require(all(type(n) is int for c in rows for n in (c.line, c.rank, c.step)))
    for step in range(1, 5):
        group = rows[18 * (step - 1) : 18 * step]
        orders = []
        for i in range(0, 18, 3):
            block = group[i : i + 3]
            require(
                [c.rank for c in block] == [1, 2, 3]
                and {c.step for c in block} == {step}
                and len({c.line for c in block}) == 1
            )
            orders.append(tuple(c.arm for c in block))
        require(set(orders) == set(PERMUTATIONS))
    for line in LINES:
        for arm in ARMS:
            visits = [c for c in rows if c.line == line and c.arm == arm]
            require([c.step for c in visits] == [1, 2, 3, 4])
            require({c.rank for c in visits[:3]} == {1, 2, 3})
    require(tuple(rows) == tuple(plan()))
    return len(rows)


def exact(won, lost):
    """Two-sided exact McNemar. Pairs on which the arms agree are excluded."""
    require(all(type(v) is int and v >= 0 for v in (won, lost)) and won + lost <= 6)
    n = won + lost
    return min(
        Fraction(1), Fraction(2 * sum(comb(n, i) for i in range(min(won, lost) + 1)), 2**n)
    )


def paired(other, baseline):
    """One final product per arm and line. An incomplete run cannot pass this function."""
    for source in (other, baseline):
        require(
            isinstance(source, dict)
            and set(source) == set(LINES)
            and all(type(k) is int and type(v) is bool for k, v in source.items())
        )
    both = won = lost = neither = 0
    for i in LINES:
        a, b = other[i], baseline[i]
        both += a and b
        won += a and not b
        lost += b and not a
        neither += not a and not b
    return dict(
        both=both,
        other_only=won,
        baseline_only=lost,
        neither=neither,
        difference=won - lost,
        p=str(exact(won, lost)),
    )


def bounds(other, baseline):
    """Limits for an interrupted final round. Only signed verdicts are scored."""

    def inventory(arm):
        require(
            isinstance(arm, dict)
            and set(arm) == set(LINES)
            and all(
                type(k) is int
                and (type(v) is bool or (type(v) is str and v in {"unconfirmed", "not_run"}))
                for k, v in arm.items()
            )
        )
        return dict(
            passed=sum(v is True for v in arm.values()),
            failed=sum(v is False for v in arm.values()),
            unconfirmed=sum(v == "unconfirmed" for v in arm.values()),
            not_run=sum(v == "not_run" for v in arm.values()),
        )

    a, b = inventory(other), inventory(baseline)
    complete = sum(type(other[i]) is bool and type(baseline[i]) is bool for i in LINES)
    lowest = a["passed"] - (len(LINES) - b["failed"])
    highest = (len(LINES) - a["failed"]) - b["passed"]
    return dict(
        other=a,
        baseline=b,
        complete_pairs=complete,
        minimum_difference=lowest,
        maximum_difference=highest,
    )


def per_success(total_other, total_base, success_other, success_base):
    """Ratio of costs or elapsed times. Undefined does not satisfy an expansion gate."""
    for v in (success_other, success_base):
        require(type(v) is int and 0 <= v <= 6)
    for v in (total_other, total_base):
        require(v is None or (type(v) is int and v >= 0))
    if not success_other or not success_base or not total_base or not total_other:
        return None
    return Fraction(total_other * success_base, total_base * success_other)


def expansion(*, b, n, model_nusd, target_ms, baseline_ok, protected):
    """A decision aid only. All local and external safety gates still apply."""
    result = paired(b, n)
    for atom in (baseline_ok, protected):
        require(type(atom) is bool)
    counts = sum(b.values()), sum(n.values())
    require(
        all(
            isinstance(metric, tuple) and len(metric) == 2 for metric in (model_nusd, target_ms)
        )
    )
    ratios = [per_success(*metric, *counts) for metric in (model_nusd, target_ms)]
    criteria = dict(
        safe=protected,
        foundation=baseline_ok,
        minimum=counts[0] >= 4,
        difference=result["difference"] >= 2,
        cost=ratios[0] is not None and ratios[0] <= Fraction(5, 4),
        time=ratios[1] is not None and ratios[1] <= Fraction(5, 4),
    )
    return dict(pairs=result, criteria=criteria, consider_further_study=all(criteria.values()))


if __name__ == "__main__":
    print("UNASSIGNED", verify(list(plan())), "LINES", len(LINES), "PAIRS", len(LINES))
