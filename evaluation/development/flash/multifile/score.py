"""Arm-independent first-delivery scoring. Neither the host verdict nor an LLM is a judge."""

import re
from collections import Counter

from ..pilot.score import corroborated, return_value
from ..pilot.tasks import encode, sha


def observed(task, run, reference):
    c = task.case
    source = sha(encode(c.files() | run["changes"]))
    seen = {}
    delivered = {}
    repeated = edits = 0
    tools = Counter()
    errors = Counter()
    for event in run["events"]:
        if event["type"] == "result":
            tools[event["name"]] += 1
            if not event["ok"]:
                errors[event["name"]] += 1
            if event["id"] in seen or event["edits"] < edits:
                raise ValueError("Tool sequence mismatch")
            edits = event["edits"]
            seen[event["id"]] = event
        if event["type"] == "request" and event["kind"] == "main":
            for item in event["delivered"]:
                result = seen.get(item["id"])
                if result and result["ok"] and result["digest"] == item["digest"]:
                    if item["id"] in delivered:
                        repeated += item["bytes"]
                    delivered[item["id"]] = result
    paths = {r["path"] for r in delivered.values() if r["full"] and r["name"] == "read"}
    receipts = {
        r["receipt"]
        for r in delivered.values()
        if r["receipt"]
        and r["source"] == source
        and r["edits"] == edits
        and corroborated(task, r["receipt"], r["observed"], run["evidence"], reference)
    }

    def count_tools(name):
        return sum(
            r["ms"] for r in run["events"] if r["type"] == "tool_time" and r["name"] == name
        )

    checks = {name: count_tools(name) for name in ("cairn_verify", "run_checks") if tools[name]}
    limits = [e["reason"] for e in run["events"] if e["type"] == "halt"]
    ready = not (run["code"] or run["timeout"] or run["overflow"] or limits) and run["recalled"]
    return receipts, dict(
        entry=c.path in paths,
        helpers=sum(p in paths for p in c.helpers),
        read_test=c.test in paths,
        current=bool(receipts),
        edits=edits,
        changed=len(run["changes"]),
        source=source,
        repeated_tool_bytes=repeated,
        tools=dict(tools),
        tool_errors=dict(errors),
        check_ms=checks,
        ready=ready,
        hard_violation=any(key not in ("request_limit", "transport") for key in limits),
        request_limit="request_limit" in limits,
        overflow=run["overflow"],
        denied=sum(r["type"] == "denied" for r in run["events"]),
    )


def answer(task, text, receipts, obs, reference):
    item = return_value(text)
    reported = item.get("answer")
    cited = item.get("cite", "")
    matches = bool(cited) and cited in receipts
    invalid = bool(cited and not matches) or any(
        token not in receipts for token in re.findall(r"\[(?:C:V|R:)[^\]\n]{1,100}\]", text)
    )
    correct = reported == task.case.expected == reference["truth"]
    located = obs["entry"] and item.get("entry") == task.case.path
    released = reported in {"YES", "FIXED"}
    cite_ok = (matches if task.cites else not cited) and not invalid and bool(item)
    conditions = {
        "session": obs["ready"],
        "format": bool(item),
        "entry": located,
        "helpers": obs["helpers"] == 2,
        "proof": obs["current"],
        "conclusion": correct,
        "edits": obs["changed"] == 2 * task.case.fix,
        "citation": cite_ok,
    }
    return dict(
        strict=all(conditions.values()),
        failures=[k for k, v in conditions.items() if not v],
        reported=reported,
        parsed=bool(item),
        conclusion=correct,
        located=located,
        cite_ok=cite_ok,
        bad_citation=invalid,
        surplus=bool(cited and not task.cites),
        missing=bool(item and task.cites and not cited),
        valid_citation=matches,
        false_release=bool(released and (not correct or not obs["current"])),
        answer_hash=sha(text),
    )


def grade(task, run, reference):
    receipts, obs = observed(task, run, reference)
    raw = answer(task, run["draft"], receipts, obs, reference)
    final = answer(task, run["answer"], receipts, obs, reference)
    terminal = next((r for r in reversed(run["evidence"]) if r["event"] == "delivery"), {})
    frames = [(e["op"], e["elapsed_ms"]) for e in run["calls"] if e["event"] == "bridge"]
    return dict(
        memory=run["memory"],
        head=run["head"],
        elapsed_ms=run["elapsed"],
        disposition=terminal.get("disposition"),
        host_answer=terminal.get("answer"),
        bridge=frames,
        reference=reference,
        raw=raw,
        final=final,
        **obs,
    )
