"""Synthetic negative controls for the freeze, audit, matching, accounting and judge."""

import sys
from collections import Counter
from copy import deepcopy
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit  # noqa: E402
import sample  # noqa: E402
import score  # noqa: E402
import triplet  # noqa: E402

IDS = [f"sample-{n:02d}" for n in range(1, 13)]


def test_quotas_are_fixed_and_no_previous_project_or_duplicate_label_is_used():
    assert sample.SCHEDULE == audit.STRATA
    assert (
        not {
            "pytest",
            "sklearn",
            "matplotlib",
            "django",
            "pandas",
            "dask",
            "sphinx",
            "xarray",
            "astropy",
        }
        & sample.PROJECTS.keys()
    )
    rows = [
        dict(pr=i, stratum=layer, expected=[str(i)], task_hash=str(i), rank=i)
        for i, layer in enumerate(audit.STRATA)
    ]
    chosen, counts = sample.choose(rows[::-1])
    assert counts == {"3-4": 6, "5-8": 6}
    assert chosen == rows
    for field in ("task_hash", "expected"):
        broken = deepcopy(rows)
        broken[-1][field] = broken[0][field]
        assert not sample.choose(broken)[0]
    assert not sample.choose(rows[:-1])[0]


def test_balanced_non_overlapping_cold_blocks_and_limits():
    for slot in range(3):
        orders = [triplet.order(slot, b) for b in range(3)]
        assert all(set(sequence) == set(audit.MODES) for sequence in zip(*orders, strict=True))
        plan = list(audit.schedule(IDS, slot))
        assert len(plan) == 108
        for name, mode, phase, block, pos, ordinal in plan:
            assert triplet.order(slot, max(block, 0))[pos] == mode and 1 <= ordinal <= 12
            assert name in IDS and phase in {"size", "primary", "repeat"}
    capacities = {
        k: dict(zip(audit.MODES, [6, 5, n % 7], strict=True)) for n, k in enumerate(IDS)
    }
    assert list(triplet.common_limits(capacities).values()) == [
        min(5, n % 7) for n in range(12)
    ]
    del capacities[IDS[0]]["vector"]
    with pytest.raises(AssertionError):
        triplet.common_limits(capacities)


def sample_run():
    identity = dict(
        project="sample",
        slot=0,
        width=4,
        memory_bytes=3800,
        prompt_limit=4096,
        gpu_idle_seconds=30,
        max_entries=6,
        catalog=["a", "b", "c"],
        head="c" * 40,
        revision="d" * 40,
        snapshot="f" * 64,
    )
    limits = {q: 2 for q in IDS}
    hashes = {q: audit.stamp(q) for q in IDS}
    log = []
    for q, m, phase, b, p, n in audit.schedule(IDS, 0):
        active = m != "lexical"
        rerank = m == "atlas-required"
        c = dict(
            requested=m,
            entry_limit=6 if phase == "size" else 2,
            ordering=audit.ORDERS[m],
            task_bytes=8,
            query_bytes=8,
            reasons=[],
            admitted=0,
            parents=int(active),
            scored=int(rerank),
            bm25_hits=int(rerank),
            dense_hits=int(active),
            current=active,
            parent_channels=[dict(dense=True, bm25=rerank, reranked=rerank)] if active else [],
            parent_flow=[
                dict(
                    signal="POSITIVE" if rerank else "UNSCORED",
                    lexical=True,
                    state="RANK_LIMIT",
                )
            ]
            if active
            else [],
            reader=dict(ordinal=n, wall_ms=7, history_reused=0, keep_models=active),
            lexical_protection=[dict(position=1, reason="SYMBOL")],
        )
        if active:
            c["reader"]["gpu_idle_seconds"] = 30
            c["timings"] = dict(
                embedding_load_ms=1,
                reranker_load_ms=int(rerank),
                search_ms=1,
                ranking_ms=int(rerank),
                parents_ms=1,
                worker_ms=6,
                total_ms=7,
                embedding_reused=n > 1,
                reranker_reused=rerank and n > 1,
                reused_worker=n > 1,
                gpu_resident=True,
            )
        docs = ["a", "c"] if active else ["a", "b"]
        if active and phase == "size":
            docs.append("b")
        row = dict(
            id=q,
            mode=m,
            phase=phase,
            block=b,
            position=p,
            wall_ms=10,
            client_ms=9,
            counters=c,
            ranking=audit.RANKINGS[m],
            task_hash=hashes[q],
            json_bytes=200,
            prompt_bytes=400,
            characters=400,
            prompt_sha256=audit.stamp(docs),
            view_sha256=audit.stamp(docs),
            files=[
                dict(
                    path=file,
                    rank=None,
                    shared=None,
                    locator=False,
                    constant=False,
                    version=audit.stamp(file),
                    text_sha256=audit.stamp(file),
                )
                for file in docs
            ],
        )
        if n == 1:
            row["startup_ms"] = 100
        row.update({k: identity[k] for k in ("head", "revision", "snapshot")})
        log.append(row)
    return identity, log, limits, hashes


def test_valid_schedule_only_credits_primary_exposed_files_and_keeps_unindexed_targets():
    identity, log, limits, hashes = sample_run()
    audit.validate(identity, log, limits, hashes)
    assert Counter(r["phase"] for r in log) == {"size": 36, "primary": 36, "repeat": 36}
    entries = {(r["id"], r["mode"], r["phase"]): r for r in log}
    task = dict(
        id=IDS[0], pr=1, test_count=1, absent=["z"], stratum="3-4", expected=["a", "c", "z"]
    )
    case = score.analyze(
        task, entries, 2, set(identity["catalog"]), dict(large=["c"], constant=[])
    )
    assert case["modes"]["L"]["hits"] == 1 and case["modes"]["V"]["hits"] == 2
    case["project"] = "sample"
    summary = score.summarize([case])
    assert summary["modes"]["L"]["precision"] == 0.5
    assert summary["modes"]["V"]["coverage"] == round(2 / 3, 8)
    assert summary["modes"]["V"]["p3"] == round(2 / 3, 8)
    assert summary["modes"]["H"]["p5"] == 0.4 and summary["indexed"] == 2
    assert summary["paired"]["V-L"]["net"] == 1 and summary["paired"]["H-V"]["ties"] == 1
    assert score.timing([r for r in log if r["mode"] == "vector"])["warm"]["wall_ms"]["n"] == 9


def test_exact_sign_tests_holm_and_nearest_rank_include_ties_and_slow_requests():
    assert score.sign_test(0, 0) == 1.0
    assert score.sign_test(6, 0) == score.sign_test(0, 6) == 0.03125
    assert score.holm({"a": 0.01, "b": 0.011, "c": 1}) == {"a": 0.03, "b": 0.03, "c": 1}
    assert score.quantiles(range(1, 21)) == {"n": 20, "median": 10.5, "p95": 19}
    assert score.quantiles([1, 2, 999])["p95"] == 999


@pytest.mark.parametrize(
    "case",
    [
        "underfill",
        "miscount",
        "extra",
        "stale",
        "wrong-mode",
        "sparse",
        "weights",
        "degraded",
        "missing-score",
        "over-budget",
        "alias",
        "repeat-dropped",
        "version",
        "foreign",
        "reader",
        "switch",
    ],
)
def test_mislabeled_or_unequal_rows_are_never_scored(case):
    identity, log, limits, hashes = sample_run()
    v = next(r for r in log if r["phase"] == "primary" and r["mode"] == "vector")
    h = next(r for r in log if r["phase"] == "primary" and r["mode"] == "atlas-required")
    if case == "underfill":
        v["files"].pop()
    elif case == "miscount":
        limits[v["id"]] = 3
    elif case == "extra":
        h["files"].append(dict(h["files"][0], path="b"))
    elif case == "stale":
        h["revision"] = "e" * 40
    elif case == "wrong-mode":
        v["ranking"] = h["ranking"]
    elif case == "sparse":
        v["counters"]["bm25_hits"] = 1
    elif case == "weights":
        v["counters"]["timings"]["reranker_load_ms"] = 1
    elif case == "degraded":
        h["counters"]["reasons"] = ["RERANKER_DEGRADED"]
    elif case == "missing-score":
        h["counters"]["scored"] = 0
    elif case == "over-budget":
        v["prompt_bytes"] = 4097
    elif case == "alias":
        h["files"][1]["path"] = "a"
    elif case == "repeat-dropped":
        log.pop()
    elif case == "version":
        h["files"][1]["version"] = "b" * 64
    elif case == "foreign":
        v["files"][0]["path"] = "outside"
    elif case == "reader":
        v["counters"]["reader"]["ordinal"] = 9
    elif case == "switch":
        log[0], log[1] = log[1], log[0]
    with pytest.raises(AssertionError):
        audit.validate(identity, log, limits, hashes)


def test_synthetic_first_parent_cut_keeps_raw_ancestors_only(tmp_path, monkeypatch):
    from cairn.git import git

    repo = (tmp_path / "synthetic").resolve()
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main", "--template=")
    (repo / "lib").mkdir()
    (repo / "tests").mkdir()
    (repo / "data").mkdir()
    for n in range(90):
        (repo / f"lib/f{n}.py").write_text(f"FLAG = {n}\n")
    for n in range(415):
        (repo / f"data/x{n}").write_text("metadata\n")
    check = repo / "tests/test_project.py"
    check.write_text("# empty\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Start")
    (repo / "lib/f89.py").write_text("FLAG = 789\n")
    git(repo, "commit", "-qam", "Before all tasks")
    base = git(repo, "rev-parse", "HEAD").decode().strip()
    for n in range(12):
        for k in range(3 if n % 2 else 5):
            (repo / f"lib/f{n * 6 + k}.py").write_text(f"FLAG = {n + 100}\n")
        check.write_text(f"# case {n}\n")
        git(
            repo,
            "commit",
            "-qam",
            f"Define synthetic service handling case number {n} (#{n + 1})",
        )
    tip = git(repo, "rev-parse", "HEAD").decode().strip()
    monkeypatch.setitem(sample.PROJECTS, "sample", ("test/sample", "lib", "tests"))
    monkeypatch.setattr(sample, "HISTORY", 1)
    monkeypatch.setattr(sample, "WINDOWS", (12,))
    selection = sample.consider(repo, "sample", tip)
    assert selection["base"] == base and len(selection["cases"]) == 12
    assert not sample.consider(repo, "sample", tip, reject=[1])["cases"]
    folder = tmp_path / "sample"
    sample.freeze(selection, folder)
    info = sample.cut(repo, folder, folder / "base")
    assert info["base"] == base
    assert set(git(folder / "base", "rev-list", "--all").splitlines()).isdisjoint(
        r["commit"].encode() for r in selection["cases"]
    )
    assert not git(folder / "base", "remote")
    assert (folder / "base/lib/f0.py").read_text() == "FLAG = 0\n"


def test_offline_judge_recomputes_full_bundle_and_rejects_changed_selection(tmp_path):
    identity, timeline, limits, hashes = sample_run()
    identity["queries_sha256"] = "a" * 64
    labels = []
    for i, (task, layer) in enumerate(zip(IDS, audit.STRATA, strict=True)):
        expected = ["a", "c", f"other{i}"]
        if layer == "5-8":
            expected.extend(["d", "e"])
        labels.append(
            dict(
                id=task,
                stratum=layer,
                test_count=2,
                task_hash=hashes[task],
                pr=i + 1,
                expected=expected,
                absent=[],
            )
        )
    project = dict(
        project="sample",
        base=identity["head"],
        cases=labels,
        queries_sha256=identity["queries_sha256"],
    )
    bundle = dict(
        identity=identity,
        timing=timeline,
        limits=limits,
        facts=dict(snapshot=identity["snapshot"], fact_hash="1" * 64, large=["c"], constant=[]),
        index=dict(documents=3, indexed_memory_revision=identity["revision"]),
        publication=dict(files=3, facts_sha256="1" * 64),
        selection=audit.stamp(project),
    )
    audit.write(tmp_path / "sample.json", bundle)
    selection = dict(product=score.PRODUCT, atlas=score.ATLAS, projects=[project])
    summary = score.score(selection, tmp_path)["overall"]
    assert summary["tasks"] == 12 and summary["limit"] == 24 and summary["targets"] == 48
    assert summary["modes"]["V"]["precision"] == 1 and summary["modes"]["V"]["coverage"] == 0.5
    assert summary["paired"]["V-L"]["wins"] == 12
    assert not summary["paired"]["V-L"]["observed"]  # only one project
    project["cases"][0]["expected"].pop()
    with pytest.raises(AssertionError):
        score.score(selection, tmp_path)
