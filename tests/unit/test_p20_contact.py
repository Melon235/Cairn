"""Public navigation checks. No private repository, database or model is involved."""

import os

import pytest
from conftest import vcs
from pydantic import ValidationError
from test_dsh_coverage import history_project

from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.evidence import TrustedRetrievalScope
from cairn.first_contact import Manifest, Pins, Reader
from cairn.first_contact.manifest import MAX_MANIFEST, _scripts, scripts
from cairn.first_contact.select import _topics
from cairn.safety import sha

DOC = b'[project.scripts]\ninvoice = "core:main"\n'
MAIN = "raise Exception('not executable')\ndef main(): pass\n"


def prepare(repo, doc=DOC, **code):
    root = repo / "pkg"
    root.mkdir()
    (root / "pyproject.toml").write_bytes(doc)
    for name, body in code.items():
        path = root / (name.replace(".", "/") + ".py")
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(body)
    records = history_project(repo)
    pins = Pins(
        project="shop",
        workspace="pilot",
        revision="a" * 40,
        head=vcs(repo, "rev-parse", "HEAD"),
        manifest=Manifest(path="pkg/pyproject.toml", sha256=sha(doc)),
    )
    return pins, records


def query(repo, pins, records, task):
    engine = Reader(repo, task, Recall(task=task), pins, scripts(repo, pins))
    scope = TrustedRetrievalScope(pins.revision, "b" * 64, records)
    result = engine.retrieve(task, scope)
    keys = {r.memory_id: r.title for r in records}
    leads = [(keys[d["memory_id"]], d["content"]) for d in result.documents]
    if not leads:
        assert not engine.locators and not engine.protected and not engine.calls
    return engine.decision, leads


@pytest.mark.parametrize("module", ["core", "src.core", "core.__init__", "src.core.__init__"])
def test_entry_requires_a_complete_in_scope_published_function(repo, module):
    pins, records = prepare(repo, examples=MAIN, **{module: MAIN})
    path = "pkg/" + module.replace(".", "/") + ".py"
    answer = ("ENTRY", [(path, "main:2")])
    for task in ("发票", "Export invoices", "给 billing 增加字段"):
        assert query(repo, pins, records, task) == answer
    assert query(repo, pins.model_copy(update={"manifest": None}), records, "发票") == (
        "ABSENT",
        [],
    )
    assert query(repo, pins, tuple(r for r in records if r.title != path), "发票") == (
        "ABSENT",
        [],
    )
    omitted = tuple(r.model_copy(update={"body": "other:1"}) for r in records)
    assert query(repo, pins, omitted, "发票") == ("ABSENT", [])
    (repo / path).write_text(MAIN + "\n")
    assert query(repo, pins, records, "发票") == ("ABSENT", [])


@pytest.mark.parametrize(
    "body",
    [
        "def other(): pass\n",
        MAIN + "main = None\n",
        "class main: pass\n",
        "def main(): pass\ndef main(): pass\n",
    ],
)
def test_launcher_must_resolve_unambiguously(repo, body):
    pins, records = prepare(repo, core=body)
    assert query(repo, pins, records, "发票") == ("ABSENT", [])


def test_overlapping_layout_and_unsupported_specs_are_not_guessed(repo):
    pins, _ = prepare(repo, core=MAIN, **{"src.core": MAIN})
    assert not scripts(repo, pins)
    assert not _scripts("", DOC + b'[tool.setuptools]\npackage-dir = {"" = "other"}\n')
    for spec in ("../core:main", "pkg:exec()", "pkg:run;exit", "a:obj.method", "a:run [abc]"):
        assert not _scripts("", f'[project.scripts]\na="{spec}"'.encode())
    with pytest.raises(CairnError):
        _scripts(
            "", b"[project.scripts]\n" + b"".join(f'k{i}="a:x"\n'.encode() for i in range(33))
        )


def test_tied_entries_with_distinct_or_shared_modules_abstain(repo):
    doc = DOC + b'invoices = "other:main"\n'
    pins, records = prepare(repo, doc, core=MAIN, other=MAIN)
    assert query(repo, pins, records, "发票") == ("AMBIGUOUS", [])


@pytest.mark.parametrize(
    "change",
    ["link", "hardlink", "wrong", "untracked", "invalid", "too-big", "path", "invalid-utf8"],
)
def test_manifest_is_a_bounded_pinned_regular_file(repo, change):
    doc = {
        "invalid": b"bad=",
        "too-big": b"#" * (MAX_MANIFEST + 1),
        "invalid-utf8": b"\xff",
    }.get(change, DOC)
    pins, _ = prepare(repo, doc, core=MAIN)
    path = repo / pins.manifest.path
    other = repo / "alternate"
    if change == "link":
        path.rename(other)
        path.symlink_to(other)
    elif change == "hardlink":
        os.link(path, other)
    elif change == "wrong":
        path.write_bytes(DOC + b"\n")
    elif change == "untracked":
        path = repo / "pyproject.toml"
        path.write_bytes(doc)
    elif change == "path":
        path = repo / "design.md"
    new = Manifest(path=str(path.relative_to(repo)), sha256=sha(path.read_bytes()))
    with pytest.raises(CairnError):
        scripts(repo, pins.model_copy(update={"manifest": new}))


def test_duplicate_and_missing_exact_symbols_do_not_fall_back(repo):
    body = "def read_invoice(): pass\n"
    pins, items = prepare(repo, first=body, second=body)
    assert query(repo, pins, items, "read_invoice") == ("AMBIGUOUS", [])
    assert query(repo, pins, items, "edit_invoice") == ("ABSENT", [])
    reason, targets = query(repo, pins, items[:1], "read_invoice")
    assert reason == "SYMBOL" and targets == [(items[0].title, "read_invoice:1")]


def test_requests_cannot_grant_authority_or_embed_host_pins():
    with pytest.raises(ValidationError):
        Recall.model_validate({"task": "check", "previous": "a" * 40})
    with pytest.raises(ValidationError):
        Pins(project="ok", workspace="ok", head="HEAD", revision="a" * 40)
    with pytest.raises(ValidationError):
        Manifest(path="../pyproject.toml", sha256="0" * 64)
    assert "room" not in _topics("mushroom", identifier=True)
    assert "stock" not in _topics("binocular", identifier=True)
    assert "configuration" in _topics("envmanager", identifier=True)
    assert not _topics("检查一下这个 function 的结果")


def test_previous_is_only_for_continuation_or_supported_candidates(repo):
    pins, records = prepare(repo, alpha="def send_invoice(): pass\n")
    pins = pins.model_copy(update={"previous": pins.head})
    for task in ("继续", "Resume the previous work"):
        assert query(repo, pins, records, task) == (
            "PREVIOUS",
            [("pkg/alpha.py", "send_invoice:1")],
        )
        assert query(repo, pins, (), task) == ("ABSENT", [])
    assert query(repo, pins, records, "Continue adjusting gravity") == ("ABSENT", [])
    assert query(repo, pins, records, "get_weather") == ("ABSENT", [])
    with pytest.raises(CairnError, match="INVALID_REQUEST"):
        query(repo, pins, records, "pkg/alpha.py")


def test_separate_named_implementations_and_outside_prior(repo):
    pins, records = prepare(
        repo,
        orders="def save_order(): pass\n",
        finance="def issue_invoice(): pass\n",
        offers="def archive_offer(): pass\n",
    )
    expected = {"pkg/orders.py", "pkg/finance.py"}
    for source in (records, tuple(reversed(records))):
        reason, found = query(repo, pins, source, "save_order and issue_invoice")
        assert reason == "SYMBOL" and {path for path, _ in found} == expected


def test_related_variants_support_real_definitions(repo):
    pins, records = prepare(
        repo,
        catalog="def neighboring(): pass\n",
        policy="def preserved(): pass\n",
        ui="def validation(): pass\n",
    )
    for text, target in (("neighbours", "catalog"), ("preserve", "policy")):
        reason, entries = query(repo, pins, records, text)
        assert reason == "MATCH" and entries[0][0] == f"pkg/{target}.py"


def test_different_subject_in_last_delivery_is_not_injected(repo):
    pins, records = prepare(
        repo, first="def send_order(): pass\n", second="def submit_invoice(): pass\n"
    )
    from cairn.first_contact.select import select

    reason, leads = select(repo, list(records), "order", "", frozenset({"pkg/second.py"}), ())
    assert reason == "MATCH" and [lead.record.title for lead in leads] == ["pkg/first.py"]


def test_navigation_and_closest_symbol_visible_together(repo):
    pins, records = prepare(repo, core=MAIN + "def lookup_customer(): pass\n")
    reason, found = query(repo, pins, records, "Look up invoice for customer")
    assert reason == "ENTRY" and found == [("pkg/core.py", "lookup_customer:3, main:2")]
