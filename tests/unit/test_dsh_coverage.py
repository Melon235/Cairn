"""Multi-module recovery without a database, trained labels, or previous tasks."""

from types import SimpleNamespace

import pytest
from conftest import vcs

from cairn.context import item
from cairn.dsh_display import Budget
from cairn.dsh_history import collect
from cairn.dsh_recall import Recall, _assemble
from cairn.dsh_search import LocalHistory
from cairn.evidence import TrustedRetrievalScope
from cairn.models import MemoryRecord
from cairn.safety import canonical

STAGES = ("unpack", "catalog", "normalize", "price", "settle", "reconcile", "notify", "archive")


def catalog(repo):
    (repo / "pkg").mkdir()
    for i, stage in enumerate(STAGES):
        (repo / f"pkg/channel{i}.py").write_text(
            f"# contract\nclass {stage.title()}Batch: pass\n"
        )
    # Repeated incidental matches in the same change must not crowd out named entry points.
    for i in range(10):
        (repo / f"pkg/extra{i}.py").write_text(f"class Unrelated{i}: pass\n")
    return history_project(repo)


def history_project(repo):
    vcs(repo, "add", "pkg")
    vcs(repo, "commit", "-qm", "Build batch support for transactional processing")
    head = vcs(repo, "rev-parse", "HEAD")
    history = collect(repo, "shop", head, "pkg", "tests", 2)
    return tuple(
        MemoryRecord(
            **draft.model_dump(),
            memory_id=f"source{i}",
            validation_state="source_checked",
            lifecycle="accepted",
            applicability={"channel": "main"},
            change_id="imported",
            created_at="2026-01-01T00:00:00+00:00",
            author="owner",
            code_commit=head,
        )
        for i, draft in enumerate(history.drafts)
    )


def select(repo, records, task, *, details=True, limit=3800):
    local = LocalHistory(root=repo)
    local.retrieve(task, TrustedRetrievalScope("a" * 40, "b" * 64, records))
    pack = SimpleNamespace(
        decisions=[],
        lessons=[],
        concepts=[],
        implementation_facts=[item(r) for r in records],
        wiki_context=[],
        related_implementations_and_tests=[],
        coverage=SimpleNamespace(relation_omitted=0),
    )
    info = dict(evidence=[], rules=[], wiki=[], partial=False, ranking=local.ranking)
    if details:
        info.update(snapshot="3" * 64)
    budget = Budget(limit, True)
    _assemble(
        pack, local, info, repo, budget, Recall(task=task, details=details, max_bytes=limit)
    )
    displayed = budget.view(info)
    assert len(canonical(displayed)) <= limit
    return local, info, displayed


def task():
    return "Preserve batch invariants through " + ", ".join(s.title() + "Batch" for s in STAGES)


def test_named_definitions_in_one_intent_remain_visible_and_addressable(repo):
    records = catalog(repo)
    _, info, shown = select(repo, records, task())
    evidence = shown["evidence"]
    assert {e["title"] for e in evidence} == {f"pkg/channel{i}.py" for i in range(8)}
    assert len(evidence) == 8 and shown["partial"]
    assert sum(bool(e.get("locator_only")) for e in evidence) == 5
    for e, source in zip(evidence, info["evidence"], strict=True):
        actual = next(r for r in records if r.memory_id == source["id"])
        assert actual.title == e["title"] and source["version"] == actual.record_version
        locator = actual.body.splitlines()[0]
        assert locator in e["text"]
        if e.get("locator_only"):
            assert e["text"] == locator
    assert select(repo, tuple(reversed(records)), task())[2] == shown


def test_bounded_projection_and_nonrecoverable_legacy_keep_limits(repo):
    records = catalog(repo)
    _, _, small = select(repo, records, task(), limit=860)
    assert small["partial"] and 0 < len(small["evidence"]) < 8
    for text, details in [
        (task(), False),
        ("NotifyBatch", True),
        ("transactional processing", True),
    ]:
        _, _, shown = select(repo, records, text, details=details)
        assert len(shown["evidence"]) <= 6
        assert not any(e.get("locator_only") for e in shown["evidence"])


@pytest.mark.parametrize("mismatch", ["body", "file"])
def test_extra_locators_require_correct_symbol_line_and_file_hash(repo, mismatch):
    records = catalog(repo)
    rec = records[0]
    if mismatch == "file":
        path = repo / rec.title
        path.write_text(path.read_text() + "# changed since ingestion\n")
    else:
        records = (rec.model_copy(update={"body": rec.body.replace(":2", ":99")}), *records[1:])
    local, _, _ = select(repo, records, task())
    assert rec.memory_id not in local.locators
    assert len(local.locators) == 7


def consumer_project(repo):
    root = repo / "pkg"
    root.mkdir()
    files = {
        "api": "def dispatchJob(): pass",
        "client": "from .api import dispatchJob as run\nclass Peer:\n def send(self): run()",
        "other": "from pkg.api import dispatchJob\ndef post():\n dispatchJob()",
        "param": "from .api import dispatchJob\ndef local(dispatchJob): dispatchJob()",
        "comment": "def wrapper(): pass  # dispatchJob()",
        "string": "from .api import dispatchJob\ndef text(): return 'dispatchJob()'",
        "nested": "from .api import dispatchJob\ndef wrap():\n def nested(): dispatchJob()",
        "extra": "from .api import dispatchJob\nfrom .other import dispatchJob\ndef f(): dispatchJob()",
        "unbound": "from unrelated import dispatchJob\ndef error(): dispatchJob()",
        "changed": "from .api import dispatchJob\ndef old(): dispatchJob()",
    }
    for stem, code in files.items():
        (root / f"{stem}.py").write_text(code + "\n")
    records = history_project(repo)
    (root / "changed.py").write_text("def old(): pass\n")
    return records, "Migrate downstream callers of dispatchJob"


def test_only_imported_calls_in_versioned_scopes_complement_explicit_usage_task(repo):
    root = repo / "pkg"
    records, q = consumer_project(repo)
    local, _, visible = select(repo, records, q)
    assert len(local.calls) == 2
    assert visible["evidence"][0]["title"] == "pkg/api.py"
    assert {
        e["title"]: e["static_call"] for e in visible["evidence"] if e.get("static_call")
    } == {
        "pkg/client.py": {"name": "dispatchJob", "line": 3},
        "pkg/other.py": {"name": "dispatchJob", "line": 3},
    }
    assert not select(repo, records, "dispatchJob")[0].calls
    assert not select(repo, tuple(r for r in records if r.title != "pkg/api.py"), q)[0].calls
    (root / "api.py").write_text("def dispatchJob(): return False\n")
    assert not select(repo, records, q)[0].calls


def test_complex_token_splitting_does_not_invent_three_entry_points(repo):
    root = repo / "pkg"
    root.mkdir()
    for stem in ("price", "user", "job"):
        (root / f"{stem}.py").write_text(f"def {stem}(): pass\n")
    local, _, visible = select(repo, history_project(repo), "Change PriceUserJob")
    assert not local.locators and not any(e.get("locator_only") for e in visible["evidence"])


def test_package_tests_are_associations_only_when_explicitly_requested(repo):
    (repo / "library/helpers/tests").mkdir(parents=True)
    for path in [
        "core.py",
        "helpers/tests/shapes.py",
        "helpers/test_shapes.py",
        "helpers/draw_test.py",
        "helpers/conftest.py",
    ]:
        (repo / "library" / path).write_text("def example(): pass\n")
    vcs(repo, "add", "library")
    vcs(repo, "commit", "-qm", "Check shapes")
    head = vcs(repo, "rev-parse", "HEAD")
    args = (repo, "shop", head, "library", "tests", 1)
    assert len(collect(*args).drafts) == 5
    (implementation,) = collect(*args, package_tests=True).drafts
    assert implementation.title == "library/core.py"
    assert "tests touched:" in implementation.body
    assert "library/helpers/tests/shapes.py" in implementation.body


def test_module_aliases_match_imports_and_ignore_arbitrary_receivers(repo):
    root = repo / "pkg"
    root.mkdir()
    files = {
        "api": "def submitJob(): pass",
        "a": "import pkg.api as jobs\ndef via_alias(): jobs.submitJob()",
        "b": "from . import api\ndef via_relative(): api.submitJob()",
        "c": "import pkg.api\ndef via_full(): pkg.api.submitJob()",
        "aa": "import pkg.api as jobs\ndef unrelated(self): self.submitJob()",
        "ab": "from . import api\ndef shadow(api): api.submitJob()",
        "ac": "from . import api\ndef nested(): api.worker.submitJob()",
    }
    for stem, source in files.items():
        (root / f"{stem}.py").write_text(source + "\n")
    local, _, visible = select(repo, history_project(repo), "核对 submitJob 的所有调用方")
    assert len(local.calls) == 3
    assert {e["title"] for e in visible["evidence"] if "static_call" in e} == {
        "pkg/a.py",
        "pkg/b.py",
        "pkg/c.py",
    }


def test_history_reuse_is_bound_to_active_scope_and_never_reuses_ranking(repo):
    from dataclasses import replace

    from cairn.dsh_search import HistoryTerms

    records = catalog(repo)
    scope = TrustedRetrievalScope("1" * 40, "a" * 64, records, "b" * 64)
    cache = HistoryTerms()

    def search(scope, query, hits):
        cold = LocalHistory(root=repo).retrieve(query, scope)
        warm = LocalHistory(root=repo, cache=cache).retrieve(query, scope)
        assert cold == warm and cache.reused == hits
        return warm.documents[0]["memory_id"]

    first = search(scope, "NotifyBatch", 0)
    assert first != search(scope, "PriceBatch privateQueryMarker", len(records))
    assert "privateQueryMarker".casefold() not in repr(cache.__dict__).casefold()
    search(replace(scope, records=records[::-1]), "NotifyBatch", len(records))
    for changed in (
        replace(scope, revision="2" * 40),
        replace(scope, view_hash="3" * 64),
        replace(scope, code_fingerprint="4" * 64),
        replace(scope, records=records[:-1]),
        replace(scope, records=(records[0].model_copy(update={"body": "New:1"}), *records[1:])),
    ):
        search(changed, "NotifyBatch", 0)
        search(scope, "NotifyBatch", 0)
    no_snapshot = replace(scope, code_fingerprint=None)
    search(no_snapshot, "NotifyBatch", 0)
    search(no_snapshot, "NotifyBatch", 0)


def test_long_package_bindings_keep_whole_entries_and_verified_compact_lines(repo):
    (repo / "pkg").mkdir()
    for i, stage in enumerate(STAGES):
        name = stage.title() + "Batch"
        source = "x" * 80
        names = [name, *(f"{name}_{j}" for j in range(6))]
        (repo / f"pkg/api{i}.py").write_text(
            "".join(
                f"from .{source} import run_{j} as {alias}\n" for j, alias in enumerate(names)
            )
            + f"__all__ = {names!r}\n"
        )
    records = history_project(repo)
    _, _, shown = select(repo, records, task())
    assert len(shown["evidence"]) == 8
    assert any(e.get("locator_only") for e in shown["evidence"])
    for e in shown["evidence"]:
        body = next(r.body for r in records if r.title == e["title"])
        assert body.splitlines()[0] in e["text"]
        assert len(e["text"].encode()) <= 420
        assert all(s in body.splitlines() for s in e["text"].splitlines()[0].split(", "))
