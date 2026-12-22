"""Import, select, read and invalidate an export-only package in the real store."""

import pytest
from conftest import vcs

from cairn.dsh_detail import DetailRequest, read_detail
from cairn.dsh_history import publish
from cairn.dsh_recall import Recall, recall
from cairn.errors import CairnError


def test_export_outside_history_window(service, repo):
    package = repo / "consignment"
    package.mkdir()
    path = package / "__init__.py"
    path.write_text(
        "from .routes import allocate as parcel_slot\n"
        "from .routes import internal\n"
        "__all__ = ['parcel_slot']\n"
        "raise AssertionError('never execute this package')\n"
    )
    vcs(repo, "add", "consignment")
    vcs(repo, "commit", "-qm", "Historic package entry")
    (package / "routes.py").write_text("def allocate(): pass\ndef internal(): pass\n")
    vcs(repo, "add", "consignment")
    vcs(repo, "commit", "-qm", "Separate implementation")
    status = publish(service, "consignment", "tests", 1)
    assert status["created"] == 2 and status["symbol_only_files"] == 1
    assert status["binding_files"] == status["binding_entries"] == 1
    repeated = publish(service, "consignment", "tests", 1)
    assert repeated["created"] == 0
    assert repeated["memory_revision"] == status["memory_revision"]
    result = recall(
        service,
        Recall(task="parcel_slot", details=True),
        repo,
        retrieval="lexical",
        host_json=True,
    )
    memory = result["memory"]
    note = memory["evidence"][0]
    assert note["title"] == "consignment/__init__.py"
    expected = "parcel_slot:1 [__all__ .routes.allocate]"
    assert expected in result["display"]["evidence"][0]["text"]
    assert not memory["rules"] and not memory["wiki"]
    address = DetailRequest(
        revision=memory["revision"],
        snapshot=memory["snapshot"],
        id=note["id"],
        version=note["version"],
    )
    text = read_detail(service, address, repo)["text"]
    assert expected in text and "internal" not in text and "never execute" not in text
    path.write_text("from .routes import allocate as something_else\n")
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        read_detail(service, address, repo)


def test_large_and_constant_only_facts_survive_capture_selection_and_bounded_detail(
    service, repo
):
    from cairn.dsh_history import _files
    from cairn.dsh_search import HistoryTerms
    from cairn.safety import MAX_FILE

    package = repo / "fulfilment"
    package.mkdir()
    matrix = package / "matrix.py"
    matrix.write_text(
        "raise RuntimeError('must never import')\n"
        "def first_dispatch(): pass\n"
        + ("# source padding\n" * 30_000)
        + "RETRY_BUDGET: Final = 15\nclass LastDispatch: pass\n"
    )
    settings = package / "settings.py"
    settings.write_text("DEFAULT_CARRIER = 'private-value'\n")
    (package / "oversized.py").write_text("IGNORED = 5\n#" + "p" * MAX_FILE)
    (package / "syntax_error.py").write_text("def broken(:")
    vcs(repo, "add", "fulfilment")
    vcs(repo, "commit", "-qm", "Historical dispatch")
    (package / "other.py").write_text("def separate(): pass\n")
    vcs(repo, "add", "fulfilment")
    vcs(repo, "commit", "-qm", "Unrelated later implementation")
    first = publish(service, "fulfilment", "tests", 1)
    assert first["large_files"] == first["oversized_files"] == first["parse_omissions"] == 1
    assert first["constant_entries"] == first["constant_files"] == 2
    assert first["created"] == 3 and first["symbol_only_files"] == 2
    assert "fulfilment/matrix.py" not in _files(repo, first["head"], "fulfilment")
    repeat = publish(service, "fulfilment", "tests", 1)
    assert repeat["created"] == 0 and repeat["facts_sha256"] == first["facts_sha256"]
    cache = HistoryTerms()
    for name, path, line in [
        ("DEFAULT_CARRIER", settings, "DEFAULT_CARRIER:1 [constant]"),
        ("LastDispatch", matrix, "LastDispatch:30004"),
        ("RETRY_BUDGET", matrix, "RETRY_BUDGET:30003 [constant]"),
    ]:
        result = recall(
            service,
            Recall(task=name, details=True, entry_limit=1),
            repo,
            retrieval="lexical",
            host_json=True,
            cache=cache,
        )
        assert result["retrieval"]["lexical_protection"] == [
            {"reason": "SYMBOL", "position": 1}
        ]
        assert result["retrieval"]["entry_limit"] == 1 and "more" not in result["display"]
        memory = result["memory"]
        (note,) = memory["evidence"]
        assert note["title"] == path.relative_to(repo).as_posix()
        assert line in result["display"]["evidence"][0]["text"]
        address = DetailRequest(
            revision=memory["revision"],
            snapshot=memory["snapshot"],
            id=note["id"],
            version=note["version"],
        )
        text = read_detail(service, address, repo)["text"]
        assert line in text and "private-value" not in text and "source padding" not in text
    assert len(cache.verified) == 1
    matrix.write_text(matrix.read_text().replace("15", "16"))
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        read_detail(service, address, repo)
