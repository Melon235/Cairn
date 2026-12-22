"""Review and capture only historical evidence from the isolated ancestor-only tree."""

import json
import os
import re
import sys
from pathlib import Path

from cairn.binding import load
from cairn.dsh_faults import FaultReview, prepare
from cairn.dsh_history import _log
from cairn.dsh_search import terms
from cairn.models import Relation
from cairn.pages import WikiChange
from cairn.safety import canonical, scan
from cairn.service import MemoryService

ROOT = Path(__file__).resolve().parent
QUESTIONS = ("22025", "22040")


def contents(path):
    return json.loads(path.read_bytes())


def candidates(checkout, head, task):
    # Only words in the public problem are considered. No test labels, answer files or verdicts.
    query = set(terms(task)) - {"django", "tests", "model", "query", "list", "keep"}
    rows = []
    for i, (commit, title, changed) in enumerate(_log(checkout, head, 1800)):
        if not re.search(r"\b(?:fixed|fix|fixes|regression|bug|failure|crash)\b", title, re.I):
            continue
        if len(changed) > 24:
            continue
        code = [p for p in changed if p.startswith("django/") and p.endswith(".py")]
        tests = [p for p in changed if p.startswith("tests/") and p.endswith(".py")]
        if not code or not tests:
            continue
        overlap = query & set(terms(title))
        if not overlap:
            continue
        item = dict(
            commit=commit, title=title, code=code, tests=tests, matched=sorted(overlap), depth=i
        )
        scan(canonical(item))
        rows.append(item)
    return sorted(rows, key=lambda r: (-len(r["matched"]), r["depth"]))


def capture(home, source, entries, options):
    head = source["start"]
    pg = contents(home.parents[1] / "pg.json")["pg"]
    assert pg.startswith("postgresql://postgres:") and "@127.0.0.1:" in pg
    service = MemoryService(
        load(home / "private/config.json"), dsn=pg + "dsh_source_" + home.name
    )
    repeat = contents(home / "reimport.json")
    state = service.read()
    assert state.code.head_commit == head and not state.code.dirty
    assert len(entries) <= 2 and len({d["commit"] for d in entries}) == len(entries)
    # Pin the exact original revision even on recovery after a partial capture.
    revision = repeat["memory_revision"]
    catalog = {
        r.title: r for r in state.view.records.values() if r.kind == "IMPLEMENTATION_FACT"
    }
    lookup = {i["commit"]: i for i in options}
    actions = []
    for data in entries:
        reviewed = FaultReview.model_validate(data)
        hit = lookup[reviewed.commit]
        assert reviewed.code_path in hit["code"] and reviewed.test_path in hit["tests"]
        assert reviewed.runner == "unittest"
        req = prepare(service, reviewed)
        (action,) = req.operations
        fact = catalog[reviewed.code_path]
        link = Relation(type="implemented_by", target_id=fact.memory_id, source_ids=["cause"])
        record = action.record.model_copy(update={"relations": (link,)})
        wiki = WikiChange(
            page_id="history-" + reviewed.commit[:16],
            op="create",
            title=hit["title"][:180],
            kind="lesson",
            scope=action.record.scope,
            sections=[
                dict(
                    section_id="regression",
                    title=reviewed.test_symbol,
                    body=reviewed.exercise + " → " + reviewed.expected,
                )
            ],
            references=[dict(operation_index=0, source_ids=["cause", "regression"])],
        )
        enriched = req.model_copy(
            update={
                "expected_memory_revision": revision,
                "operations": (action.model_copy(update={"record": record}),),
                "wiki_changes": (wiki,),
            }
        )
        enriched = type(req).model_validate(enriched.model_dump())
        receipt = service.capture(enriched)
        revision = receipt.memory_revision
        assert service.change_get(req.idempotency_key).receipt_id == receipt.receipt_id
        assert receipt.knowledge_effect == "UPDATED" and len(receipt.accepted_ids) == 1
        assert service.capture(enriched).receipt_id == receipt.receipt_id
        actions.append(
            dict(
                commit=reviewed.commit,
                depth=hit["depth"],
                receipt=receipt.receipt_id,
                record=receipt.accepted_ids[0],
                page=wiki.page_id,
            )
        )
    published = service.read()
    assert published.revision == revision
    assert len(published.view.records) == repeat["records"] + len(entries)
    assert all(published.wiki[e["page"]].published_page for e in actions)
    result = dict(
        start_revision=repeat["memory_revision"],
        revision=published.revision,
        lessons=actions,
        records=len(published.view.records),
        published_pages=len(published.wiki),
    )
    target = home / "material.json"
    if target.exists():
        assert contents(target) == result
    else:
        with target.open("x") as out:
            print(json.dumps(result, sort_keys=True, indent=2), file=out)
    print(
        home.name,
        "verified records",
        result["records"],
        "reviewed lessons",
        len(actions),
        flush=True,
    )


def main():
    if not __debug__ or sys.argv[1:] not in (["list"], ["capture"]):
        sys.exit("Use list or capture with a fresh local snapshot")
    os.umask(0o077)
    work = Path(os.environ["W"]).resolve()
    assert work.parent == ROOT.parents[2] / ".runtime" and work.name.startswith("dsh-memory-")
    for q in QUESTIONS:
        home = work / "cases" / q
        source = contents(home / "origin.json")
        task = contents(ROOT.parent / "dsh_pr/cases.json")[q]["task"]
        choices = candidates(home / "base", source["start"], task)
        if sys.argv[1] == "list":
            print(q, len(choices))
            for item in choices[:30]:
                print(item["depth"], item["commit"][:12], item["matched"], item["title"])
        else:
            capture(home, source, contents(ROOT / "lessons.json")[q], choices)


if __name__ == "__main__":
    main()
