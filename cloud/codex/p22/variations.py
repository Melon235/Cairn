"""Two controlled additions to each historical ticket. No answer-dependent choice."""

import ast

from cairn.dsh_exports import parse_source
from cloud.codex.p20 import confirm
from cloud.codex.p21.core import digest, need


def illustration(text, tree):
    # Choose a public definition absent from the question. Never inspect which
    # path will later count as a match. Coincidental target overlap is allowed.
    names = set()
    for body in tree.values():
        parsed = parse_source(body)
        if parsed is None:
            continue
        for node in ast.walk(parsed):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            name = node.name
            if confirm.SYMBOL.fullmatch(name) and len(name) <= 48 and name not in text:
                names.add(name)
    need(names, "NO_ILLUSTRATION")
    return min(names, key=lambda name: digest(["example", name]))


def prompt(text, n, trial, tree):
    if trial == "original":
        return text
    if trial == "example":
        token = illustration(text, tree)
        prefix = "Example: find " if n % 2 else "示例：查找 "
    else:
        need(trial == "missing")
        token = "unavailable_symbol_" + digest(["absent", text])[:10]
        need(token not in text and all(token.encode() not in body for body in tree.values()))
        prefix = "Please locate " if n % 2 else "请定位 "
    return text + "\n\n" + prefix + token
