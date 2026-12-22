"""Synthetic checks for denominators, complete pairs, replay parity and degradation."""

import pytest
from holdout import freeze
from judge import ARMS, MODES, aggregate, change, project, quality, summary

from cairn.safety import canonical, digest


def test_empty_slots_and_unavailable_targets_are_not_silently_dropped():
    results = [
        quality(["a", "a", "z"], ["a", "b", "c"], ["a", "b", "z"]),
        quality([], ["d"], ["d"]),
    ]
    stats = summary(results)
    assert stats["precision3"] == 0.166667 and stats["returned_precision3"] == 0.5
    assert (
        stats["coverage"] == stats["coverage3"] == 0.25
        and stats["reachable_coverage"] == 0.333333
    )
    assert stats["cases"] == 2 and stats["targets"] == 4 and stats["macro_coverage"] == 0.166667
    assert change(results, results[::-1])["correct"] == dict(win=1, tie=0, loss=1, net=0)
    with pytest.raises(AssertionError):
        quality(["new"], ["new"], ["old"])


def write(path, records):
    path.write_bytes(b"".join(canonical(row) + b"\n" for row in records))


def joint(folder):
    question = "Check the public batch limits"
    label = dict(
        pr=1, task=question, task_hash=digest(question), expected=["a", "b", "c"], absent=["c"]
    )
    frozen = freeze(dict(base="anchor", project="fixture", cases=[label]), folder)
    run = folder / "run"
    run.mkdir()
    (run / "identity.json").write_bytes(
        canonical(
            dict(
                head="anchor",
                catalog=["a", "b", "other"],
                revision="rev",
                queries_sha256=frozen["queries_sha256"],
            )
        )
    )
    (run / "complete").write_bytes(canonical({"rows": 6}))
    a, b = ["a", "other"], ["a", "b"]
    identity = dict(id="fixture-01", revision="rev", head="anchor", task_hash=digest(question))
    rows = []
    for mode, visible in zip(MODES, [a, b], strict=True):
        for phase in ("primary", "direct", "repeat"):
            index = int(phase == "repeat")
            hybrid = mode == MODES[1]
            counters = dict(
                requested=mode,
                reasons=[],
                dense_hits=2 * hybrid,
                scored=2 * hybrid,
                current=hybrid,
                parents=2 * hybrid,
                admitted=2 * hybrid,
            )
            if phase != "direct":
                counters["reader"] = dict(ordinal=index + 1, wall_ms=2, history_reused=index)
            rows.append(
                dict(
                    **identity,
                    mode=mode,
                    phase=phase,
                    visible=visible,
                    position=(index + int(hybrid)) % 2,
                    view_sha256=digest(visible),
                    counters=counters,
                    stable=True,
                    ranking="ATLAS_BGE+LOCAL_BM25" if hybrid else "LOCAL_BM25",
                    wall_ms=12,
                    client_ms=9,
                    prompt_bytes=200,
                    json_bytes=100,
                    locators=[],
                    call_sites=[],
                )
            )
    write(run / "timing.jsonl", rows)
    controls = dict(**identity, pools=dict(dense=["b", "b"], bm25=["a"], rrf=b), arms={})
    for arm in ("lexical", *ARMS):
        paths = b if arm == "rrf_bge" else a
        controls["arms"][arm] = dict(visible=paths, parents=paths, view_sha256=digest(paths))
    write(folder / "controls.jsonl", [controls])
    return rows, controls


def test_effects_are_conditional_and_require_observable_parity(tmp_path):
    folder = tmp_path / "question"
    _, controls = joint(folder)
    report = aggregate(*project(folder))
    assert report["lexical"]["precision3"] == 0.333333
    assert report["atlas-required"]["coverage"] == 0.666667
    assert report["pools"]["dense_extra"] == report["pools"]["new_dense_only_visible"] == 1
    assert report["visible"]["effects"]["vector_with_bge"]["correct3"]["win"] == 1
    assert report["visible"]["effects"]["vector_without_bge"]["correct3"]["win"] == 0
    assert report["visible"]["effects"]["bge_with_vector"]["correct"]["net"] == 1
    controls["arms"]["rrf_bge"]["view_sha256"] = "different"
    write(folder / "controls.jsonl", [controls])
    failed = aggregate(*project(folder))
    assert failed["unmatched"] == ["fixture-01"] and "visible" not in failed


@pytest.mark.parametrize("variant", ["missing", "degraded", "other_answer", "repeated"])
def test_incomplete_or_mixed_runs_never_score(tmp_path, variant):
    folder = tmp_path / "question"
    rows, _ = joint(folder)
    if variant == "missing":
        rows.pop()
    if variant == "degraded":
        rows[-1]["counters"]["reasons"] = ["RERANKER_DEGRADED"]
    if variant == "other_answer":
        rows[0]["task_hash"] = digest("different")
    if variant == "repeated":
        rows[-1] = rows[-2]
    write(folder / "run" / "timing.jsonl", rows)
    with pytest.raises(AssertionError):
        project(folder)
