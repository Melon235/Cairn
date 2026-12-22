"""Frozen single-fault overlays and one semantics-preserving control per case."""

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
    equivalent = dict(ref)
    for name, expected in CASES[ident]["equivalent"].items():
        path = root / "equivalent" / name
        assert path.resolve() == path and path.is_relative_to(root) and name in ref
        value = path.read_bytes()
        assert sha(value) == expected and value != ref[name]
        equivalent[name] = value
    assert equivalent != ref
    yield "equivalent", True, equivalent
