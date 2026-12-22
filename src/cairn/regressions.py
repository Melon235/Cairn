"""Help turn a verified lesson gap into an observable regression.

A host may link one new pytest definition to a gap. Source locations and paired
outcomes are review aids. They never certify an assertion or change a receipt.
"""

import ast
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .checks import CheckObservation, CheckScope, TestLocator
from .entrypoints import _tree
from .models import Commit, Digest, Id, Model, RelativePath
from .safety import digest


class RegressionProbe(Model):
    memory_id: Id
    record_version: Digest
    check_id: Id
    test: TestLocator
    baseline: CheckObservation | None = None
    current: CheckObservation | None = None

    @model_validator(mode="after")
    def pytest_node(self) -> "RegressionProbe":
        t = self.test
        if t.runner != "pytest" or not t.path.endswith(".py") or not t.symbol.isidentifier():
            raise ValueError("specify a single top-level pytest function")
        return self


class AssertionLocation(Model):
    test: TestLocator
    line: int
    kind: Literal["comparison", "condition", "raises"]


Step = Literal[
    "WRITE_TEST",
    "REVIEW_SOURCE",
    "CHECK_ASSERTION",
    "RUN_BASELINE",
    "RUN_CURRENT",
    "CHECK_BASELINE",
    "CHECK_CURRENT",
    "CHECK_CASES",
    "NO_DIFFERENCE",
    "REVIEW_DIFFERENCE",
]


class AssertionPlan(Model):
    check_id: Id
    test: TestLocator | None = None
    assertion: AssertionLocation | None = None
    step: Step
    changed_cases: tuple[Digest, ...] = ()


class RegressionFiles(Model):
    files: dict[RelativePath, Digest] = Field(min_length=1, max_length=32)
    probes: tuple[RegressionProbe, ...] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def unique(self) -> "RegressionFiles":
        names = {(p.memory_id, p.check_id) for p in self.probes}
        tests = {(p.test.path, p.test.symbol) for p in self.probes}
        if len(names) != len(self.probes) or len(tests) != len(self.probes):
            raise ValueError("one explicit test per distinct lesson gap")
        if any(not path.endswith(".py") for path in self.files) or any(
            self.files.get(p.test.path) != p.test.content_sha256 for p in self.probes
        ):
            raise ValueError("include the exact test files used for both versions")
        return self


def baseline_fingerprint(head: Commit, files: Mapping[str, str]) -> str:
    """Identity of a clean HEAD with only the specified test files overlaid."""
    return digest({"head_commit": head, "tests": dict(files)})


_COMPARISONS = frozenset(
    "assertEqual assertNotEqual assertIs assertIsNot assertIn assertNotIn "
    "assertLess assertLessEqual assertGreater assertGreaterEqual assertAlmostEqual "
    "assertCountEqual assertListEqual assertDictEqual assertSetEqual assertSequenceEqual "
    "assertRegex assertNotRegex assertIsInstance assertNotIsInstance".split()
)
_CONDITIONS = frozenset({"assertTrue", "assertFalse", "assertIsNone", "assertIsNotNone"})


def _self_assert(call: ast.Call) -> bool:
    return (
        isinstance(call.func, ast.Attribute)
        and isinstance(call.func.value, ast.Name)
        and call.func.value.id == "self"
    )


def assertion_location(root: Path, test: TestLocator) -> AssertionLocation | None:
    """Return a line to inspect, never source text, values, or nested helper checks."""
    if test.runner not in {"pytest", "unittest"} or not test.path.endswith(".py"):
        return None
    parsed = _tree(root / test.path, 256 * 1024)
    if parsed is None or parsed[1] != test.content_sha256:
        return None
    owner, _, name = test.symbol.rpartition(".")
    container = parsed[0].body
    if owner:
        parents = [n for n in container if isinstance(n, ast.ClassDef) and n.name == owner]
        if len(parents) != 1:
            return None
        container = parents[0].body
    elif test.runner == "unittest":
        return None
    definitions = (ast.FunctionDef, ast.AsyncFunctionDef)
    functions = [
        node for node in container if isinstance(node, definitions) and node.name == name
    ]
    if len(functions) != 1:
        return None
    todo: list[ast.AST] = list(reversed(functions[0].body))
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Assert) and not isinstance(node.test, ast.Constant):
            return AssertionLocation(
                test=test,
                line=node.lineno,
                kind="comparison" if isinstance(node.test, ast.Compare) else "condition",
            )
        if owner and isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            call = node.value
            if isinstance(call.func, ast.Attribute) and _self_assert(call):
                method = call.func.attr
                count = 2 if method in _COMPARISONS else 1 if method in _CONDITIONS else 0
                if (
                    count
                    and len(call.args) >= count
                    and any(not isinstance(arg, ast.Constant) for arg in call.args[:count])
                ):
                    return AssertionLocation(
                        test=test,
                        line=node.lineno,
                        kind="comparison" if count == 2 else "condition",
                    )
        if isinstance(node, ast.With):
            for item in node.items:
                expr = item.context_expr
                if (
                    isinstance(expr, ast.Call)
                    and isinstance(expr.func, ast.Attribute)
                    and expr.args
                    and (
                        (
                            test.runner == "pytest"
                            and expr.func.attr == "raises"
                            and isinstance(expr.func.value, ast.Name)
                            and expr.func.value.id == "pytest"
                        )
                        or (
                            owner
                            and _self_assert(expr)
                            and expr.func.attr in {"assertRaises", "assertRaisesRegex"}
                        )
                    )
                ):
                    return AssertionLocation(test=test, line=expr.lineno, kind="raises")
        todo.extend(reversed(list(ast.iter_child_nodes(node))))
    return None


def _usable(r: CheckObservation, scope: CheckScope, test: TestLocator) -> bool:
    return (
        r.origin == "session"
        and r.scope == scope
        and r.test == test
        and bool(r.outcomes)
        and len({o.case for o in r.outcomes}) == len(r.outcomes)
        and all(o.status in {"passed", "failed"} for o in r.outcomes)
        and r.exit_code == int(any(o.status == "failed" for o in r.outcomes))
    )


def contrast(
    root: Path, probe: RegressionProbe, scope: CheckScope, baseline: CheckScope, *, fresh: bool
) -> AssertionPlan:
    location = assertion_location(root, probe.test) if fresh else None

    def plan(step: Step, changed: tuple[str, ...] = ()) -> AssertionPlan:
        return AssertionPlan(
            check_id=probe.check_id,
            test=probe.test,
            assertion=location,
            step=step,
            changed_cases=changed,
        )

    if not fresh:
        return plan("REVIEW_SOURCE")
    if location is None:
        return plan("CHECK_ASSERTION")
    left, right = probe.baseline, probe.current
    if right and (not _usable(right, scope, probe.test) or right.exit_code != 0):
        return plan("CHECK_CURRENT")
    if not left:
        return plan("RUN_BASELINE")
    if not _usable(left, baseline, probe.test):
        return plan("CHECK_BASELINE")
    if not right:
        return plan("RUN_CURRENT")
    if left.evidence_sha256 == right.evidence_sha256 or {v.case for v in left.outcomes} != {
        v.case for v in right.outcomes
    }:
        return plan("CHECK_CASES")
    changed = tuple(o.case for o in left.outcomes if o.status == "failed")
    if not changed:
        return plan("NO_DIFFERENCE")
    return plan("REVIEW_DIFFERENCE", changed)
