"""Evaluator-owned minimum runner. Only source bytes and the fixed approved test are inputs.

This process has neither the reference fixes nor the hidden checks in its request. The only
place a model edit is executed is the same unprivileged, read-only sandbox used by the probe.
"""

import ast
import hashlib
import json
import sys
import time
from pathlib import Path

from cairn.claims import TestBatch
from cairn.probes import isolated, sandbox

BUILTINS = {
    "abs",
    "all",
    "any",
    "bool",
    "dict",
    "divmod",
    "enumerate",
    "filter",
    "int",
    "len",
    "list",
    "map",
    "max",
    "min",
    "next",
    "range",
    "reversed",
    "round",
    "set",
    "sorted",
    "str",
    "sum",
    "tuple",
    "zip",
}
METHODS = {
    "count",
    "endswith",
    "find",
    "fromkeys",
    "index",
    "join",
    "lower",
    "lstrip",
    "partition",
    "removeprefix",
    "removesuffix",
    "replace",
    "rstrip",
    "split",
    "startswith",
    "strip",
    "upper",
    "zfill",
}
EXPRESSIONS = (
    ast.Return,
    ast.BinOp,
    ast.BoolOp,
    ast.UnaryOp,
    ast.Compare,
    ast.IfExp,
    ast.List,
    ast.Set,
    ast.Tuple,
    ast.Dict,
    ast.Subscript,
    ast.Slice,
    ast.Name,
    ast.Constant,
    ast.GeneratorExp,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.comprehension,
    ast.Attribute,
    ast.Call,
    ast.keyword,
    ast.Load,
    ast.Store,
    ast.cmpop,
    ast.boolop,
    ast.unaryop,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.FloorDiv,
    ast.Div,
    ast.Mod,
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def admit(original, changed):
    """Allow a single short return expression and no changes to the surrounding module."""
    if len(changed) > 1024 or not changed.startswith(
        original.split(b"return ", 1)[0] + b"return "
    ):
        return False
    try:
        module = ast.parse(changed.decode("utf8"))
        (function,) = module.body
        if not isinstance(function, ast.FunctionDef) or len(function.body) != 1:
            return False
        (body,) = function.body
        if not isinstance(body, ast.Return) or body.value is None:
            return False
        names = {arg.arg for arg in function.args.args}
        nodes = list(ast.walk(body))
        names.update(
            n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
        )
        if len(nodes) > 128:
            return False
        for node in nodes:
            if not isinstance(node, EXPRESSIONS):
                return False
            if isinstance(node, ast.Name) and node.id not in names | BUILTINS:
                return False
            if isinstance(node, ast.Attribute) and node.attr not in METHODS:
                return False
            if isinstance(node, ast.Call) and not (
                isinstance(node.func, ast.Attribute)
                or isinstance(node.func, ast.Name)
                and node.func.id in BUILTINS
            ):
                return False
            if isinstance(node, ast.Constant) and len(repr(node.value)) > 64:
                return False
    except (SyntaxError, ValueError, UnicodeError, RecursionError):
        return False
    return True


def observe(repo, files, selector, cases):
    run = isolated(
        sandbox(repo),
        files,
        dict(adapter="pytest_minimum", selectors=[selector]),
        time.monotonic() + 30,
    )
    if not isinstance(run, TestBatch) or not run.collection_ok or run.exit_code not in (0, 1):
        raise ValueError("No complete test observation")
    results = [x.status for x in run.outcomes]
    if (
        run.owners != (0,) * len(cases)
        or {x.case for x in run.outcomes} != set(cases)
        or any(x not in {"passed", "failed"} for x in results)
        or (run.exit_code == 0) != ("failed" not in results)
    ):
        raise ValueError("Instance or observation mismatch")
    return dict(
        total=len(results), passed=results.count("passed"), failed=results.count("failed")
    )


def minimum(config, repo, body):
    source = config["entry"]
    original = config["initial"].encode("utf8")
    if not admit(original, body):
        raise ValueError("Unexpected source")
    if config["action"] == "edit":
        return {"admitted": True}
    target = config["minimum"]
    test = target["test"]
    data = (repo / test["path"]).read_bytes()
    if sha(data) != test["content_sha256"]:
        raise ValueError("Test source changed")
    files = {"app/__init__.py": b"", source: body, test["path"]: data}
    selector = test["path"] + "::" + test["symbol"]
    return observe(repo, files, selector, target["expected_cases"])


if __name__ == "__main__":
    cfg = json.loads(sys.stdin.buffer.read(65536))
    print(json.dumps(minimum(cfg, Path.cwd(), cfg["source"].encode("utf-8"))))
