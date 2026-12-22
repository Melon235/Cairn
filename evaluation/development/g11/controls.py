"""Frozen single-fault overlays and one semantics-preserving control per case."""

import ast
import subprocess

from material import CASES, sha


def variants(repo, ident, ref, python):
    root = repo.resolve().parent / "variants" / ident
    for label, edits in CASES[ident]["faults"].items():
        overlay = dict(ref)
        for name, expected in edits.items():
            path = root / label / name
            assert path.is_relative_to(root) and path.resolve() == path and name in ref
            value = path.read_bytes()
            assert sha(value) == expected and value != ref[name]
            overlay[name] = value
        yield label, False, overlay
    # Use the target interpreter to avoid emitting newer f-string syntax.
    script = "import ast,sys; print(ast.unparse(ast.parse(sys.stdin.buffer.read())))"
    normalized = {
        k: subprocess.check_output([python, "-I", "-B", "-c", script], input=v)
        for k, v in ref.items()
    }
    assert normalized != ref
    for k, v in normalized.items():
        assert ast.dump(ast.parse(v)) == ast.dump(ast.parse(ref[k]))
    if ident == "H02":
        name = "src/atlasrag/runtime/health.py"
        normalized[name] = normalized[name].replace(
            b"@dataclass(frozen=True)\nclass HealthSnapshot",
            b"@dataclass(frozen=True, slots=True)\nclass HealthSnapshot",
        )
        assert b"slots=True" in normalized[name]
    yield "equivalent", True, normalized
