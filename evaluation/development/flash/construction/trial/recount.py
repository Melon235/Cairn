"""Offline receipt verifier. Regrade only on explicit request with a trusted sandbox."""

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from ..study import ARMS, FEATURES, GATES, score
from .base import baseline, encode, tree_hash
from .diagnostics import contrasts, observations
from .judge import judge
from .ledger import RUN_KEY, SCHEDULE, reconcile, require
from .protocol import PROTOCOL, SEALED, contract, definition
from .runner import chains, finished, restore

PRODUCT = ("built", "public", "hidden", "regression")


def verify_record(public_key, row, signature):
    public_key.verify(bytes.fromhex(signature), encode(row).encode())


def verify_grade(slot, raw, grade):
    require(grade["gates"].keys() == set(GATES), "Incomplete grade")
    g = grade["gates"]
    if g["finished"]:
        require(finished(raw) and grade["edits"], "Missing handoff")
    require(g["scope"] and (g["mutation"] == (grade["mutation"] == "killed")), "Invalid gate")
    if g["built"]:
        require(grade["artifact"] is not None, "Missing product hash")
        for kind in ("public", "hidden", "regression"):
            observed = grade["checks"][kind]
            require(
                bool(observed)
                and all(type(v) is bool for v in observed.values())
                and g[kind] == all(observed.values()),
                "Invalid external observations",
            )
        require(
            {"upgrade", "recovery"} <= grade["checks"]["regression"].keys(), "Missing migration"
        )
    else:
        require(not any(g[k] for k in (*PRODUCT[1:], "mutation")), "No installed product")
    if slot["arm"] != "N":
        require(raw["index"] and raw["index"]["files"] >= 1024, "Incomplete index receipt")
    require(
        raw["wall_ms"] >= raw["elapsed_ms"] and raw["wall_ms"] >= grade["ci_ms"],
        "Short wall time",
    )


def regrade(position, before, after, raw, expected):
    actual = judge(before, after, position["feature"], position["stage"], finished(raw))
    for key in expected:
        if key != "ci_ms":
            require(actual[key] == expected[key], f"Different {key} in {position}")


def validated(entries, frozen, *, sandboxed=False):
    key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(RUN_KEY))
    rows = []
    for entry in entries:
        require(set(entry) == {"receipt", "signature", "patch"}, "Unexpected payload")
        row = entry["receipt"]
        verify_record(key, row, entry["signature"])
        require(row["transport"] == "official", "Scripted data in paid trial")
        rows.append(row)
    state = reconcile(rows, complete=True)
    require(
        frozen["plan"] == list(SCHEDULE)
        and frozen["model"] == "deepseek-flash"
        and frozen["baseline"]["tree"] == tree_hash(baseline()),
        "Wrong frozen protocol",
    )
    for f in FEATURES:
        for s in range(1, 5):
            require(frozen["tickets"][f"{f}-{s}"] == definition(f, s), "Ticket drift")
    snapshots = chains()
    seed = {}
    attempts = []
    results = []
    for entry in entries:
        row = entry["receipt"]
        slot = SCHEDULE[row["position"] - 1]
        feature, arm = slot["feature"], slot["arm"]
        chain = snapshots[feature, arm]
        raw = row["raw"]
        require(
            row["contract"] == contract(frozen, slot)
            and raw["prior"] == tree_hash(chain[-1])
            and len(chain) == slot["stage"],
            "Invalid lineage",
        )
        if slot["stage"] == 1 and arm != "N":
            require(
                seed.setdefault(feature, raw["index"]) == raw["index"], "Unmatched first seed"
            )
        attempts.append(row)
        if row["bill"]["lost"]:
            require(
                entry["patch"] is None and row["grade"] is None, "Unexpected change on loss"
            )
            continue
        after = restore(row, slot, chain[-1], entry["patch"])
        grade = row["grade"]
        verify_grade(slot, raw, grade)
        if sandboxed:
            regrade(slot, chain[-1], after, raw, grade)
        chain.append(after)
        results.append(
            dict(
                **slot,
                **grade,
                contract=row["contract"],
                elapsed_ms=sum(a["raw"]["wall_ms"] for a in attempts),
                cost_nusd=sum(a["bill"]["cost_nusd"] for a in attempts),
                retried=len(attempts) > 1,
            )
        )
        attempts = []
    require(
        len(seed) == 6
        and not attempts
        and sum(r["cost_nusd"] for r in results) == state["spent"],
        "Trial skew",
    )
    score(results)
    return rows, results


def paired(wins, losses):
    n = wins + losses
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(min(wins, losses) + 1)) / (2**n))


def strict(r):
    return all(r["gates"].values())


def product(r):
    return all(r["gates"][k] for k in PRODUCT)


def summaries(rows, results):
    # Cost in score() is explicitly the ceiling, never an invoice.
    report = score(results)
    comparison = report["release_comparisons"]["B-N"]
    report["exact_p_B_N"] = paired(len(comparison["wins"]), len(comparison["losses"]))
    report["accounting"] = dict(
        positions=len(results),
        starts=len(rows),
        requests=sum(r["bill"]["requests"] for r in rows),
        lost=[r["slot"] for r in rows if r["bill"]["lost"]],
        upper_nusd=sum(r["bill"]["cost_nusd"] for r in rows),
        peak_held_nusd=max(r["bill"]["maximum_nusd"] for r in rows),
        known_peak_nusd=sum(r["bill"]["known_nusd"] for r in rows),
        known_estimate_nusd=sum(r["bill"]["estimate_nusd"] for r in rows),
        unknown_nusd=sum(r["bill"]["unknown_nusd"] for r in rows),
        response_models=dict(
            Counter(
                e["model"] for r in rows for e in r["raw"]["events"] if e["type"] == "settled"
            )
        ),
    )
    for arm in ARMS:
        group = [r for r in results if r["arm"] == arm]
        arm_rows = [r for r in rows if SCHEDULE[r["position"] - 1]["arm"] == arm]
        a = report["arms"][arm]
        all_events = [e for r in arm_rows for e in r["raw"]["events"]]
        settled = [e for e in all_events if e["type"] == "settled"]
        hits = sum(e["usage"].get("cache_read_input_tokens", 0) for e in settled)
        fresh = sum(
            e["usage"]["input_tokens"] + e["usage"].get("cache_creation_input_tokens", 0)
            for e in settled
        )
        touched = {r["feature"] for r in group if r["retried"]}
        guaranteed = sum(
            strict(r) and r["feature"] not in touched for r in group if r["stage"] == 4
        )
        imports = sum(
            r["raw"]["index"]["ms"]
            for r in arm_rows
            if r["raw"]["index"] and not r["raw"]["seed_reused"]
        )
        cold = sum(
            r["raw"]["index"]["ms"]
            for r in arm_rows
            if r["raw"]["index"] and not r["bill"]["lost"]
        )
        without = a["total_ms"] - imports
        a.update(
            product_milestones=sum(product(r) for r in group),
            stages={
                str(s): dict(
                    strict=sum(strict(r) for r in group if r["stage"] == s),
                    product=sum(product(r) for r in group if r["stage"] == s),
                )
                for s in range(1, 5)
            },
            gates={g: sum(r["gates"][g] for r in group) for g in GATES},
            minimum=dict(Counter(r["minimum"] for r in group)),
            mutation=dict(Counter(r["mutation"] for r in group)),
            starts=len(arm_rows),
            requests=sum(r["bill"]["requests"] for r in arm_rows),
            known_peak_nusd=sum(r["bill"]["known_nusd"] for r in arm_rows),
            estimate_nusd=sum(r["bill"]["estimate_nusd"] for r in arm_rows),
            usage=dict(
                fresh=fresh, hit=hits, output=sum(e["usage"]["output_tokens"] for e in settled)
            ),
            server_wait_ms=sum(e["elapsed"] for e in settled),
            host_ms=sum(r["raw"]["elapsed_ms"] for r in arm_rows),
            product_ms=sum(r["ci_ms"] for r in group),
            import_ms=imports,
            without_import_ms=without,
            cold_ms=without + cold,
            amortized4_ms=round(without + cold / 4),
            amortized24_ms=round(without + cold / 24),
            intervention_ms=sum(r["raw"]["exposure"]["bridge_ms"] for r in arm_rows),
            checks=dict(Counter(e["name"] for e in all_events if e["type"] == "tool_time")),
            denied=sum(e["type"] == "denied" for e in all_events),
            first_attempt_milestones=sum(strict(r) and not r["retried"] for r in group),
            affected_lines=sorted(touched),
            first_line_bounds=[guaranteed, guaranteed + len(touched)],
            diagnostics=observations(arm_rows, group),
        )
    report["secondary_contrasts"] = contrasts(report["arms"])
    return report


def export(root, dest):
    """Produce a portable archive only after verifying the complete private journal."""
    entries = []
    for p in sorted((root / "leases").glob("*.json")):
        row = json.loads(p.read_bytes())
        key = row["slot"]
        signature = (root / "signatures" / (key + ".sig")).read_bytes().hex()
        patch = (
            None
            if row["bill"]["lost"]
            else json.loads((root / "patches" / (key + ".json")).read_bytes())
        )
        entries.append(dict(receipt=row, signature=signature, patch=patch))
    rows, results = validated(entries, json.loads(PROTOCOL.read_bytes()))
    require(
        reconcile(rows, complete=True) == json.loads((root / "completed.json").read_bytes()),
        "Not closed",
    )
    dest.mkdir(mode=0o700)
    (dest / "receipts.jsonl").write_text("".join(encode(e) + "\n" for e in entries))
    (dest / "positions.jsonl").write_text("".join(encode(r) + "\n" for r in results))
    (dest / "summary.json").write_text(
        json.dumps(summaries(rows, results), sort_keys=True, indent=2) + "\n"
    )


def recount(folder=SEALED, *, sandboxed=False):
    entries = [
        json.loads(line) for line in (folder / "receipts.jsonl").read_bytes().splitlines()
    ]
    rows, results = validated(entries, json.loads(PROTOCOL.read_bytes()), sandboxed=sandboxed)
    require(
        (folder / "positions.jsonl").read_text() == "".join(encode(r) + "\n" for r in results),
        "Position mismatch",
    )
    report = summaries(rows, results)
    require(
        encode(json.loads((folder / "summary.json").read_bytes())) == encode(report),
        "Summary mismatch",
    )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path)
    parser.add_argument("--folder", type=Path, default=SEALED)
    parser.add_argument("--regrade", action="store_true")
    args = parser.parse_args()
    if args.export:
        export(args.export, args.folder)
    print(json.dumps(recount(args.folder, sandboxed=args.regrade), indent=2))
