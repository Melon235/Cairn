"""Bounded, source-derived Python package bindings. No evaluation or import resolution."""

import ast
import io
import re
import tokenize
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .dsh_syntax import _definitions
from .safety import MAX_FILE

# Module facts remain line-addressable. These suffixes distinguish public
# package imports and explicit exports from definitions (and call targets).
MAX_LOCATOR_BYTES = 144
SYMBOL = re.compile(r"^([\w.]+):\d+(?: \[(?:constant|import [\w.]+|__all__(?: [\w.]+)?)\])?$")


@dataclass(frozen=True)
class BindingFact:
    name: str
    line: int
    origin: str | None
    declared: bool

    def encode(self) -> str:
        label = "__all__" if self.declared else "import"
        target = f" {self.origin}" if self.origin else ""
        return f"{self.name}:{self.line} [{label}{target}]"


def _names(tree: ast.Module) -> tuple[Counter[str], bool]:
    """Count possible writes also inside branches. Reject ambiguous bindings."""
    writes: Counter[str] = Counter()
    ambiguous = False
    stack: list[ast.AST] = list(tree.body)
    while stack:
        node = stack.pop()
        if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            writes[node.name] += 1
            # Defaults, bases and decorators can bind names in the outer scope.
            stack.extend(node.decorator_list)
            if isinstance(node, ast.ClassDef):
                stack.extend([*node.bases, *node.keywords])
            else:
                stack.append(node.args)
                if node.returns:
                    stack.append(node.returns)
            continue
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Store | ast.Del):
                writes[node.id] += 1
            elif node.id == "__all__":
                ambiguous = True  # includes append/extend, aliases, indexed writes
        if isinstance(node, ast.alias):
            writes[node.asname or node.name.partition(".")[0]] += 1
            ambiguous |= node.name == "*"
        if isinstance(node, ast.ExceptHandler | ast.MatchAs | ast.MatchStar) and node.name:
            writes[node.name] += 1
        if isinstance(node, ast.MatchMapping) and node.rest:
            writes[node.rest] += 1
        stack.extend(ast.iter_child_nodes(node))
    return writes, ambiguous


def _assignment(node: ast.stmt) -> tuple[str, ast.expr] | None:
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target, value = node.targets[0], node.value
    elif isinstance(node, ast.AnnAssign) and node.value is not None:
        target, value = node.target, node.value
    else:
        return None
    return (target.id, value) if isinstance(target, ast.Name) else None


def _bindings(tree: ast.Module) -> Iterator[tuple[str, int, str | None]]:
    for node in tree.body:
        if isinstance(node, ast.ImportFrom | ast.Import):
            prefix = ""
            if isinstance(node, ast.ImportFrom):
                if node.module == "__future__":
                    continue
                prefix = "." * node.level + (node.module + "." if node.module else "")
            for alias in node.names:
                if "." in alias.name and not alias.asname:
                    continue  # import a.b binds a, not b
                yield alias.asname or alias.name, alias.lineno, prefix + alias.name
        elif pair := _assignment(node):
            yield pair[0], node.lineno, None


def bindings(tree: ast.Module, path: str) -> Iterator[BindingFact]:
    """An implicit package import is a locator, never a claim about runtime API."""
    package = Path(path).name == "__init__.py"
    if not package and not any(
        (pair := _assignment(node)) and pair[0] == "__all__" for node in tree.body
    ):
        return
    writes, ambiguous = _names(tree)
    if ambiguous or writes["__all__"] > 1:
        return
    public = set()
    declared = bool(writes["__all__"])
    if declared:
        for node in tree.body:
            pair = _assignment(node)
            if not pair or pair[0] != "__all__":
                continue
            if not isinstance(pair[1], ast.List | ast.Tuple):
                return
            for item in pair[1].elts:
                if not isinstance(item, ast.Constant) or not isinstance(item.value, str):
                    return
                public.add(item.value)
        if not public:
            return
    for name, line, origin in _bindings(tree):
        if writes[name] != 1 or name == "__all__":
            continue
        if declared:
            if name not in public:
                continue
        elif not package or not origin or name.startswith("_"):
            continue
        yield BindingFact(name, line, origin, declared)


def parse_source(blob: bytes) -> ast.Module | None:
    """Bound extra parsing work on large Python sources, without executing the code."""
    if len(blob) > MAX_FILE:
        return None
    try:
        text = blob.decode("utf-8-sig")
        if len(blob) > 256 * 1024:
            # Prevent a short, adversarially dense expression or a generated
            # table from consuming an unbounded multiple of the blob budget.
            run = 0
            for count, token in enumerate(
                tokenize.generate_tokens(io.StringIO(text).readline), 1
            ):
                run = (
                    0
                    if token.type in (tokenize.NEWLINE, tokenize.NL)
                    or token.string in (",", ";")
                    else run + 1
                )
                if count > 200_000 or run > 2048:
                    return None
        return ast.parse(text)
    except (SyntaxError, UnicodeError, ValueError, RecursionError, tokenize.TokenError):
        return None


def _literal(value: ast.expr) -> bool:
    """Only static shapes. Do not compute, copy or stringify any value."""
    stack = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, ast.Constant) and node.value is not Ellipsis:
            continue
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.UAdd | ast.USub):
            if isinstance(node.operand, ast.Constant) and type(node.operand.value) in (
                int,
                float,
                complex,
            ):
                continue
        if isinstance(node, ast.Tuple | ast.List | ast.Set):
            stack.extend(node.elts)
        elif isinstance(node, ast.Dict):
            for key in node.keys:
                if key is None:  # dictionary unpacking
                    return False
                stack.append(key)
            stack.extend(node.values)
        else:
            return False
    return True


def symbol_groups(tree: ast.Module, path: str) -> tuple[list[str], list[str], list[str]]:
    definitions = [line for line, _ in _definitions(tree)]
    exported = list(bindings(tree, path))
    bound = {fact.name for fact in exported}
    constants = []
    candidates = [
        (pair[0], node.lineno, pair[1])
        for node in tree.body
        if (pair := _assignment(node))
        and pair[0].isupper()
        and not pair[0].startswith("__")
        and pair[0] not in bound
    ]
    if candidates:
        writes, _ = _names(tree)
        if not writes["*"]:
            for name, line, value in candidates:
                if writes[name] == 1 and _literal(value):
                    constants.append(f"{name}:{line} [constant]")
    return definitions, [fact.encode() for fact in exported], constants


def locators(tree: ast.Module, path: str) -> Iterator[str]:
    for group in symbol_groups(tree, path):
        yield from group
