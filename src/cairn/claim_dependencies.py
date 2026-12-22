"""Bounded local Python facts. No project import, code execution or persistent index."""

import ast
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal

from .claims import (
    Assessment,
    Coverage,
    Definition,
    DependencyFacet,
    EvidenceAnchor,
    inside,
)
from .dsh_exports import _names, parse_source
from .errors import CairnError
from .safety import digest, relative, safe_path, sha

MAX_BYTES = 1024 * 1024
MAX_FILES = 16
MAX_DEPTH = 6
MAX_NEIGHBORS = 32
MAX_CLOSURE = 128
KINDS = {
    "function": ast.FunctionDef,
    "class": ast.ClassDef,
    "async_function": ast.AsyncFunctionDef,
}
Decl = ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
Symbol = tuple[str, str]


class Unresolved(Exception):
    """The input or dependency was not in the supported closed subset."""


def read_source(root: Path, path: str) -> bytes:
    f = safe_path(root / relative(path))
    if not f.is_file() or f.stat().st_size > MAX_BYTES:
        raise Unresolved
    with f.open("rb") as source:
        return source.read(MAX_BYTES + 1)


class Sources:
    """Keep one request's approved bytes together. Historical readers supply immutable blobs."""

    def __init__(
        self,
        read: Callable[[str], bytes],
        roots: tuple[str, ...],
        *,
        prior: "Sources | None" = None,
    ):
        self.read = read
        self.roots = roots
        self.files: dict[str, bytes] = {}
        self.modules: dict[str, ast.Module] = {}
        self.bindings: dict[str, dict[str, int]] = {}
        self.total = 0
        # Same-process, one-generation only. Never deserialize a previous AST.
        self.prior = (
            {p: (prior.files[p], tree) for p, tree in prior.modules.items()} if prior else {}
        )

    def module(self, path: str) -> ast.Module:
        if path in self.modules:
            return self.modules[path]
        if (
            not inside(relative(path), self.roots)
            or len(self.files) >= MAX_FILES
            or path in self.files
        ):
            raise Unresolved
        raw = self.read(path)
        self.total += len(raw)
        if self.total > MAX_BYTES:
            raise Unresolved
        self.files[path] = raw
        old = self.prior.get(path)
        tree = old[1] if old and raw == old[0] else parse_source(raw)
        if tree is None:
            raise Unresolved
        self.modules[path] = tree
        self.bindings[path] = _names(tree)[0]
        return tree

    def anchor(self, path: str, node: ast.stmt | None = None) -> EvidenceAnchor:
        raw = self.files[path]
        lines = raw.splitlines(keepends=True)
        start = node.lineno if node else 1
        end = (node.end_lineno if node else len(lines)) or start
        return EvidenceAnchor(
            path=path,
            file_sha256=sha(raw),
            start=start,
            end=end,
            span_sha256=sha(b"".join(lines[start - 1 : end])),
        )

    def definition(self, spec: Definition) -> tuple[DependencyFacet, Assessment]:
        try:
            tree = self.module(spec.path)
            found = None
            for part in spec.subject.split("."):
                writes, opaque = _names(tree)
                if opaque or writes[part] > 1:
                    raise Unresolved
                if any(
                    isinstance(x, ast.Call)
                    and isinstance(x.func, ast.Name)
                    and x.func.id
                    in {"exec", "globals", "locals", "setattr", "eval", "__import__"}
                    for x in ast.walk(tree)
                ):
                    raise Unresolved
                found = next(
                    (n for n in tree.body if isinstance(n, Decl) and n.name == part), None
                )
                if found is None:
                    if writes[part]:
                        raise Unresolved
                    break
                tree = ast.Module(body=found.body, type_ignores=[])
            present = isinstance(found, KINDS[spec.kind])
            anchor = self.anchor(spec.path, found)
            facet = DependencyFacet(
                input_id=spec.path,
                facet="definition",
                resolved=True,
                digest=digest([spec.subject, spec.kind, ast.dump(found) if found else None]),
                anchors=(anchor,),
            )
            result = Assessment(
                status="VERIFIED" if present == spec.expected else "CONTRADICTED",
                freshness="CURRENT",
                reason="DEFINED" if present else "NOT_DEFINED",
                coverage=Coverage(checked=1, expected=1, complete=True),
                evidence=(digest(anchor),),
            )
            return facet, result
        except (OSError, KeyError, ValueError, Unresolved, CairnError, RecursionError):
            return missing(spec.path), Assessment(reason="UNRESOLVED_SOURCE")

    def _resolve(self, path: str, name: str) -> tuple[Symbol, ast.stmt] | None:
        tree = self.module(path)
        if self.bindings[path].get(name, 0) > 1:
            raise Unresolved
        for n in tree.body:
            if isinstance(n, ast.ImportFrom) and n.level:
                for item in n.names:
                    if item.name == "*":
                        raise Unresolved
                    if (item.asname or item.name) == name:
                        if n.level != 1 or not n.module:
                            raise Unresolved
                        source = str(Path(path).with_name(n.module + ".py"))
                        for target in self.module(source).body:
                            if _declares(target, item.name):
                                if self.bindings[source].get(item.name) != 1:
                                    raise Unresolved
                                return (source, item.name), target
                        raise Unresolved
            if _declares(n, name):
                return (path, name), n
        return None

    def _nested(self, root: Symbol, behavior: bool) -> tuple[str, tuple[EvidenceAnchor, ...]]:
        todo = [(root, 0)]
        seen: dict[Symbol, list[str]] = {}
        anchors = []
        while todo:
            (path, name), depth = todo.pop(0)
            resolved = self._resolve(path, name)
            if resolved is None:
                raise Unresolved
            key, declaration = resolved
            if key in seen:
                continue
            if depth > MAX_DEPTH or len(seen) >= MAX_CLOSURE:
                raise Unresolved
            pieces = _parts(declaration, behavior)
            seen[key] = [ast.dump(piece) for piece in pieces]
            anchors.append(self.anchor(key[0], declaration))
            dependencies: set[Symbol] = set()
            for part in pieces:
                for n in ast.walk(part):
                    if (
                        isinstance(n, ast.Call)
                        and isinstance(n.func, ast.Name)
                        and n.func.id in {"exec", "eval", "__import__", "getattr", "globals"}
                    ):
                        raise Unresolved
                    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                        ref = self._resolve(key[0], n.id)
                        if ref:
                            dependencies.add(ref[0])
                            if len(dependencies) > MAX_NEIGHBORS:
                                raise Unresolved
                        if ref and ref[0] not in seen and (ref[0], depth + 1) not in todo:
                            todo.append((ref[0], depth + 1))
        return digest(sorted(seen.items())), tuple(anchors)

    def projection(
        self, server: str, tool: str | None, *, behavior: bool = False
    ) -> DependencyFacet:
        """Cairn-specific static recheck trigger, not proof of actual runtime behavior."""
        try:
            tree = self.module(server)
            table = self._resolve(server, "TOOLS")
            serve = self._resolve(server, "serve")
            if not table or not serve or not isinstance(serve[1], ast.AsyncFunctionDef):
                raise Unresolved
            mapping = getattr(table[1], "value", None)
            if not isinstance(mapping, ast.Dict):
                raise Unresolved
            names = {}
            for k, v in zip(mapping.keys, mapping.values, strict=True):
                if not (
                    isinstance(k, ast.Constant)
                    and isinstance(k.value, str)
                    and isinstance(v, ast.Tuple)
                    and v.elts
                    and isinstance(v.elts[0], ast.Name)
                ):
                    raise Unresolved
                names[k.value] = v.elts[0].id
            guards = [
                n
                for n in serve[1].body
                if (isinstance(n, ast.AsyncFunctionDef) and n.name == "list_tools")
                or (isinstance(n, ast.Assign) and _declares(n, "schemas"))
            ]
            # Refuse opaque table updates rather than assuming a literal is complete.
            for stmt in tree.body:
                if (
                    stmt not in (table[1], serve[1])
                    and not isinstance(stmt, Decl)
                    and any(isinstance(n, ast.Name) and n.id == "TOOLS" for n in ast.walk(stmt))
                ):
                    raise Unresolved
            if len(names) != len(mapping.keys) or len(guards) != 2:
                raise Unresolved
            guard = [ast.dump(n) for n in guards]
            anchors = (self.anchor(server, table[1]), *(self.anchor(server, n) for n in guards))
            if tool is None:
                return DependencyFacet(
                    input_id=server,
                    facet="registration",
                    resolved=True,
                    digest=digest([sorted(names), guard]),
                    anchors=anchors,
                )
            inner, spans = self._nested((server, names[tool]), behavior)
            return DependencyFacet(
                input_id=server,
                facet="implementation" if behavior else "fields",
                resolved=True,
                digest=digest([tool, guard, inner]),
                anchors=anchors + spans,
            )
        except (Unresolved, OSError, KeyError, ValueError, CairnError, RecursionError):
            return missing(server)


def _declares(node: ast.stmt, name: str) -> bool:
    if isinstance(node, Decl):
        return node.name == name
    if isinstance(node, ast.AnnAssign):
        return isinstance(node.target, ast.Name) and node.target.id == name
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        return isinstance(node.targets[0], ast.Name) and node.targets[0].id == name
    return False


def _parts(node: ast.stmt, behavior: bool) -> list[ast.AST]:
    if behavior or not isinstance(node, ast.ClassDef):
        return [node]
    # Fields and schema-visible metadata have a distinct identity from validator bodies.
    docs = [node.body[0]] if ast.get_docstring(node, clean=False) is not None else []
    return [
        *node.bases,
        *node.keywords,
        *node.decorator_list,
        *docs,
        *(s for s in node.body if isinstance(s, ast.AnnAssign | ast.Assign)),
    ]


def missing(path: str) -> DependencyFacet:
    return DependencyFacet(
        input_id=path,
        facet="definition",
        resolved=False,
        digest=digest(["unknown", path]),
        omissions=("UNRESOLVED_SOURCE",),
    )


def decide_refresh(
    old: DependencyFacet, current: DependencyFacet
) -> Literal["REUSE", "REBIND", "RECHECK", "UNKNOWN"]:
    if not old.resolved or not current.resolved:
        return "UNKNOWN"
    if (old.input_id, old.facet, old.digest) != (
        current.input_id,
        current.facet,
        current.digest,
    ):
        return "RECHECK"
    return "REUSE" if old.anchors == current.anchors else "REBIND"


def affected_keys(
    before: dict[str, DependencyFacet],
    after: dict[str, DependencyFacet],
    changes: Iterable[str],
) -> set[str]:
    """Both sides matter for additions, deletions and moves. Anchors are transitive."""
    paths = set(changes)
    return {
        key
        for key, f in (*before.items(), *after.items())
        if not f.resolved
        or key not in before
        or key not in after
        or f.input_id in paths
        or any(a.path in paths for a in f.anchors)
    }
