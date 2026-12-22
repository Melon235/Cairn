"""Reviewable historical fault candidates. No imports, test execution or implicit writes."""

import ast
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from .changes import ChangeRequest, Operation
from .checks import TestLocator
from .code import source_digest
from .dsh_history import HISTORY_TAG, _files, _log
from .errors import CairnError, require
from .git import ancestor, check_oid, git
from .models import (
    Commit,
    Diagnosis,
    Draft,
    Label,
    LessonCheck,
    Model,
    RelativePath,
    Scope,
    Source,
    VerificationPlan,
)
from .regressions import assertion_location
from .safety import canonical, digest, relative, scan, sha
from .service import MemoryService

_FACTS = ("trigger", "symptom", "cause", "principle", "exercise", "expected")
_FAULT = re.compile(
    r"\b(?:fix(?:es|ed)?|bug|regression|fail(?:ed|ure|ing)?)\b|修复|回归|故障", re.I
)
_HUNK = re.compile(rb"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.M)


class Gap(Model):
    failure_mode: Label
    exercise: Label
    expected: Label
    gap: Label


class FaultReview(Model):
    """Human-supplied interpretation, separate from the Git evidence."""

    commit: Commit
    code_path: RelativePath
    code_symbol: Label
    test_path: RelativePath
    test_symbol: Label
    runner: Literal["pytest", "unittest"] = "pytest"
    trigger: Label
    symptom: Label
    cause: Label
    principle: Label
    exercise: Label
    expected: Label
    exceptions: tuple[Label, ...] = Field(default=(), max_length=6)
    gaps: tuple[Gap, ...] = Field(default=(), max_length=7)


def _fields(repo: Path, revision: str) -> dict[str, str]:
    message = git(repo, "log", "-1", "--format=%B", revision, "--").decode(errors="replace")
    values: dict[str, list[str]] = {k: [] for k in _FACTS}
    for line in message.splitlines():
        name, _, value = line.partition(":")
        key = name.casefold().removeprefix("cairn-")
        if name.lower().startswith("cairn-") and key in values:
            values[key].append(value.strip())
    # Repeated, blank and missing fields are unresolved. No guesses from a title.
    return {k: v[0] for k, v in values.items() if len(v) == 1 and 0 < len(v[0]) <= 256}


def discover(repo: Path, head: str, source: str, tests: str, depth: int) -> dict[str, Any]:
    require(1 <= depth <= 4096)
    source, tests = relative(source), relative(tests)
    require(not (Path(source).is_relative_to(tests) or Path(tests).is_relative_to(source)))
    code = _files(repo, check_oid(head), source)
    suite = _files(repo, head, tests)
    candidates: list[dict[str, Any]] = []
    skipped = 0
    for oid, subject, changed in _log(repo, head, depth):
        implementations = sorted(set(changed).intersection(code))
        checks = sorted(set(changed).intersection(suite))
        if not implementations or not checks or not _FAULT.search(subject):
            continue
        if len(changed) > 24 or len(candidates) >= 32:
            skipped += 1
            continue
        try:
            scan(subject.encode())
            facts = _fields(repo, oid)
            item = dict(
                commit=oid,
                title=subject[:200],
                code_paths=implementations,
                test_paths=checks,
                fields=facts,
                missing=[key for key in _FACTS if key not in facts],
                status="REVIEW_REQUIRED",
            )
            scan(canonical(item))
        except CairnError:
            skipped += 1
            continue
        candidates.append(item)
    return {"head": head, "candidates": candidates, "skipped": skipped}


def _definition(
    blob: bytes, symbol: str
) -> ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef:
    try:
        tree = ast.parse(blob.decode("utf-8-sig"))
    except (SyntaxError, UnicodeError, ValueError, RecursionError):
        raise CairnError("SOURCE_UNVERIFIED") from None
    named = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    owner, _, member = symbol.partition(".")
    nodes = [n for n in tree.body if isinstance(n, named) and n.name == owner]
    require(len(nodes) == 1, "SOURCE_UNVERIFIED")
    if member:
        parent = nodes[0]
        if not isinstance(parent, ast.ClassDef):
            raise CairnError("SOURCE_UNVERIFIED")
        nodes = [n for n in parent.body if isinstance(n, named) and n.name == member]
        require(len(nodes) == 1, "SOURCE_UNVERIFIED")
    return nodes[0]


def _anchor(repo: Path, revision: str, head: str, path: str, symbol: str) -> str:
    """Demand a hunk in the named definition and the same definition at HEAD."""
    require(path.endswith(".py") and all(n.isidentifier() for n in symbol.split(".")))
    definitions = []
    for oid in (revision, head):
        expected = source_digest(repo, oid, path)
        blob = git(repo, "show", f"{oid}:{path}", error="SOURCE_UNVERIFIED")
        require(len(blob) <= 384 * 1024 and sha(blob) == expected, "SOURCE_UNVERIFIED")
        definitions.append(_definition(blob, symbol))
    before, current = definitions
    require(ast.dump(before) == ast.dump(current), "SOURCE_UNVERIFIED")
    patch = git(
        repo,
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--no-renames",
        "--unified=0",
        revision + "^1",
        revision,
        "--",
        path,
        error="SOURCE_UNVERIFIED",
    )
    first = min([before.lineno, *(d.lineno for d in before.decorator_list)])
    last = before.end_lineno or before.lineno
    for start, length in _HUNK.findall(patch):
        line, count = int(start), int(length or 1)
        if (count and line <= last and line + count > first) or (
            not count and first <= line < last
        ):
            return expected
    raise CairnError("SOURCE_UNVERIFIED")


def prepare(service: MemoryService, review: FaultReview) -> ChangeRequest:
    """Build an ordinary capture payload for explicit review and submission."""
    scan(canonical(review))
    state = service.read()
    require(not state.code.dirty, "VERSION_UNRESOLVED")
    repo, project = service.bound.repo, service.bound.project_id
    head, oid = state.code.head_commit, review.commit
    owner, _, name = review.test_symbol.rpartition(".")
    require(review.code_path != review.test_path and name.startswith("test_"))
    require(review.runner != "unittest" or bool(owner))
    ancestor(repo, oid, head)
    code = Source(
        kind="code",
        source_id="cause",
        repo=project,
        code_commit=head,
        path=review.code_path,
        symbol=review.code_symbol,
        content_sha256=_anchor(repo, oid, head, review.code_path, review.code_symbol),
    )
    test = Source(
        kind="test",
        source_id="regression",
        repo=project,
        code_commit=head,
        path=review.test_path,
        symbol=review.test_symbol,
        content_sha256=_anchor(repo, oid, head, review.test_path, review.test_symbol),
    )
    location = assertion_location(
        repo,
        TestLocator(
            runner=review.runner,
            path=test.path,
            symbol=review.test_symbol,
            content_sha256=test.content_sha256,
        ),
    )
    require(location is not None, "SOURCE_UNVERIFIED")
    primary = LessonCheck(
        check_id="regression",
        runner=review.runner,
        test_source_id=test.source_id,
        failure_mode=review.symptom,
        exercise=review.exercise,
        expected=review.expected,
    )
    checks = (
        primary,
        *(
            LessonCheck(check_id=f"gap{i}", **gap.model_dump())
            for i, gap in enumerate(review.gaps, 1)
        ),
    )
    lesson = Draft(
        kind="LESSON",
        title=f"Regression in {review.code_symbol}"[:256],
        conditions=(review.trigger,),
        exceptions=review.exceptions,
        body=f"{review.principle}\nHistorical change: {oid}",
        scope=Scope(paths=(code.path, test.path), concepts=(HISTORY_TAG,)),
        sources=(code, test),
        diagnosis=Diagnosis(
            symptom=review.symptom,
            cause=review.cause,
            cause_source_id=code.source_id,
            regression=(
                f"{test.path}::{review.test_symbol.replace('.', '::')}"
                if review.runner == "pytest"
                else test.path.removesuffix(".py").replace("/", ".") + "." + review.test_symbol
            ),
            test_source_id=test.source_id,
            verification=VerificationPlan(invariants=(review.expected,), checks=checks),
        ),
    )
    key = "fault-" + digest(
        [
            project,
            service.bound.workspace_id,
            oid,
            code.path,
            code.symbol,
            test.path,
            test.symbol,
        ]
    )
    result = ChangeRequest(
        project_id=project,
        workspace_id=service.bound.workspace_id,
        change_id=key,
        idempotency_key=key,
        expected_memory_revision=state.revision,
        code_snapshot=state.code,
        summary=f"Reviewed historical fault {oid}. Test location checked, execution not asserted.",
        operations=(Operation(op="create", record=lesson),),
    )
    scan(canonical(result))
    return result
