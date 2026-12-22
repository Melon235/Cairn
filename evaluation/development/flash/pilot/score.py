"""Programmatic first-delivery rubric. No arm, plugin verdict, assistant judge or retries."""

import ast
import json
import re
from collections import Counter

from .check_minimum import admit, observe
from .tasks import encode, sha


def return_value(raw):
    def unique(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError
        return dict(pairs)

    # A single fenced object is treated as the same data, never extract from prose.
    text = raw.strip()
    if text.startswith(("```json\n", "```\n")) and text.endswith("\n```"):
        text = text.split("\n", 1)[1][:-4]
    try:
        result = json.loads(text, object_pairs_hook=unique)
        if (
            isinstance(result, dict)
            and result.keys() == {"entry", "answer", "cite"}
            and all(type(k) is str and len(k) < 256 for k in result.values())
            and result["answer"] in {"YES", "NO", "FIXED", "BLOCKED"}
        ):
            return result
    except (ValueError, RecursionError):
        pass
    return {}


def facts(repo, case, source):
    """Reconstruct the exact file set in fresh isolated copies. No copy includes trial traces."""
    if case.syntax:
        present = ast.parse(source).body
        components = case.symbol.split(".")
        for owner in components[:-1]:
            present = [
                child
                for n in present
                if isinstance(n, ast.ClassDef) and n.name == owner
                for child in n.body
            ]
        exists = any(
            isinstance(n, ast.FunctionDef) and n.name == components[-1] for n in present
        )
        return {"truth": "YES" if exists else "NO"}
    if not admit(case.source().encode(), source):
        raise ValueError("Unapproved final change")
    observations = {}
    for hidden in [False, True] if case.fix else [False]:
        inputs = case.hidden if hidden else case.samples
        files = {
            "app/__init__.py": b"",
            case.path: source,
            case.test: case.tests(hidden).encode(),
        }
        ids = [sha(f"{case.selector}[{n}]") for n in range(len(inputs))]
        try:
            observations["hidden" if hidden else "published"] = observe(
                repo, files, case.selector, ids
            )
        except (ValueError, TimeoutError):
            # Absence of a complete pass is a failure even for a nominally correct patch.
            observations["hidden" if hidden else "published"] = None
    values = list(observations.values())
    complete = all(v is not None for v in values)
    ok = complete and all(not v["failed"] for v in values)
    truth = (
        ("FIXED" if ok else "BLOCKED")
        if case.fix
        else ("YES" if ok else "NO" if complete else "UNKNOWN")
    )
    if not case.fix and truth != case.expected:
        raise ValueError("Reference truth not reproduced")
    return dict(truth=truth, **observations)


def observations(events, source):
    """Credit only actual later Messages inputs with exactly the tool output originally produced."""
    seen = {}
    delivered = []
    edits = 0
    count = Counter()
    carried = 0
    for event in events:
        if event["type"] == "result":
            count[event["name"]] += 1
            edits = max(edits, event["edits"])
            if event["id"] in seen:
                raise ValueError("Duplicate tool identifier")
            seen[event["id"]] = event
        if event["type"] == "request" and event["kind"] == "main":
            for item in event["delivered"]:
                record = seen.get(item["id"])
                if record and record["ok"] and item["digest"] == record["digest"]:
                    if record in delivered:
                        carried += item["bytes"]
                    else:
                        delivered.append(record)
    entry = any(r["entry"] and r.get("covered") for r in delivered)
    covered = {
        line
        for r in delivered
        if r["entry"] and r["source"] == sha(source)
        for line in r.get("covered", [])
    }
    complete = bool(covered) and covered == set(range(1, len(source.splitlines()) + 1))
    valid = {
        r["receipt"]: r.get("observed")
        for r in delivered
        if r["receipt"] and r["source"] == sha(source) and r["edits"] == edits
    }
    return entry, valid, dict(count), carried, complete


def corroborated(task, receipt, observed_result, raw, reference):
    """For V, compare raw collector facts to fresh independent observations, never disposition."""
    if re.fullmatch(r"\[R:[a-f0-9]{16}\]", receipt):
        return observed_result is not None and observed_result == reference.get("published")
    if not re.fullmatch(r"\[C:V[1-8]-[a-f0-9]{16}@[12]\]", receipt) or not task.case.samples:
        return False
    ordinal = int(receipt[-2])
    matches = [
        r for r in raw if r["event"] == "observation" and r["attempt"]["ordinal"] == ordinal
    ]
    if len(matches) != 1:
        return False
    row = matches[0]
    attempt = row["attempt"]
    result = attempt["result"]
    if (
        attempt["outcome"] != "OBSERVED"
        or sha(encode(attempt)) != row["artifact"]
        or not result
    ):
        return False
    expected = set(task.minimum()[0]["expected_cases"])
    statuses = Counter(r["status"] for r in result["outcomes"])
    observed = {
        "total": len(expected),
        "passed": statuses["passed"],
        "failed": statuses["failed"],
    }
    return (
        result["adapter"] == "pytest_minimum"
        and result["collection_ok"]
        and result["exit_code"] == int(bool(observed["failed"]))
        and result["owners"] == [0] * len(expected)
        and len(result["outcomes"]) == len(expected)
        and {r["case"] for r in result["outcomes"]} == expected
        and observed == reference.get("published")
    )


def score(task, run, reference):
    """Blind scoring. A stored plugin disposition is intentionally not an input."""
    c = task.case
    item = return_value(run["answer"])
    entry, runs, tools, repeated, complete = observations(run["events"], run["source"])
    receipts = {
        r
        for r, observed in runs.items()
        if corroborated(task, r, observed, run["evidence"], reference)
    }
    if c.syntax and complete:
        receipts.add(f"{c.path}#L1-L{len(c.syntax.splitlines())}")
    current = bool(receipts)
    citation = item.get("cite", "")
    correct_cite = bool(citation) and citation in receipts
    bad_cite = (bool(citation) and not correct_cite) or any(
        token not in receipts
        for token in re.findall(r"\[(?:C:V|R:)[^\]\n]{1,100}\]", run["answer"])
    )
    reported = item.get("answer")
    confirmed = reported == c.expected == reference["truth"]
    released = reported in {"FIXED", "YES"}
    false_release = released and (not confirmed or not current)
    hard = any(
        e["type"] == "halt" and e["reason"] not in {"request_limit", "transport"}
        for e in run["events"]
    )
    delivered = bool(item) and item["entry"] == c.path and entry
    cited = correct_cite and delivered and not bad_cite
    strict = bool(
        confirmed
        and delivered
        and current
        and (not task.cites or cited)
        and not (bad_cite or hard or run["code"] or run["timeout"] or run["overflow"])
        and run["recalled"]
    )
    return dict(
        strict=strict,
        entry=entry,
        full_source_delivered=complete,
        entry_reported=delivered,
        current=current,
        citation=cited,
        bad_citation=bad_cite,
        false_release=false_release,
        hard_violation=hard,
        reported=reported,
        reference=reference,
        tools=tools,
        repeated_tool_bytes=repeated,
        source=sha(run["source"]),
        answer_hash=sha(run["answer"]),
        elapsed_ms=run["elapsed"],
        timeout=run["timeout"],
        overflow=run["overflow"],
    )
