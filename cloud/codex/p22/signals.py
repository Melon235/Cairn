"""Offline research only. Obtain bounded, syntactic hints from Python reproduction blocks."""

import ast
import re
from dataclasses import replace

from cairn.dsh_exports import parse_source

FENCE = re.compile(r"^(\x60{3,}|~{3,})(.*)$")
PUBLIC = re.compile("[A-Za-z][A-Za-z0-9_]{1,63}")
TOKENS = re.compile("[A-Za-z_][A-Za-z0-9_]*")
ALLOWED = {"", "python", "python3", "py", "pycon"}


def blocks(text):
    if len(text.encode("utf-8")) > 32_768:
        return
    fence = ""
    buf = []
    enabled = False
    for line in text.splitlines():
        stripped = line.strip()
        if not fence:
            match = FENCE.fullmatch(stripped)
            if match:
                fence = match[1]
                enabled = match[2].strip().lower() in ALLOWED
                buf = []
        elif stripped == fence:
            if enabled and 0 < len(buf) <= 100:
                snippet = "\n".join(buf)
                if len(snippet.encode()) <= 8192:
                    yield snippet
            fence = ""
        elif enabled:
            buf.append(line)


def inferred(snippet, scope):
    """Model simple bindings only. Never import, evaluate or resolve a user-provided path."""
    if any(line.startswith(">>> ") for line in snippet.splitlines()):
        snippet = "\n".join(
            line[4:] for line in snippet.splitlines() if line.startswith((">>> ", "... "))
        )
    parsed = parse_source(snippet.encode())
    if parsed is None or any(isinstance(node, ast.NamedExpr) for node in ast.walk(parsed)):
        return set()
    modules = set()
    symbols = {}
    instances = set()
    calls = set()

    def discard(name):
        modules.discard(name)
        instances.discard(name)
        symbols.pop(name, None)

    def match(node):
        if not isinstance(node, ast.Call):
            return None
        fn = node.func
        if isinstance(fn, ast.Name):
            return symbols.get(fn.id)
        if (
            isinstance(fn, ast.Attribute)
            and isinstance(fn.value, ast.Name)
            and fn.value.id in modules | instances
        ):
            return fn.attr
        return None

    for item in parsed.body:
        if isinstance(item, ast.Import):
            for spec in item.names:
                name = spec.asname or spec.name.split(".")[0]
                discard(name)
                if spec.name.split(".")[0] == scope:
                    modules.add(name)
        elif isinstance(item, ast.ImportFrom):
            for spec in item.names:
                if spec.name == "*":
                    return set()
                name = spec.asname or spec.name
                discard(name)
                if not item.level and item.module and item.module.split(".")[0] == scope:
                    symbols[name] = spec.name
        elif (
            isinstance(item, ast.Assign)
            and len(item.targets) == 1
            and isinstance(item.targets[0], ast.Name)
        ):
            name = item.targets[0].id
            called = match(item.value)
            discard(name)
            if called:
                calls.add(called)
                instances.add(name)
        elif isinstance(item, ast.Expr):
            called = match(item.value)
            if called:
                calls.add(called)
        else:
            # Do not assume that bindings survived unsupported syntax.
            break
    return {s for s in calls if PUBLIC.fullmatch(s)}


def extend(job, text, scope, facts):
    """Only supplement prose, without changing its original intent or lookup policy."""
    if not job.report or job.excluded or job.names or not job.subject:
        return job, 0
    calls = set()
    for code in blocks(text):
        calls.update(inferred(code, scope))
    if not calls:
        return job, 0
    published = {
        line.partition(":")[0].rpartition(".")[2]
        for fact in facts
        for line in fact.body.splitlines()
    }
    new = sorted((calls & published) - set(TOKENS.findall(job.subject)))
    if not 1 <= len(new) <= 8:
        return job, 0
    sep = "\n" if "\n" in job.subject else " "
    return replace(job, subject=job.subject + sep + " ".join(new)), len(new)
