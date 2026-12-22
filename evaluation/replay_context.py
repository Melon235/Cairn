"""Offline size projection on unmodified, hash-checked G5 B replies. No retrieval or grading."""

import argparse
import json
from collections import Counter
from pathlib import Path

from cairn.context import ContextPack, _budget
from cairn.evidence import rule_echo
from cairn.safety import canonical, digest


def project(reply):
    # Freeze the old trace, result order and ranking. Newly freed slots are not backfilled.
    pack = ContextPack.model_validate(reply).model_dump(mode="json")
    assert reply == pack and pack["coverage"]["complete"]
    rules = {
        (r["memory_id"], r["record_version"]): r["body"] for r in pack["mandatory_constraints"]
    }
    stale = {s["memory_id"] for s in pack["stale_references"] if "memory_id" in s}
    assert not stale.intersection(mid for mid, _ in rules)
    removed = set()

    def identity(row):
        return row["page_id"], row["page_version"], row["section_id"]

    for section in pack["wiki_context"]:
        refs = tuple((r["memory_id"], r["record_version"]) for r in section["references"])
        if rule_echo(section["body"], refs, rules):
            removed.add(identity(section))
    for name in ("lessons", "implementation_facts", "decisions", "concepts", "navigation"):
        pack[name] = [r for r in pack[name] if r["memory_id"] not in stale]
    pack["wiki_context"] = [s for s in pack["wiki_context"] if identity(s) not in removed]
    pack["supporting_documents"] = [
        d
        for d in pack["supporting_documents"]
        if d["document_kind"] != "wiki" or identity(d) not in removed
    ]
    assert not any(d.get("memory_id") in stale for d in pack["supporting_documents"])
    if removed:
        pack["coverage"]["wiki_deduplicated"] = len(removed)
    _budget(pack)
    assert pack["budget"]["used"] == len(canonical(ContextPack.model_validate(pack)))
    assert pack["mandatory_constraints"] == reply["mandatory_constraints"]
    return pack


def replay(root):
    baseline = Path(__file__).resolve().parents[1] / "docs/evidence/development-g5.jsonl"
    totals = Counter()
    for line in baseline.read_bytes().splitlines():
        row = json.loads(line)
        if row["arm"] != "B":
            continue
        path = root / str(row["task"]) / "client.jsonl"
        events = map(json.loads, path.read_bytes().splitlines())
        reply = next(e["reply"] for e in events if e["tool"] == "context_get" and e["success"])
        assert digest(reply) == row["context"]["response"]
        assert len(canonical(reply)) == row["context"]["bytes"]
        projected = project(reply)
        counts = dict(
            original_bytes=len(canonical(reply)),
            projected_bytes=len(canonical(projected)),
            original_sections=len(reply["wiki_context"]),
            remaining_sections=len(projected["wiki_context"]),
            stale_lessons_removed=len(reply["lessons"]) - len(projected["lessons"]),
            rules_preserved=len(projected["mandatory_constraints"]),
            original_parents=len(reply["supporting_documents"]),
            remaining_parents=len(projected["supporting_documents"]),
        )
        print(json.dumps({"task": row["task"], **counts}, sort_keys=True))
        totals.update(counts)
        totals["responses"] += 1
    assert totals["responses"] == 10
    print(json.dumps({"kind": "offline_projection", **totals}, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm_b", type=Path)
    replay(parser.parse_args().arm_b)
