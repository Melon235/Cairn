"""Operator-only module checks and independent, packaged JSON-lines acceptance."""

import time
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import Field, JsonValue, model_validator

from .artifacts import MAX_MEMBERS, MAX_SOURCE, WORKER, package, run_artifact
from .binding import Binding
from .checks import CheckTarget
from .claims import Group, PlanInput, PolicyManifest, Private, TestBatch, inside
from .code import snapshot
from .dsh_assess import read_private_policy
from .errors import CairnError, require
from .models import Id, RelativePath
from .probes import (
    MAX_WORKSPACE,
    collect_python,
    isolated,
    prepare,
    runtime_identity,
    sandbox,
    selectors,
)
from .safety import canonical, digest, sha


class Module(Private):
    key: Id
    roots: tuple[RelativePath, ...] = Field(min_length=1, max_length=8)
    tests: tuple[RelativePath, ...] = Field(min_length=1, max_length=8)
    minimum: tuple[CheckTarget, ...] = Field(min_length=1, max_length=8)


class Example(Private):
    key: Id
    request: dict[str, JsonValue]
    expected: dict[str, JsonValue]


class ReleasePolicy(Private):
    schema_version: Literal[1] = Field(alias="schema")
    project_id: Id
    workspace_id: Id
    package_roots: tuple[RelativePath, ...] = Field(min_length=1, max_length=8)
    modules: tuple[Module, ...] = Field(min_length=1, max_length=16)
    examples: tuple[Example, ...] = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if "__main__.py" not in self.package_roots:
            raise ValueError("zipapp requires a root entry")
        if len({x.key for x in self.examples}) != len(self.examples):
            raise ValueError("duplicate example")
        if len({m.key for m in self.modules}) != len(self.modules):
            raise ValueError("duplicate module")
        for m in self.modules:
            if not all(inside(path, self.package_roots) for path in m.roots):
                raise ValueError("module is outside the product")
            if any(inside(t, self.package_roots) for t in m.tests) or any(
                inside(p, m.tests) for p in self.package_roots
            ):
                raise ValueError("test and production roots must be disjoint")
            if len({c.key for c in m.minimum}) != len(m.minimum):
                raise ValueError("duplicate minimum")
            for check in m.minimum:
                if (
                    check.test.runner != "pytest"
                    or not check.expected_cases
                    or not inside(check.test.path, m.tests)
                ):
                    raise ValueError("unapproved test")
        return self


def module_status(
    batch: TestBatch | None, cases: list[set[str]]
) -> Literal["PASSED", "FAILED", "INCOMPLETE"]:
    if (
        not batch
        or not batch.collection_ok
        or not cases
        or not all(cases)
        or len(batch.outcomes) != len(batch.owners)
    ):
        return "INCOMPLETE"
    missing = [set(c) for c in cases]
    for item, owner in zip(batch.outcomes, batch.owners, strict=True):
        if not 0 <= owner < len(cases) or item.case not in missing[owner]:
            return "INCOMPLETE"
        missing[owner].remove(item.case)
    if any(missing) or any(o.status not in ("passed", "failed") for o in batch.outcomes):
        return "INCOMPLETE"
    if any(o.status == "failed" for o in batch.outcomes):
        return "FAILED"
    return "PASSED" if batch.exit_code == 0 else "INCOMPLETE"


def _observe(
    box: Path,
    files: dict[str, bytes],
    job: dict[str, Any],
    cases: list[set[str]],
    deadline: float,
) -> str:
    try:
        result = isolated(box, files, job, min(deadline, time.monotonic() + 30))
    except (ValueError, TimeoutError):
        return "INCOMPLETE"
    return module_status(result if isinstance(result, TestBatch) else None, cases)


def _product(
    box: Path, blob: bytes, examples: tuple[Example, ...], deadline: float
) -> dict[str, Any]:
    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        result = run_artifact(
            box,
            blob,
            [("current", [e.request for e in examples])],
            timeout=min(remaining, 30),
        )
        failed = [
            e.key
            for e, value in zip(examples, result, strict=True)
            if canonical(value) != canonical(e.expected)
        ]
    except (CairnError, ValueError, TimeoutError, RecursionError):
        return {"status": "INCOMPLETE", "checked": 0}
    return {
        "status": "FAILED" if failed else "PASSED",
        "checked": len(result),
        "failed": failed,
    }


def _manifest(module: Module, bound: Binding) -> PolicyManifest:
    keys = tuple(c.key for c in module.minimum)
    group = Group(
        id=module.key, adapter="pytest_minimum", endpoint_id="pytest_v1", minimum_keys=keys
    )
    return PolicyManifest.model_validate(
        {
            "schema": 1,
            "policy_id": module.key,
            "project_id": bound.project_id,
            "workspace_id": bound.workspace_id,
            "execution_mode": "isolated",
            "roots": module.roots,
            "test_roots": module.tests,
            "probe_groups": (group,),
        }
    )


def _runtime(repo: Path, manifest: PolicyManifest) -> str:
    return digest([runtime_identity(repo, manifest), sha(WORKER.read_bytes())])


def release(
    bound: Binding, policy_path: Path, expected: str, *, validate_only: bool = False
) -> dict[str, Any]:
    """Evaluate a single frozen snapshot. Never copy a previous turn's CHECKED disposition."""
    repo = bound.repo
    require(Path.cwd().resolve() == repo)
    raw = read_private_policy(policy_path, repo, expected)
    policy = ReleasePolicy.model_validate_json(raw)
    require((policy.project_id, policy.workspace_id) == (bound.project_id, bound.workspace_id))
    bound.workspace()
    revision = bound.store.head()
    code = snapshot(repo)
    box = sandbox(repo)
    runtime_policy = _manifest(policy.modules[0], bound)
    runtime = _runtime(repo, runtime_policy)
    roots = (*policy.package_roots, *sorted({p for m in policy.modules for p in m.tests}))
    frozen = collect_python(repo, roots, MAX_MEMBERS + 4096, MAX_SOURCE + MAX_WORKSPACE)
    members = {k: v for k, v in frozen.items() if inside(k, policy.package_roots)}
    require(all(any(inside(k, (p,)) for k in frozen) for p in roots))
    modules = []
    deadline = time.monotonic() + 120
    for module in policy.modules:
        manifest = _manifest(module, bound)
        group = manifest.probe_groups[0]
        request = PlanInput(
            task="Release",
            head=code.head_commit,
            snapshot=code.fingerprint,
            revision=revision,
            minimum=module.minimum,
        )
        selected = {k: v for k, v in frozen.items() if inside(k, module.roots + module.tests)}
        require(len(selected) <= 512 and sum(map(len, selected.values())) <= MAX_WORKSPACE)
        job = prepare(group, request, manifest, selected)
        cases = list(selectors(group, request, manifest).values())
        if validate_only:
            continue
        modules.append(
            {
                "key": module.key,
                "files": len(selected),
                "input": digest([job, {k: sha(v) for k, v in selected.items()}]),
                "status": _observe(box, selected, job, cases, deadline),
            }
        )
    if validate_only:
        return {"schema": 1, "policy_sha256": expected, "configuration_only": True}
    artifact = package(members)
    product = _product(box, artifact, policy.examples, deadline)
    require(
        snapshot(repo).fingerprint == code.fingerprint
        and frozen
        == collect_python(repo, roots, MAX_MEMBERS + 4096, MAX_SOURCE + MAX_WORKSPACE)
        and _runtime(repo, runtime_policy) == runtime
        and bound.store.head() == revision
        and read_private_policy(policy_path, repo, expected) == raw,
        "REVISION_CONFLICT",
    )
    states = {product["status"], *(s["status"] for s in modules)}
    disposition = (
        "PASSED" if states == {"PASSED"} else "BLOCKED" if "FAILED" in states else "UNCONFIRMED"
    )
    return {
        "schema": 1,
        "disposition": disposition,
        "policy_sha256": expected,
        "head": code.head_commit,
        "snapshot": code.fingerprint,
        "revision": revision,
        "runtime": runtime,
        "modules": modules,
        "artifact_sha256": sha(artifact),
        "members": len(members),
        "product": product,
    }
