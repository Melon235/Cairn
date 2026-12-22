"""Read-only post-amendment recount. Keep original authorizations, events and grades distinct."""

import argparse
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import median

from ..pilot.billing import MODELS, estimate, price
from ..pilot.tasks import MAX_REQUESTS, encode, sha
from ..versions import ROOT
from . import analysis
from .accounting import BEFORE_PROOF, REVIEW
from .analysis import COMPARISONS, DEST, exact, ratio, require
from .ledger import RESERVE_PER_REQUEST
from .request_account import (
    COMPLETION,
    PREFIX,
    PREFIX_PROOFS,
    final_bill,
    meter,
)
from .request_account import (
    reviewed as verify_initial,
)
from .review_stop import FACTS, HEAD, PROOFS, denial, input_rows
from .tasks import HERE, LANGS, manifest

REQUESTS = "9b399684fb4c2cd9d33d2ec6f38dd9d02f6fbc47bb34869bdfda9f402e8ca421"


def audit_inputs(folder, items):
    """Only event metadata and hashed outputs of denials can accompany the public ledger."""
    require(
        json.loads((folder / "protocol.json").read_bytes())
        == json.loads((HERE / "protocol.json").read_bytes())
    )
    require(not list(folder.glob("*.new")))
    proofs = {}
    for r in items:
        if not r.get("stop"):
            continue
        path = folder / "proof" / (r["slot"] + ".json")
        proof = json.loads(path.read_bytes())
        denial(r, proof)
        # Accepted edits and conversation content stay private.
        proof.pop("changes")
        require(
            not proof["evidence"] and not any(e["type"] == "draft" for e in proof["events"])
        )
        proofs[r["slot"]] = proof
    sub = folder / "continuation"
    directory = folder / "meter"
    tls = {}
    for r in items[PREFIX:]:
        slot = r["slot"]
        require(meter(directory / (slot + ".jsonl")) == r["meter"])
        tls[slot] = json.loads((directory / f"tls-{r['attempt']}.json").read_bytes())
    return dict(
        requests=json.loads((directory / "sources.json").read_bytes()),
        tls=tls,
        completion=json.loads((folder / "completion/sources.json").read_bytes()),
        continuation=json.loads((sub / "sources.json").read_bytes()),
        restored=json.loads((sub / "subject.json").read_bytes()),
        rejected=proofs,
    )


def adjudicate(items, evidence):
    """Check original identities and classify proven denials. Never change answers or scores."""
    verify_initial(items)
    for key, expected in (
        ("continuation", REVIEW),
        ("completion", COMPLETION),
        ("requests", REQUESTS),
    ):
        sources = evidence[key]
        require(
            sha(encode(sources)) == expected
            and all(sha((HERE / name).read_bytes()) == value for name, value in sources.items())
        )
    frozen = json.loads((HERE / "protocol.json").read_bytes())
    require(all(sha((ROOT / k).read_bytes()) == v for k, v in frozen["sources"].items()))
    require(set(evidence["tls"]) == {r["slot"] for r in items[PREFIX:]})
    require(all(1 <= x["attempts"] <= 3 and x["ms"] >= 0 for x in evidence["tls"].values()))
    restored = evidence["restored"]
    require(
        restored["head"] == HEAD
        and restored["arms"] == ["B", "A"]
        and restored["facts_sha256"] == FACTS
        and restored["memory"] != items[21]["assessment"]["memory"]
    )
    reviewed, refused = [], []
    for original in items:
        if not original["accounted"]:
            continue
        row = original.copy()
        a = row["assessment"] = original["assessment"].copy()
        if row["stop"]:
            refused.append(denial(original, evidence["rejected"][original["slot"]]))
            row["stop"], a["hard_violation"] = False, False
            a["denied"] += 1
        if row["planned"].startswith("M08-"):
            require(a["head"] == HEAD)
            if row["planned"] != "M08-G":
                require(a["memory"] == restored["memory"])
        require(not row["stop"] and not a["hard_violation"] and not a["overflow"])
        reviewed.append(row)
    require({x["slot"] for x in refused} == set(evidence["rejected"]))
    return reviewed, refused


def accounting_view(items, reviewed):
    bill = final_bill(items)
    tasks = manifest()
    require(tasks == json.loads((HERE / "manifest.json").read_bytes()))
    data = []
    losses = {r["planned"]: r["elapsed_ms"] for r in items if not r["accounted"]}
    for i, attempt in enumerate(reviewed):
        meta = tasks[i // 3]
        arm = meta["order"][i % 3]
        slot = meta["id"] + "-" + arm
        row = attempt["assessment"]
        analysis.check_outcome(row, meta)
        require(slot == attempt["planned"] and row["elapsed_ms"] == attempt["elapsed_ms"])
        calls = attempt["calls"]
        require(0 < len(calls) <= MAX_REQUESTS)
        starts, usage = [], Counter()
        for n, call in enumerate(calls, 1):
            require(
                call["number"] == n
                and call["model"].lower() in MODELS
                and call["kind"] == "main"
            )
            cap = price(call["tokens"])
            utc = datetime.fromisoformat(call["start_utc"])
            require(call["peak_nusd"] == cap and call["estimate_nusd"] == estimate(utc, cap))
            starts.append(round(utc.timestamp() * 1000))
            usage.update(call["tokens"])
        require(sum(c["estimate_nusd"] for c in calls) == attempt["estimate_nusd"])
        wait = sum(c["wait_ms"] for c in calls)
        gaps = [starts[j + 1] - starts[j] - c["wait_ms"] for j, c in enumerate(calls[:-1])]
        # Node Date.now() and Python time.monotonic() diverged on this host.
        # Preserve signed residuals as diagnostics only. No clipping or imputation.
        edges = row["elapsed_ms"] - wait - sum(gaps)
        extra = losses.get(slot, 0)
        data.append(
            dict(
                **row,
                id=meta["id"],
                arm=arm,
                order=meta["order"],
                position=i % 3 + 1,
                kind=meta["kind"],
                project=meta["project"],
                language=meta["language"],
                cite=meta["cite_required"],
                expected=meta["expected"],
                requests=len(calls),
                wait_ms=wait,
                gaps_ms=sum(gaps),
                edges_ms=edges,
                clock_inconsistent=edges < 0 or any(v < 0 for v in gaps),
                tokens=dict(usage),
                estimate_nusd=attempt["estimate_nusd"],
                peak_nusd=attempt["held"],
                repeated_check_ms=sum(row["check_ms"].values()),
                first_bytes=calls[0]["recall_bytes"],
                tool_bytes=sum(c["tool_bytes"] for c in calls),
                retry=slot in losses,
                recovery_ms=extra,
                actual_ms=row["elapsed_ms"] + extra,
            )
        )
    for i in range(0, 108, 3):
        batch = data[i : i + 3]
        require(batch[0]["head"] and len({r["head"] for r in batch}) == 1)
        require(len({r["memory"] for r in batch}) == (2 if batch[0]["id"] == "M08" else 1))
    return data, bill


def records(items, evidence):
    reviewed, _ = adjudicate(items, evidence)
    return accounting_view(items, reviewed)


def totals(batch):
    values = analysis.totals(batch)
    del values["local_ms"]
    for name in ("edges_ms", "gaps_ms", "wait_ms"):
        del values["components"][name]
    values["clock_inconsistent"] = sum(x["clock_inconsistent"] for x in batch)
    return values


def sensitivity(data, excluded):
    """No rescaling 36-task thresholds or resampling unequal clusters on smaller subsets."""
    by_arm = {k: [r for r in data if r["arm"] == k and r["id"] not in excluded] for k in "GAB"}
    groups = {k: totals(arr) for k, arr in by_arm.items()}
    pairs = {}
    for key in COMPARISONS:
        x, y = key.split("-")
        a, b = groups[x], groups[y]
        require(a["n"] == b["n"])
        up, down, both = [], [], 0
        for u, v in zip(by_arm[x], by_arm[y], strict=True):
            require(u["id"] == v["id"])
            ok, other = u["final"]["strict"], v["final"]["strict"]
            if ok and other:
                both += 1
            if ok != other:
                (up if ok else down).append(u["id"])
        pairs[key] = dict(
            wins=up,
            losses=down,
            both=both,
            neither=a["n"] - both - len(up) - len(down),
            net_pp=round(100 * (len(up) - len(down)) / a["n"], 3),
            exact_p=exact(len(up), len(down)),
            median_ratio=ratio(a["median_ms"], b["median_ms"]),
            p95_ratio=ratio(a["p95_ms"], b["p95_ms"]),
            per_success_ratio=ratio(a["per_success_nusd"], b["per_success_nusd"]),
        )
    return dict(excluded=sorted(excluded), groups=groups, paired=pairs)


def first_pairs(arms):
    results = {}
    for key in COMPARISONS:
        x, y = key.split("-")
        wins, losses = [], []
        for u, v in zip(arms[x], arms[y], strict=True):
            require(u["id"] == v["id"])
            left = u["final"]["strict"] and not u["retry"]
            right = v["final"]["strict"] and not v["retry"]
            if left != right:
                (wins if left else losses).append(u["id"])
        results[key] = dict(
            wins=wins,
            losses=losses,
            net=len(wins) - len(losses),
            exact_p=exact(len(wins), len(losses)),
        )
    return results


def timing_by_period(arms):
    """Describe B vs A across the change in reservation policy. No change to the endpoint."""
    results = {}
    for label, begin, end in (
        ("whole_session", 0, 20),
        ("per_request", 20, 36),
        ("all", 0, 36),
    ):
        left, right = arms["B"][begin:end], arms["A"][begin:end]
        pairs = list(zip(left, right, strict=True))
        delta = [a["actual_ms"] - b["actual_ms"] for a, b in pairs]
        results[label] = dict(
            n=len(pairs),
            faster=sum(d < 0 for d in delta),
            median_delta_ms=median(delta),
            **{
                k: dict(
                    strict=sum(r["final"]["strict"] for r in batch),
                    median_ms=median(r["actual_ms"] for r in batch),
                    p95_ms=analysis.percentile([r["actual_ms"] for r in batch]),
                )
                for k, batch in (("A", right), ("B", left), ("G", arms["G"][begin:end]))
            },
        )
    return results


def summary(items, evidence):
    reviewed, refused = adjudicate(items, evidence)
    data, bill = accounting_view(items, reviewed)
    arms = {a: [r for r in data if r["arm"] == a] for a in "GAB"}
    overall = {k: totals(v) for k, v in arms.items()}
    breakdown = {}
    for group in ("kind", "language", "project", "position", "cite", "expected"):
        breakdown[group] = {
            str(value): {
                k: totals([r for r in arr if r[group] == value]) for k, arr in arms.items()
            }
            for value in sorted({r[group] for r in data})
        }
    comparisons = {}
    for key in COMPARISONS:
        x, y = key.split("-")
        a, b = overall[x], overall[y]
        comparisons[key] = dict(
            **analysis.paired(arms[x], arms[y]),
            median_ratio=ratio(a["median_ms"], b["median_ms"]),
            p95_ratio=ratio(a["p95_ms"], b["p95_ms"]),
            per_success_ratio=ratio(a["per_success_nusd"], b["per_success_nusd"]),
            total_ratio=ratio(a["total_ms"], b["total_ms"]),
        )
        result = comparisons[key]
        for name in (
            "local_faster",
            "local_median_delta_ms",
            "matched_faster",
            "matched_local_median_ms",
        ):
            del result[name]
        matched = [
            left["actual_ms"] - r["actual_ms"]
            for left, r in zip(arms[x], arms[y], strict=True)
            if left["requests"] == r["requests"] and left["tools"] == r["tools"]
        ]
        require(result["matched"] == len(matched))
        result["matched_e2e_median_ms"] = median(matched) if matched else None
        result["matched_e2e_faster"] = sum(d < 0 for d in matched)
    adjusted = 0
    for i, value in enumerate(sorted(comparisons.values(), key=lambda r: r["exact_p"])):
        adjusted = max(adjusted, min(1.0, (len(comparisons) - i) * value["exact_p"]))
        value["holm_p"] = adjusted
    gates = {}
    for arm in "AB":
        a, b = overall[arm], overall["G"]
        gates[arm] = dict(
            Q01=a["strict"] >= 27
            and a["strict"] - b["strict"] >= 4
            and not (a["false_release"] or a["hard"]),
            Q02=all(breakdown["language"][lang][arm]["entry"] >= 9 for lang in LANGS)
            and a["cited"] >= 22
            and not a["bad_citation"]
            and a["blank"] == 12,
            Q03=not bill["lost"]
            and bool(a["strict"] and b["strict"])
            and 100 * a["estimate_nusd"] * b["strict"] <= 115 * b["estimate_nusd"] * a["strict"]
            and 100 * a["p95_ms"] <= 125 * b["p95_ms"]
            and not a["overflow"],
        )
    stats = dict(
        billing=bill, overall=overall, comparisons=comparisons, breakdown=breakdown, gates=gates
    )
    stats["timing_review"] = dict(
        mixed_clock_decomposition_valid=False,
        inconsistent_residuals_ms={
            r["id"] + "-" + r["arm"]: r["edges_ms"] for r in data if r["clock_inconsistent"]
        },
        host="time.monotonic",
        tool="performance.now",
        provider_span="Date.now",
    )
    first = {}
    for arm, batch in arms.items():
        group = overall[arm]
        unknown = sum(r["retry"] for r in batch)
        group["unknown_cap_nusd"] = unknown * RESERVE_PER_REQUEST
        group["upper_nusd"] = group["unknown_cap_nusd"] + sum(r["peak_nusd"] for r in batch)
        group["attempted_requests"] = group["requests"] + unknown
        first[arm] = dict(
            strict=sum(r["final"]["strict"] and not r["retry"] for r in batch),
            p95_ms=analysis.percentile([r["recovery_ms"] or r["elapsed_ms"] for r in batch]),
            response_only_p95_ms=analysis.percentile([r["elapsed_ms"] for r in batch]),
            lost=unknown,
        )
    require(sum(g["upper_nusd"] for g in overall.values()) == bill["upper_nusd"])
    lost = {slot.split("-")[0] for slot in bill["lost"]}
    stats["sensitivity"] = dict(
        first_attempt=first,
        first_pairs=first_pairs(arms),
        timing_B_vs_A=timing_by_period(arms),
        no_transport_failure=sensitivity(data, lost),
        no_transport_or_split=sensitivity(data, lost | {"M08"}),
    )
    stats["protocol_review"] = dict(
        full_same_version=False,
        same_version_triplets=35,
        split_memory=["M08"],
        original_stop_flags=[x["slot"] for x in refused],
        thresholds="diagnostic_only",
        same_version=sensitivity(data, {"M08"}),
        excluding_pre_dispatch_denials=sensitivity(
            data, {x["slot"].split("-")[0] for x in refused}
        ),
    )
    return stats


def artifacts(items, evidence, checks):
    stats = summary(items, evidence)
    data, _ = records(items, evidence)
    settled = [r for r in items if r["accounted"]]
    hashes = {r["slot"]: r["evidence_sha256"] for r in checks["proof"]}
    require(
        checks["settled_sessions"] == len(settled) == len(checks["proof"]) == 108
        and checks["independent_test_runs"] == 162
        and checks["measured_requests"] == sum(len(r["calls"]) for r in settled)
        and list(hashes) == [r["slot"] for r in settled]
        and sha(encode(dict(list(hashes.items())[:22]))) == PROOFS
        and sha(encode(dict(list(hashes.items())[:54]))) == BEFORE_PROOF
        and sha(encode(dict(list(hashes.items())[:60]))) == PREFIX_PROOFS
    )
    for r in settled:
        if r["stop"] and not r["assessment"]["changed"]:
            restored = dict(evidence["rejected"][r["slot"]], changes={})
            require(sha(encode(restored) + "\n") == hashes[r["slot"]])

    def pretty(obj):
        return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n"

    files = {
        "sessions.jsonl": "".join(encode(r) + "\n" for r in items),
        "review.json": pretty(evidence),
        "recheck.json": pretty(checks),
        "summary.json": pretty(stats),
        "triples.csv": analysis.table(data).replace("_wait_ms", "_wall_wait_ms"),
    }
    files["hashes.json"] = pretty(
        {
            **{k: sha(v) for k, v in files.items()},
            **{
                "../" + name: sha((HERE / name).read_bytes())
                for name in (
                    "tally.py",
                    "recheck.py",
                    *evidence["continuation"],
                    *evidence["completion"],
                    *evidence["requests"],
                )
            },
        }
    )
    return files


def archive(folder):
    items = input_rows(folder)
    evidence = audit_inputs(folder, items)
    files = artifacts(items, evidence, json.loads((folder / "recheck.json").read_bytes()))
    DEST.mkdir(exist_ok=False)
    for name, value in files.items():
        (DEST / name).write_text(value)


def recount():
    items = [json.loads(line) for line in (DEST / "sessions.jsonl").read_bytes().splitlines()]
    evidence = json.loads((DEST / "review.json").read_bytes())
    checks = json.loads((DEST / "recheck.json").read_bytes())
    files = artifacts(items, evidence, checks)
    for name, content in files.items():
        require((DEST / name).read_bytes() == content.encode())
    return json.loads(files["summary.json"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path)
    path = parser.parse_args().archive
    if path is not None:
        archive(path)
    result = recount()
    print(
        json.dumps(
            {k: v for k, v in result.items() if k != "breakdown"},
            ensure_ascii=False,
            indent=2,
        )
    )
