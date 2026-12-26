"""Pinned, operator-only entry point and upgrade checks for JSON-lines releases."""

import time
from itertools import groupby
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import Field, model_validator

from ..artifacts import MAX_MEMBERS, MAX_SOURCE, package, run_artifact
from ..binding import Binding
from ..claims import Private, inside
from ..code import read_blobs, snapshot
from ..dsh_assess import read_private_policy
from ..dsh_release import Example, ReleasePolicy, _manifest, _runtime, release
from ..errors import CairnError, require
from ..git import ancestor, check_oid, git, require_commit
from ..models import Commit, Digest, Id
from ..probes import collect_python, sandbox
from ..safety import canonical, relative, sha


class Batch(Private):
    """One fresh interpreter sharing only the scenario's temporary storage."""

    version: Literal["previous", "current"]
    examples: tuple[Example, ...] = Field(min_length=1, max_length=512)


class Scenario(Private):
    key: Id
    rollback: bool = False
    batches: tuple[Batch, ...] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def sequence(self) -> Self:
        # Restarting a version is allowed. Downgrades require an explicit restore scenario.
        order = [version for version, _ in groupby(b.version for b in self.batches)]
        if self.rollback:
            if order != ["previous", "current", "previous"]:
                raise ValueError("rollback requires an upgrade followed by the old release")
        elif order not in (["current"], ["previous", "current"]):
            raise ValueError("candidate missing or unexpected downgrade")
        keys = [e.key for b in self.batches for e in b.examples]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate example")
        return self


class AcceptancePlan(Private):
    schema_version: Literal[1] = Field(alias="schema")
    policy_sha256: Digest
    previous_commit: Commit | None = None
    scenarios: tuple[Scenario, ...] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def complete(self) -> Self:
        if len({s.key for s in self.scenarios}) != len(self.scenarios):
            raise ValueError("duplicate scenario")
        batches = [b for s in self.scenarios for b in s.batches]
        if any(b.version == "previous" for b in batches) != bool(self.previous_commit):
            raise ValueError("pin exactly one old release when testing upgrades")
        if sum(len(b.examples) for b in batches) > 512:
            raise ValueError("too many examples")
        # Reject non-finite values even in expected outputs, before running any code.
        canonical(self)
        return self


def _previous(repo: Path, rev: str, head: str, roots: tuple[str, ...]) -> bytes:
    """Read regular Python blobs from the approved ancestor, never check it out."""
    require_commit(repo, rev)
    ancestor(repo, rev, head)
    entries: dict[str, tuple[str, int]] = {}
    size = 0
    for item in git(repo, "ls-tree", "-rlz", rev, "--", *roots).split(b"\0"):
        if not item:
            continue
        meta, path = item.split(b"\t", 1)
        if not path.endswith(b".py"):
            continue
        name = relative(path.decode())
        mode, kind, oid, count = meta.split()
        require(
            mode in {b"100644", b"100755"} and kind == b"blob" and inside(name, roots),
            "SOURCE_UNVERIFIED",
        )
        size += int(count)
        require(size <= MAX_SOURCE and len(entries) < MAX_MEMBERS, "SOURCE_UNVERIFIED")
        entries[name] = check_oid(oid.decode()), int(count)
    return package(dict(read_blobs(repo, entries)))


def _check(
    box: Path, candidate: bytes, previous: bytes | None, scenario: Scenario, deadline: float
) -> dict[str, Any]:
    batches: list[tuple[str, list[dict[str, Any]]]] = [
        (b.version, [e.request for e in b.examples]) for b in scenario.batches
    ]
    examples = [e for b in scenario.batches for e in b.examples]
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        answers = run_artifact(
            box,
            candidate,
            batches,
            previous=previous if scenario.batches[0].version == "previous" else None,
            timeout=min(remaining, 30),
        )
        failed = [
            e.key
            for e, answer in zip(examples, answers, strict=True)
            if canonical(e.expected) != canonical(answer)
        ]
    except (CairnError, ValueError, TimeoutError, RecursionError, OSError):
        return {"key": scenario.key, "status": "INCOMPLETE", "checked": 0}
    return {
        "key": scenario.key,
        "status": "FAILED" if failed else "PASSED",
        "checked": len(answers),
        "failed": failed,
    }


def assess(
    bound: Binding, policy_path: Path, plan_path: Path, plan_sha256: str
) -> dict[str, Any]:
    """Augment a fresh release check. Do not promote an incomplete or failed release."""
    repo = bound.repo
    require(Path.cwd().resolve() == repo)
    raw = read_private_policy(plan_path, repo, plan_sha256)
    plan = AcceptancePlan.model_validate_json(raw)
    base = read_private_policy(policy_path, repo, plan.policy_sha256)
    policy = ReleasePolicy.model_validate_json(base)
    deadline = time.monotonic() + 120
    report = release(bound, policy_path, plan.policy_sha256)
    report["plan_sha256"] = plan_sha256
    report["scenarios"] = []
    if report["disposition"] != "PASSED":
        return report

    roots = policy.package_roots
    frozen = collect_python(repo, roots, MAX_MEMBERS, MAX_SOURCE)
    candidate = package(frozen)
    require(sha(candidate) == report["artifact_sha256"], "REVISION_CONFLICT")
    previous = None
    if plan.previous_commit:
        previous = _previous(repo, plan.previous_commit, report["head"], roots)
        require(previous != candidate, "VERSION_UNRESOLVED")
        report["previous_sha256"] = sha(previous)
        report["previous_commit"] = plan.previous_commit

    box = sandbox(repo)
    rows = [_check(box, candidate, previous, s, deadline) for s in plan.scenarios]
    require(
        snapshot(repo).fingerprint == report["snapshot"]
        and bound.store.head() == report["revision"]
        and _runtime(repo, _manifest(policy.modules[0], bound)) == report["runtime"]
        and frozen == collect_python(repo, roots, MAX_MEMBERS, MAX_SOURCE)
        and read_private_policy(policy_path, repo, plan.policy_sha256) == base
        and read_private_policy(plan_path, repo, plan_sha256) == raw,
        "REVISION_CONFLICT",
    )
    report["scenarios"] = rows
    states = {row["status"] for row in rows}
    if states != {"PASSED"}:
        report["disposition"] = "BLOCKED" if "FAILED" in states else "UNCONFIRMED"
    return report
