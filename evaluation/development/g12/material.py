"""Attach the exact starting regression files and the authored behavior probes."""

import ast
import hashlib
import json
from pathlib import Path

import screen

HERE = Path(__file__).resolve().parent
CASES = {q["id"]: q for q in json.loads((HERE / "cases.json").read_bytes())}
BRIEFS = json.loads((HERE / "briefs.json").read_bytes())


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sources(repo, ident):
    q = CASES[ident]
    return {f: screen.git(repo, "show", q["reference"] + ":" + f) for f in q["reference_files"]}


def material(repo, ident):
    q = CASES[ident]
    active = BRIEFS[ident]
    files = {}
    assert all(f.startswith(active["area"] + "/") for f in q["reference_files"])
    probe = "tests/test_g12_" + ident.lower() + ".py"
    blind = "tests/test_blind_" + ident.lower() + ".py"
    assert {blind, probe} <= set(q["selectors"])
    for path, methods in q["selectors"].items():
        data = (
            (HERE / "probes" / (ident + ".py")).read_bytes()
            if path == probe
            else (HERE / "blind" / (ident + ".py")).read_bytes()
            if path == blind
            else screen.git(repo, "show", q["start"] + ":" + path)
        )
        names = [
            n.name
            for n in ast.parse(data).body
            if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef))
            and n.name.startswith("test_")
        ]
        assert methods and len(set(methods)) == len(methods) and set(methods) <= set(names)
        if path in {probe, blind}:
            assert methods == names
        files[path] = data
    for node in active["minimum"].values():
        path, symbol = node.split("::")
        assert path not in {probe, blind} and symbol in q["selectors"][path]
    return q, files
