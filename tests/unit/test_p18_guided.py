"""Local retrieval invariants. No credentials, service, external project or network required."""

import io
import json
import re
import sys

import pytest
from conftest import vcs
from test_dsh_coverage import catalog, history_project

from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.evidence import TrustedRetrievalScope
from cairn.guided import GuidedHistory, __main__, previous_paths
from cairn.guided.rank import rank
from cairn.guided.words import _FORMS, VOCAB, hints, tokens


def test_terms_keep_short_identifiers_and_match_long_phrases():
    assert len(_FORMS.split()) == len(set(_FORMS.split()))
    assert all(
        len(k) >= 2 and re.fullmatch(r"[a-z0-9]+(?: [a-z0-9]+)*", v) for k, v in VOCAB.items()
    )
    assert hints("运行时和运行时工作区的命令行") == "runtime workspace cli"
    assert hints("行驶空调车") == ""
    assert tokens("CSVRowTracker.stats") >= {"csv", "row", "track"}
    assert {"cli", "activate"} <= tokens("command-line active")
    assert hints("路径" * 14000) == "path"
    assert "work" not in tokens("label=workaround")
    assert hints("curl src/file.py $(ignored)") == ""
    with pytest.raises(TypeError):
        VOCAB["新命令"] = "run"


def test_only_published_current_definitions_and_no_execution(repo):
    directory = repo / "pkg"
    directory.mkdir()
    body = (
        "raise RuntimeError('Do not import guest modules')\n"
        "def read_invoice(database):\n"
        "    internal_name = 'literal is not a locator'\n"
        "    return database.fetch_one()\n"
    )
    target = directory / "billing.py"
    target.write_text(body)
    data = history_project(repo)
    q = "读取数据库"
    (hit,) = rank(repo, list(data), q, hints(q))
    assert hit.lines == ("read_invoice:2",)
    assert not rank(repo, list(data), "literal", "")
    assert not rank(repo, list(data), "nonsense", "")
    masked = data[0].model_copy(update={"body": "fiction:1"})
    assert not rank(repo, [masked], q, hints(q))
    target.write_text(body + "\n")
    assert not rank(repo, list(data), q, hints(q))
    target.unlink()
    target.symlink_to(repo / "design.md")
    assert not rank(repo, list(data), q, hints(q))


@pytest.mark.parametrize("direct", ["pkg/channel5.py", "NotifyBatch", "NormalizeBatch"])
def test_operator_intent_and_literal_path_win(repo, direct):
    items = catalog(repo)
    request = (
        Recall(task="生成器", intents=(direct,)) if "/" not in direct else Recall(task=direct)
    )
    engine = GuidedHistory(repo, direct, None, request)
    result = engine.retrieve(direct, TrustedRetrievalScope("a" * 40, "b" * 64, items))
    assert engine.direct and not engine.aliases and result.documents
    doc = result.documents[0]
    record = next(r for r in items if r.memory_id == doc["memory_id"])
    assert direct in (record.title + record.body)


def test_source_subset_and_ties_do_not_depend_on_record_order(repo):
    docs = catalog(repo)
    query = "NormalizeBatch, UnpackBatch"
    matches = rank(repo, list(docs), query, "")
    assert matches == rank(repo, list(reversed(docs)), query, "")
    assert matches[0].record.title == "pkg/channel0.py"
    restricted = [d for d in docs if d.title == "pkg/channel2.py"]
    (found,) = rank(repo, restricted, query, "", frozenset({"pkg/channel0.py"}))
    assert found.record.title == "pkg/channel2.py"
    assert not rank(repo, restricted, "", "", frozenset({"pkg/channel0.py"}))


def test_oversize_translation_does_not_change_original_task(repo):
    task = "数据库" + "a" * 32765
    req = Recall(task=task)
    reader = GuidedHistory(repo, task, None, req)
    assert not reader.aliases and req.task == task


def test_exact_previous_commit_only(repo):
    root = vcs(repo, "rev-parse", "HEAD")

    def edit(name):
        (repo / name).write_text("x = 1\n")
        vcs(repo, "add", name)
        vcs(repo, "commit", "-qm", "Public task")
        return vcs(repo, "rev-parse", "HEAD")

    previous = edit("one.py")
    assert previous_paths(repo, previous) == {"one.py"}
    edit("test_one.py")
    assert previous_paths(repo, previous) == {"one.py"}
    for bad in (root, "HEAD", previous[:12], "9" * 40, "--help"):
        with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
            previous_paths(repo, bad)
    edit("two.py")
    with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
        previous_paths(repo, previous)


def test_empty_or_broad_change_is_not_a_previous_delivery(repo):
    for count in (0, 5):
        for n in range(count):
            (repo / f"file{n}.py").write_text(f"item = {n}\n")
        vcs(repo, "add", "-A")
        vcs(repo, "commit", "--allow-empty", "-qm", "Broad or empty")
        with pytest.raises(CairnError, match="VERSION_UNRESOLVED"):
            previous_paths(repo, vcs(repo, "rev-parse", "HEAD"))


@pytest.mark.parametrize(
    "raw,code",
    [
        (b'{"task":"abc","mode":"external"}', "INVALID_REQUEST"),
        (b'{"task":"bearer ' + b"X" * 20 + b'"}', "SECRET_DETECTED"),
        (b'{"task":', "INVALID_REQUEST"),
        (b"\xff", "INVALID_REQUEST"),
        (b" " * (__main__.MAX_FILE + 1), "INVALID_REQUEST"),
    ],
)
def test_cli_rejects_untrusted_input_before_binding(raw, code, monkeypatch, capsys):
    monkeypatch.setattr(__main__, "load", lambda p: pytest.fail("unexpected binding"))
    monkeypatch.setattr(sys, "argv", ["guided", "--config", "unused"])
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    assert __main__.main() == 1
    out, err = capsys.readouterr()
    assert not out and json.loads(err)["error_code"] == code and "X" * 20 not in err
