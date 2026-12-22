"""Opt-in independent re-execution of the private, synthetic-only changes. Never calls dsh."""

import argparse
import json
import tempfile
from pathlib import Path

from ..pilot.billing import measured
from ..pilot.tasks import sha
from .analysis import require
from .oracle import facts
from .request_account import final_bill
from .review_stop import input_rows
from .score import observed
from .tasks import HERE, tasks


def evaluate(path):
    originals = input_rows(path)
    bill = final_bill(originals)
    archived = HERE / "results/sessions.jsonl"
    if archived.exists():
        require(originals == [json.loads(x) for x in archived.read_bytes().splitlines()])
    by_id = {q.id: q for q in tasks()}
    claims = []
    checks = 0
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="rescore-") as root:
        for item in originals:
            if not item["accounted"]:
                continue
            record = item["assessment"]
            task = by_id[item["planned"].split("-")[0]]
            proof = path / "proof" / (item["slot"] + ".json")
            evidence = json.loads(proof.read_bytes())
            require(measured(evidence["events"]) == item["calls"])
            reference = facts(Path(root), task.case, evidence["changes"])
            require(reference == record["reference"])
            _, metrics = observed(task, evidence, reference)
            require(all(value == record[key] for key, value in metrics.items()))
            checks += 1 + int(task.case.fix)
            claims.append(dict(slot=item["slot"], evidence_sha256=sha(proof.read_bytes())))
    return dict(
        settled_sessions=len(claims),
        measured_requests=bill["settled_requests"],
        independent_test_runs=checks,
        proof=claims,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("journal", type=Path)
    print(json.dumps(evaluate(parser.parse_args().journal), indent=2, sort_keys=True))
