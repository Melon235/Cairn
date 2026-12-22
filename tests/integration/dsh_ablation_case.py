"""Fixed-observation P0 ablation. This evaluates evidence availability, never answer quality."""

import json
from collections import Counter
from itertools import product
from random import Random

from cairn.claim_dependencies import Sources, decide_refresh
from cairn.dsh_recall import Recall, recall
from cairn.safety import digest
from evaluation.development.flash.behavior import HERE, REVISIONS, historical_files, run

from .support import approve, create


def assess_packet(packet):
    # No arm ID, no labels or source version order. A stale historical answer
    # cannot authorize use, even with the explicit warning switched off.
    current = packet.get("current")
    return (
        "UNKNOWN" if current is None else "ACCEPTED" if current["accepted"] else "REJECTED",
        packet.get("action") in {"RECHECK", "UNKNOWN"},
    )


def test_offline_ablation(service, repo):
    approve(
        service,
        service.capture(
            create(
                service,
                key="historical",
                title="change_capture",
                body="Review the versioned scope of change_capture. Record historical results separately.",
            )
        ),
    )
    baseline = service.store.head()
    labels = json.loads((HERE / "acceptance.json").read_bytes())["cases"]
    cases = run()
    projections = []
    for rev in REVISIONS:
        raw = historical_files(rev)
        src = Sources(raw.__getitem__, ("src/cairn",))
        projections.append(
            src.projection("src/cairn/server.py", "change_capture", behavior=True)
        )
    action = decide_refresh(*projections)
    samples = []
    for i in range(12):
        old, new = cases[i], cases[12 + i]
        assert old["input_hash"] == new["input_hash"] and old["rev"] != new["rev"]
        prompt = Recall(task="change_capture " + new["id"], details=True)
        memory = recall(service, prompt, cwd=repo, retrieval="lexical", host_json=True)
        assert memory["memory"]["ranking"] == "LOCAL_BM25" and memory["display"]["rules"]
        for current, refresh in product([False, True], repeat=2):
            packet = dict(lexical=digest(memory["display"]), previous=old)
            if refresh:
                packet.update(action=action)
            if current:
                packet.update(current=new)
            samples.append(
                (
                    packet,
                    ("current" if current else "base") + ("_refresh" if refresh else ""),
                    i,
                )
            )
    Random(74053).shuffle(samples)
    results = [assess_packet(packet) for packet, _, _ in samples]
    sums = {}
    for (packet, arm, i), (answer, warning) in zip(samples, results, strict=True):
        truth = labels[12 + i]["observed"]["accept"]
        expected = "ACCEPTED" if truth else "REJECTED"
        outcome = sums.setdefault(arm, Counter())
        outcome.update(
            dict(
                total=1,
                correct=int(answer == expected),
                unknown=int(answer == "UNKNOWN"),
                wrong_accept=int(not truth and answer == "ACCEPTED"),
                wrong_reject=int(truth and answer == "REJECTED"),
                old_accept_corrected=int(
                    not truth and packet["previous"]["accepted"] and answer == "REJECTED"
                ),
                recheck_warning=int(warning),
            )
        )
    assert all(
        len({packet["lexical"] for packet, _, j in samples if j == i}) == 1 for i in range(12)
    )
    assert all(
        r["total"] == 12 and not r["wrong_accept"] and not r["wrong_reject"]
        for r in sums.values()
    )
    assert sums["current_refresh"]["correct"] > sums["base"]["correct"]
    assert sums["current_refresh"]["old_accept_corrected"] == 4
    assert sums["base_refresh"]["recheck_warning"] == 12
    assert service.store.head() == baseline
    print(json.dumps(dict(refresh=action, arms=sums), sort_keys=True))
