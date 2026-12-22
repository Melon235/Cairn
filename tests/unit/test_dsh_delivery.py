"""No measured task labels or generated answers are used for recovery tests."""

from types import SimpleNamespace

import pytest
from test_dsh_coverage import history_project

from cairn.context import item
from cairn.dsh_delivery import common_change
from cairn.dsh_display import Budget
from cairn.dsh_recall import Recall, _assemble
from cairn.dsh_search import LocalHistory
from cairn.evidence import Evidence, TrustedRetrievalScope
from cairn.safety import canonical


def records(repo, count=3):
    root = repo / "pkg"
    root.mkdir()
    for i in range(count):
        (root / f"port{i}.py").write_text(f"class Port{i}: pass\n")
    return history_project(repo)


def select(
    repo, data, task, *, priors=(), limit=3800, details=True, minimum=None, entry_limit=None
):
    class Ranker:
        def retrieve(self, query, scope):
            return Evidence(
                reasons=(),
                documents=tuple(
                    dict(
                        memory_id=rec.memory_id,
                        record_version=rec.record_version,
                        ordering="RERANKER" if score is not None else "RRF",
                        scores={"rerank_score": score},
                    )
                    for rec, score in priors
                ),
            )

    local = LocalHistory(root=repo, atlas=Ranker(), recover=details)
    result = local.retrieve(task, TrustedRetrievalScope("a" * 40, "b" * 64, data))
    pack = SimpleNamespace(
        decisions=[],
        lessons=[],
        concepts=[],
        implementation_facts=[
            item(r)
            for r in data
            if any(x["memory_id"] == r.memory_id for x in result.documents)
        ],
        wiki_context=[],
        related_implementations_and_tests=[],
        coverage=SimpleNamespace(relation_omitted=0),
    )
    info = dict(evidence=[], rules=[], wiki=[], partial=False, ranking=local.ranking)
    if details:
        info.update(snapshot="a" * 64)
    if minimum:
        info["minimum"] = minimum
    budget = Budget(limit, True)
    _assemble(
        pack,
        local,
        info,
        repo,
        budget,
        Recall(task=task, details=details, max_bytes=limit, entry_limit=entry_limit),
    )
    rendered = budget.view(info)
    assert len(canonical(rendered)) <= limit
    assert "parent_flow" not in rendered
    return local, info, rendered


def test_visible_commit_keeps_distinct_verified_files_without_repeating_history(repo):
    data = records(repo)
    local, host, view = select(repo, data, "transactional processing")
    assert view["partial"] and len(view["evidence"]) == 3
    assert sum("transactional" in r["text"] for r in view["evidence"]) == 1
    assert [r["title"] for r in view["evidence"]] == [r.title for r in data]
    assert [r["text"] for r in view["evidence"][1:]] == ["Port1:1", "Port2:1"]
    assert all(r["locator_only"] and r["shared_with"] == "E1" for r in view["evidence"][1:])
    assert host["evidence"][1]["version"] == data[1].record_version
    assert (
        select(repo, data, "transactional processing", details=False)[2]["evidence"]
        == view["evidence"][:1]
    )
    assert not local.flow
    checks = [{"key": "base", "path": "x" * 100, "status": "NOT_RUN"}]
    small = select(repo, data, "transactional processing", limit=512, minimum=checks)[2]
    assert small["minimum"] == checks
    assert 0 < len(small["evidence"]) < 3 and small["partial"]


def test_single_broad_commit_and_unsent_revisions_are_not_links(repo):
    data = records(repo, 14)
    _, _, view = select(repo, data, "transactional processing")
    assert len(view["evidence"]) == 1
    first, other = "1" * 40, "1" * 39 + "2"
    assert (
        common_change(f"{first} title", {other: "E1"}, {first, other}, require_all=True) is None
    )
    assert (
        common_change(f"{first} x\n{other} y", {first: "E1"}, {first}, require_all=True) is None
    )
    assert common_change(
        f"{first} x\n{other} y", {first: "E1", other: "E2"}, set(), require_all=True
    ) == ("E1", first)


@pytest.mark.parametrize("mismatch", ["hash", "line", "symlink"])
def test_recovery_does_not_cite_changed_or_unverified_code(repo, mismatch):
    data = records(repo, 2)
    path = repo / data[1].title
    if mismatch == "hash":
        path.write_text(path.read_text() + "# drift\n")
    elif mismatch == "symlink":
        target = repo / "substitute.py"
        path.rename(target)
        path.symlink_to(target)
    else:
        data = (
            data[0],
            data[1].model_copy(update={"body": data[1].body.replace(":1", ":999")}),
        )
    _, _, visible = select(repo, data, "transactional processing")
    assert len(visible["evidence"]) == 1


def test_lexically_empty_parents_have_auditable_and_bounded_outcomes(repo):
    data = records(repo)
    priors = [(data[0], 0.12), (data[1], 0.91), (data[2], 0.59)]
    loc, _, shown = select(repo, data, "nonexistent", priors=priors)
    assert [e["title"] for e in shown["evidence"]] == [data[1].title]
    assert [r["state"] for r in loc.flow] == ["NO_POSITIVE_SIGNAL", "VISIBLE", "SEMANTIC_LIMIT"]
    assert not any(r["lexical"] for r in loc.flow)
    loc, _, shown = select(repo, data, "pkg/absent.py", priors=priors)
    assert not shown["evidence"]
    assert {r["state"] for r in loc.flow} == {"QUERY_GUARD"}
    loc, _, shown = select(repo, data, "nonexistent", priors=[(data[0], None)])
    assert not shown["evidence"] and loc.flow[0]["signal"] == "UNSCORED"


def test_independently_ranked_file_can_use_a_verified_tail_slot(repo):
    root = repo / "pkg"
    root.mkdir()
    for i in range(8):
        (root / f"port{i}.py").write_text(f"class ParcelBox{i}: pass\n")
    data = history_project(repo)
    # A named group fills the first six ordinary slots. The last parent is
    # independently matched but not explicitly named or a repeated excerpt.
    text = " ".join(f"ParcelBox{i}" for i in range(6)) + " parcel"
    loc, _, shown = select(repo, data, text, priors=[(data[7], 0.72)])
    assert loc.flow[0]["lexical"]
    assert loc.flow[0]["state"] == "LOCATOR"
    assert shown["evidence"][-1]["text"] == "ParcelBox7:1"
    assert len(shown["evidence"]) == 7


def test_weak_parent_needs_an_actual_visible_file_and_same_narrow_change(repo):
    data = records(repo)
    loc, _, view = select(repo, data, "Port0", priors=[(data[1], 0.09)])
    first, extra = view["evidence"]
    assert first["text"] == "Port0:1"
    assert extra["shared_with"] == "E1" and extra["locator_only"]
    assert extra["shared_revision"] == data[1].code_commit[:12]
    assert loc.flow == [{"signal": "NONPOSITIVE", "lexical": False, "state": "SHARED"}]
    _, _, unscored = select(repo, data, "Port0", priors=[(data[1], None)])
    assert len(unscored["evidence"]) == 1
    _, _, missing = select(repo, data, "pkg/missing.py", priors=[(data[1], 0.09)])
    assert not missing["evidence"]


@pytest.mark.parametrize("entry_limit", [0, 1, 2, 4, 6, 8])
def test_protected_implementation_order_survives_opposing_priors_and_caps(repo, entry_limit):
    data = records(repo, 9)
    task = "Port2 Port5 Port7 Port8 and transactional processing"
    lexical, _, left = select(repo, data, task, entry_limit=entry_limit)
    assert len(lexical.protected) == 4
    opposed = [
        (row, 0.99) for row in list(reversed(data)) if row.memory_id not in lexical.protected
    ]
    local, host, right = select(repo, data, task, priors=opposed, entry_limit=entry_limit)
    assert local.protected == lexical.protected
    count = min(entry_limit, 4)
    assert [item["id"] for item in host["evidence"][:count]] == list(local.protected)[:count]
    assert left["evidence"][:count] == right["evidence"][:count]
    for response in (host, left, right):
        assert len(response["evidence"]) <= entry_limit
        assert "more" not in response
        assert "lexical_protection" not in response


def test_recovery_slots_and_zero_limit_respect_minimum(repo):
    data = records(repo)
    checks = [{"key": "mandatory", "path": "tests/test_base.py", "status": "NOT_RUN"}]
    for cap in range(4):
        _, _, view = select(
            repo, data, "transactional processing", minimum=checks, entry_limit=cap
        )
        assert view["minimum"] == checks
        assert len(view["evidence"]) == cap and "more" not in view


def test_only_current_verified_and_unambiguous_anchors_are_protected(repo):
    (repo / "pkg").mkdir()
    for filename, symbol in [("a", "Dispatcher"), ("b", "Dispatcher"), ("c", "PickRoute")]:
        (repo / "pkg" / f"{filename}.py").write_text(f"class {symbol}: pass\n")
    data = history_project(repo)
    for text in ("Dispatcher", "transactional processing", "Dispatchers", "PickRouteExtra"):
        assert not select(repo, data, text)[0].protected
    for task in ("pkg/a.py", "pkg.a.Dispatcher"):
        assert select(repo, data, task)[0].protected == {data[0].memory_id: "PATH"}
    assert select(repo, data, "PickRoute")[0].protected == {data[2].memory_id: "SYMBOL"}
    altered = data[2].model_copy(update={"body": data[2].body.replace(":1", ":20")})
    assert not select(repo, (*data[:2], altered), "PickRoute")[0].protected
    (repo / "pkg/c.py").write_text("class PickRoute: pass  # changed\n")
    assert not select(repo, data, "PickRoute")[0].protected


@pytest.mark.parametrize("invalid", [-1, 9, 1.5, True, "4"])
def test_invalid_entry_limit_is_not_silently_coerced(invalid):
    with pytest.raises(ValueError):
        Recall(task="find Dispatcher", entry_limit=invalid)


def test_only_code_mentions_protect_an_otherwise_ambiguous_word(repo):
    (repo / "pkg").mkdir()
    (repo / "pkg" / "a.py").write_text("def ship(): pass\n")
    (repo / "pkg" / "b.py").write_text("def postParcel(): pass\n")
    data = history_project(repo)
    for task in ("Will it ship later", "Ship parcels", "the Ship should wait", "Ship()"):
        assert not select(repo, data, task)[0].protected
    for task in ("ship", "call ship()", "inspect `ship`", "review client.ship"):
        assert select(repo, data, task)[0].protected == {data[0].memory_id: "SYMBOL"}
    assert select(repo, data, "Review postParcel next")[0].protected == {
        data[1].memory_id: "SYMBOL"
    }
