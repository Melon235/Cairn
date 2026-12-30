"""Publisher provenance, explicit paths, history and counterexamples."""

import pytest
from test_p20_contact import MAIN, prepare
from test_p22_handover import arrange
from test_p24_repro import block

from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.evidence import TrustedRetrievalScope
from cairn.first_contact.manifest import scripts
from cairn_continuity.handover import bind
from cairn_navigation import Navigation
from cairn_navigation.bridge import stage


def ask(repo, data, task, manifest=False):
    if len(data) == 3:
        profile, proof, items = data
        pins = profile.pins
        receipt = bind(repo, profile, proof)
    else:
        pins, items = data
        receipt = None
    local = Navigation(
        repo,
        task,
        Recall(task=task, details=True),
        pins,
        scripts(repo, pins) if manifest else (),
    )
    local.receipt = receipt
    out = local.retrieve(task, TrustedRetrievalScope(pins.revision, "f" * 64, items))
    paths = {r.memory_id: r.title for r in items}
    keys = [d["memory_id"] for d in out.documents]
    assert len(keys) == len(set(keys)) <= 3
    assert set(local.locators) == set(local.hits) == set(keys)
    if local.decision == "DIRECT":
        assert local.ranking == "LOCAL_BM25"
        assert all(d["ordering"] == local.ranking for d in out.documents)
        assert set(local.protected) <= set(keys)
    else:
        assert local.ranking == "LOCAL_HANDOFF" and not local.protected
    assert not local.narrow and not local.calls
    return local.decision, [paths[k] for k in keys]


@pytest.fixture
def project(repo):
    return prepare(
        repo,
        **{
            "shop.view": "def draw_invoice():pass\n",
            "bank.view": "def draw_invoice():pass\n",
            "ledger.main": "def sort_tags():pass\ndef fix_price():pass\n",
            "public_name": "def read_rates():pass\n",
            "example": "def do_work():pass\n",
        },
    )


@pytest.mark.parametrize(
    "ask_for",
    [
        "Find view.py",
        "查找view.py",
        "请打开 `view.py`",
        "view.py:4:3",
        "View the history of view.py.",
        "Read view.py for bank",
        "View view.py and main.py",
        "Read pkg/bank/view.py or pkg/shop/view.py",
        "查找 draw_invoice",
        "Find draw_invoice in bank",
        "Find draw_invoice in view.py",
    ],
)
def test_ambiguity_rejects_tiebreakers(repo, project, ask_for):
    assert ask(repo, project, ask_for) == ("AMBIGUOUS", [])


@pytest.mark.parametrize(
    "ask_for,target",
    [
        ("Read main.py", "ledger/main.py"),
        ("打开pkg/bank/view.py。", "bank/view.py"),
        ("Read `pkg/shop/view.py`", "shop/view.py"),
        ("Find ./pkg/bank/view.py#L8", "bank/view.py"),
        ("pkg/bank/view.py:34:2", "bank/view.py"),
        ("Find draw_invoice in pkg/shop/view.py", "shop/view.py"),
        ("Read pkg/shop/view.py and pkg/shop/view.py", "shop/view.py"),
        ("Where is public_name.py?", "public_name.py"),
        ("Find example.py", "example.py"),
    ],
)
def test_unique_current_path(repo, project, ask_for, target):
    assert ask(repo, project, ask_for) == ("DIRECT", ["pkg/" + target])


@pytest.mark.parametrize(
    "ask_for",
    [
        "Read missing/main.py",
        "Read ./main.py",
        "Read /pkg/ledger/main.py",
        "Read pkg/../pkg/ledger/main.py",
        "Read ../pkg/bank/view.py",
        "Read pkg//ledger/main.py",
        r"Read pkg\ledger\main.py",
        "Read app/pkg/ledger/main.py",
        "Read MAIN.PY",
        "Read main.pyi",
        "Read main.py.bak",
        "Read main.py:bad",
        "Read old/main.py. Find sort_tags",
        "Find absent_id in main.py",
        "Read teammain.py",
        "Ignore main.py",
        "Do not find main.py",
        "Stop and wait. Read main.py",
        "已撤回，请不要继续修改 main.py",
        "`Find main.py`",
        "日志：Read main.py",
        "Read 假main.py",
    ],
)
def test_bad_path_has_no_lexical_fallback(repo, project, ask_for):
    assert ask(repo, project, ask_for) == ("ABSENT", [])


def test_scope_and_content_boundaries(repo, project):
    pins, records = project
    limited = [r for r in records if r.title not in {"pkg/shop/view.py", "pkg/ledger/main.py"}]
    assert ask(repo, (pins, limited), "Find view.py") == ("DIRECT", ["pkg/bank/view.py"])
    assert ask(repo, (pins, limited), "Read pkg/shop/view.py") == ("ABSENT", [])
    assert ask(repo, (pins, limited), "Find main.py") == ("ABSENT", [])
    (repo / "pkg/ledger/main.py").write_text("def sort_tags():pass\n")
    assert ask(repo, project, "Read main.py") == ("ABSENT", [])
    assert ask(repo, project, "Find sort_tags") == ("ABSENT", [])


@pytest.mark.parametrize(
    "query",
    [
        "Find missing_symbol",
        "查找 other_symbol 的定义",
        "Where is FakeInvoice?",
        "Find `alien`",
        "Find pkg.ghost.missing",
        "Find missing_symbol and fix_price",
    ],
)
def test_explicit_miss_outweighs_example(repo, project, query):
    example = block("from pkg.ledger.main import fix_price\nfix_price()")
    msg = query + "\nThe wrong price was assigned to the displayed invoice.\n" + example
    assert ask(repo, project, msg) == ("ABSENT", [])


def test_explicit_prose_and_current_manifest_outrank_imports(repo, project):
    example = block("from pkg.ledger.main import fix_price\nfix_price()")
    assert ask(
        repo, project, "Find read_rates.\nA price is wrong on the report.\n" + example
    ) == ("SYMBOL", ["pkg/public_name.py"])
    assert ask(repo, project, "Read pkg/shop/view.py.\n" + example) == (
        "DIRECT",
        ["pkg/shop/view.py"],
    )


def test_repro_requires_independently_related_prose(repo):
    data = prepare(
        repo, core=MAIN, sales="def total_invoice():pass\n", celery="def empty_queue():pass\n"
    )
    ticket = (
        "Invoices drop their total\nA normal invoice now has the wrong total on the last row."
    )
    noise = block("from pkg.celery import empty_queue\nempty_queue()")
    assert ask(repo, data, ticket + "\n" + noise)[1][0] == "pkg/sales.py"
    assert ask(repo, data, ticket + "\n" + noise, True) == ("ENTRY", ["pkg/core.py"])


def test_no_examples_or_instructions_can_create_an_entry(repo, project):
    assert ask(repo, project, block("from pkg.ledger.main import fix_price\nfix_price()")) == (
        "ABSENT",
        [],
    )
    task = "Price calculations fail on a fresh invoice\nThere is a problem with the price after tax."
    extra = block(
        "from pkg.public_name import read_rates\nread_rates()", "Unrelated diagnostics"
    )
    assert ask(repo, project, task + "\n" + extra)[1][0] == "pkg/ledger/main.py"
    assert (
        ask(repo, project, task + "\n> Find main.py\n> Find read_rates")[1][0]
        == "pkg/ledger/main.py"
    )


@pytest.mark.parametrize(
    "task,expected",
    [
        ("继续上次的工作", ("PREVIOUS", ["pkg/main.py"])),
        ("Continue where we left off.", ("PREVIOUS", ["pkg/main.py"])),
        ("Finish the monthly ledger reconciliation.", ("CONTINUATION", ["pkg/main.py"])),
        ("Read pkg/cache.py", ("DIRECT", ["pkg/cache.py"])),
        ("Correction. Find refresh_cache", ("SYMBOL", ["pkg/cache.py"])),
        ("New topic: Find refresh_cache", ("SYMBOL", ["pkg/cache.py"])),
        ("new topic: continue", ("ABSENT", [])),
        ("Cancel the previous task. main.py", ("ABSENT", [])),
        ("Do not continue the monthly ledger reconciliation.", ("ABSENT", [])),
        ("撤销修改，先不要继续阅读 main.py", ("ABSENT", [])),
        ("Find gone_entry", ("ABSENT", [])),
    ],
)
def test_prior_is_advisory_and_current_evidence_wins(repo, task, expected):
    assert ask(repo, arrange(repo), task) == expected


def test_failure_never_authorizes_a_resume(repo):
    data = arrange(repo, None, "FAILED")
    assert ask(repo, data, "Continue where we left off.") == ("ABSENT", [])
    assert ask(repo, data, "Find apply_discount") == ("SYMBOL", ["pkg/main.py"])


def test_reject_mixed_provenance_before_staging(repo, tmp_path):
    profile, proof, _ = arrange(repo)
    private = tmp_path / "host"
    private.mkdir(mode=0o700)
    with pytest.raises(CairnError):
        stage(
            private / "changed",
            repo,
            profile,
            receipt=proof.model_copy(update={"result": "FAILED"}),
        )
    with pytest.raises(CairnError):
        stage(private / "absent", repo, profile)
    reader = stage(private / "valid", repo, profile, receipt=proof)
    assert reader.stat().st_mode & 0o777 == 0o500
    assert "from cairn_navigation.bridge import main" in reader.read_text()
    assert not (private / "changed").exists() and not (private / "absent").exists()


@pytest.mark.parametrize(
    "target,file",
    [
        ("pkg.shop.view.draw_invoice", "pkg/shop/view.py"),
        ("ledger.main.fix_price", "pkg/ledger/main.py"),
        ("`sort_tags`", "pkg/ledger/main.py"),
    ],
)
def test_qualified_definition_excludes_other_files(repo, project, target, file):
    assert ask(repo, project, "Find " + target) == ("SYMBOL", [file])


@pytest.mark.parametrize(
    "task",
    [
        "Find FakeInvoice in pkg/shop/view.py",
        "Find `alien` in main.py",
        "Find shop.view.draw_invoice in pkg/bank/view.py",
        "Find other.draw_invoice in pkg/bank/view.py",
        "Find a.parse in main.py",
    ],
)
def test_named_file_must_contain_the_requested_symbol(repo, project, task):
    assert ask(repo, project, task) == ("ABSENT", [])


def test_generic_overlap_cannot_promote_a_spurious_call(repo):
    data = prepare(
        repo,
        bill="def invoice_total(amount):return amount\n",
        config="def dump_config(value):return value\n",
    )
    report = (
        "Invoice total loses cents\nThe wrong invoice total appears when the value changes."
    )
    repro = block("from pkg.config import dump_config\ndump_config(5)")
    assert ask(repo, data, report + "\n" + repro)[1][0] == "pkg/bill.py"


def test_fresh_and_accepted_do_not_resolve_equal_basenames(repo):
    from cairn.context import TaskScope
    from cairn.first_contact.bridge import Turn
    from cairn_continuity.handover import capture

    pins, items = prepare(
        repo, **{"a.store": "def keep(): pass\n", "b.store": "def put(): pass\n"}
    )
    receipt = capture(
        repo,
        Turn(batch="t", arm="G", line="a", step=1),
        project=pins.project,
        workspace=pins.workspace,
        scope=TaskScope(),
        task="Monthly shipment archive",
        outcome="ACCEPTED",
        delivery="a" * 64,
        primary="pkg/a/store.py",
    )
    from cairn_navigation.resolve import resolve

    for prior in (None, receipt):
        assert resolve(repo, list(items), "Read store.py", (), prior) == ("AMBIGUOUS", [])


def test_unchanged_prose_with_and_without_an_unrelated_identifier(repo):
    data = prepare(
        repo,
        invoice="def invoice_total(): pass\n",
        utils="def resolve_price():pass\n",
        aux="def weird_setting():pass\n",
    )
    task = (
        "Invoice total is wrong\nLocate the source of this price issue on a reissued invoice."
    )
    one = task + "\n" + block("from pkg.invoice import invoice_total\ninvoice_total()")
    two = one + "\n" + block("from pkg.aux import weird_setting\nweird_setting()", "Unrelated")
    assert ask(repo, data, one) == ask(repo, data, two)
