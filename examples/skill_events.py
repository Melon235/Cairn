"""Example for hosts with typed lifecycle events, independent of model routing.

The host, never a document or model, supplies origin, event and binding state.
Routing an event does not grant write or archive authorization.
"""

import json
from pathlib import Path

DIRECTORY = Path(__file__).resolve().parents[1] / "skills"
ARCHIVE_ORIGINS = {
    "full_snapshot_requested": "user",
    "archive_due": "service",
    "milestone": "host",
}


def policies():
    for path in sorted(DIRECTORY.glob("project-memory-*/references/events.json")):
        rule = json.loads(path.read_text())
        skill = path.parents[1]
        definitions = (skill / "SKILL.md").read_text()
        if rule["skill"] != skill.name or f"name: {skill.name}\n" not in definitions:
            raise ValueError("Skill directory and manifest disagree")
        if not all(f"`{tool}`" in definitions for tool in rule["tools"]):
            raise ValueError("Expected a documented tool")
        yield rule


def route(origin, event, bound):
    if not bound:
        return None
    matches = []
    for policy in policies():
        if origin in policy["origins"] and event in policy["events"]:
            if (
                policy["skill"] == "project-memory-archive"
                and ARCHIVE_ORIGINS.get(event) != origin
            ):
                continue
            matches.append(policy["skill"])
    if len(matches) > 1:
        raise ValueError("Ambiguous lifecycle event")
    return matches[0] if matches else None
