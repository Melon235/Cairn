"""Offline planning and aggregation for a proposed longitudinal build study. No runner."""

import argparse
import json
import re
from itertools import permutations
from pathlib import Path

ARMS = "NGB"
ORDERS = tuple(map("".join, permutations(ARMS)))
FEATURES = ("quantity", "surcharge", "cancellation", "replay", "settlement", "returns")
GATES = ("finished", "scope", "built", "public", "hidden", "regression", "mutation")
STAGES = 4


def plan():
    """Balance order at each checkpoint. Each arm inherits only its own preceding tree."""
    for stage in range(1, STAGES + 1):
        for i, feature in enumerate(FEATURES):
            for arm in ORDERS[(i + stage - 1) % len(ORDERS)]:
                yield dict(feature=feature, stage=stage, arm=arm)


def check(valid, message):
    if not valid:
        raise ValueError(message)


def score(rows):
    """Aggregate already verified, signed-off CI observations in scheduled order.

    Hashes identify the common evaluation contract and the source trees. This
    checks continuity, not signature authenticity. Unavailable data must stop an
    analysis, never silently turn into 0 cost or a dropped pair.
    """
    expected = list(plan())
    check(len(rows) == len(expected), "Need all 72 checkpoints")
    initial = rows[0]["before"]
    chains = {}
    protocols = {}
    results = {arm: [] for arm in ARMS}
    cost = dict.fromkeys(ARMS, 0)
    duration = {arm: dict.fromkeys(FEATURES, 0) for arm in ARMS}
    local_only = dict.fromkeys(ARMS, 0)
    products = dict.fromkeys(ARMS, 0)
    catch_up = dict.fromkeys(ARMS, 0)
    previous_failed = set()
    for row, slot in zip(rows, expected, strict=True):
        check(
            type(row["stage"]) is int and all(row[k] == v for k, v in slot.items()),
            "Wrong schedule",
        )
        arm, feature, stage = (row[k] for k in ("arm", "feature", "stage"))
        for key in ("contract", "before", "after"):
            check(bool(re.fullmatch(r"[0-9a-f]{64}", row[key])), "Missing SHA-256")
        check(
            protocols.setdefault((feature, stage), row["contract"]) == row["contract"],
            "Different evaluation contract",
        )
        check(row["before"] == chains.get((arm, feature), initial), "Lineage mismatch")
        chains[arm, feature] = row["after"]
        check(set(row["gates"]) == set(GATES), "Wrong gates")
        check(all(type(x) is bool for x in row["gates"].values()), "Missing gate result")
        check(row["minimum"] in ("pass", "fail", "unknown"), "Invalid slice")
        for key in ("elapsed_ms", "cost_nusd"):
            check(type(row[key]) is int and row[key] >= 0, "Usage must be accounted for")
        check(row["elapsed_ms"] > 0, "Missing duration")
        cost[arm] += row["cost_nusd"]
        duration[arm][feature] += row["elapsed_ms"]
        success = all(row["gates"].values())
        results[arm].append(success)
        product = all(row["gates"][k] for k in ("built", "public", "hidden", "regression"))
        local_only[arm] += row["minimum"] == "pass" and not product
        products[arm] += stage == STAGES and product
        # This includes the new requirements of the following stage. It is
        # exposure to follow-up costs, not the incremental cost of a repair.
        if (arm, feature) in previous_failed:
            catch_up[arm] += row["cost_nusd"]
        if success:
            previous_failed.discard((arm, feature))
        else:
            previous_failed.add((arm, feature))
    final = {
        k: dict(zip(FEATURES, v[-len(FEATURES) :], strict=True)) for k, v in results.items()
    }
    comparison = {}
    for a, b in ("BN", "BG", "GN"):
        comparison[a + "-" + b] = {
            "net": sum(final[a].values()) - sum(final[b].values()),
            "wins": [f for f in FEATURES if final[a][f] and not final[b][f]],
            "losses": [f for f in FEATURES if not final[a][f] and final[b][f]],
            "both_pass": [f for f in FEATURES if final[a][f] and final[b][f]],
            "both_fail": [f for f in FEATURES if not (final[a][f] or final[b][f])],
        }
    return {
        "release_comparisons": comparison,
        "arms": {
            arm: dict(
                released=sum(final[arm].values()),
                product_passed=products[arm],
                following_failure_nusd=catch_up[arm],
                milestones=sum(results[arm]),
                all_stages=sum(
                    all(results[arm][i :: len(FEATURES)]) for i in range(len(FEATURES))
                ),
                local_pass_product_failed=local_only[arm],
                feature_ms=duration[arm],
                total_ms=sum(duration[arm].values()),
                ms_per_release=(
                    sum(duration[arm].values()) / sum(final[arm].values())
                    if any(final[arm].values())
                    else None
                ),
                total_nusd=cost[arm],
                nusd_per_release=(
                    cost[arm] / sum(final[arm].values()) if any(final[arm].values()) else None
                ),
            )
            for arm in ARMS
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verified-jsonl", type=Path)
    path = parser.parse_args().verified_jsonl
    if path is None:
        for item in plan():
            print(json.dumps(item))
    else:
        print(
            json.dumps(score([json.loads(r) for r in path.read_bytes().splitlines()]), indent=2)
        )
