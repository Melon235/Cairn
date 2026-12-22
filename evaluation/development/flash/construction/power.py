"""Sample planning only. Exact McNemar power under independent paired binary outcomes."""

import math
from functools import cache


@cache
def cutoff(d):
    """Largest smaller tail count passing a two-sided exact 5% test, or -1."""
    total = 0
    for k in range(d // 2 + 1):
        total += math.comb(d, k)
        if total * 40 > 2**d:
            return k - 1
    return -1


def mass(n, x, p):
    return math.comb(n, x) * p**x * (1 - p) ** (n - x)


@cache
def reject(d, p):
    return sum(mass(d, x, p) + mass(d, d - x, p) for x in range(cutoff(d) + 1))


def power(n, disagreement, gain):
    if not 0 <= gain <= disagreement <= 1 or not disagreement or not 1 <= n <= 512:
        raise ValueError("Require a feasible paired response distribution")
    p = (disagreement + gain) / (2 * disagreement)
    return sum(mass(n, d, disagreement) * reject(d, p) for d in range(n + 1))


if __name__ == "__main__":
    for n in (6, 12, 24, 36, 72, 120, 144, 240, 264):
        print(n, *[round(100 * power(n, 0.30, x), 1) for x in (0.10, 0.15, 0.20)])
