"""A static example must point to fresh, published, scoped code."""

import pytest
from test_p20_contact import prepare
from test_p24_repro import block

from cairn.dsh_recall import Recall
from cairn.evidence import TrustedRetrievalScope
from cairn_navigation import Navigation
from cairn_reports import Reports
from cairn_reports.example import reference
from cairn_reports.ranking import place, text_leads
from cairn_reports.topics import topics

SOURCE = "class Basket:\n    def calculate_charge(self,units): return units\n"
QUERY = block(
    "from pkg.lib import Basket\nbasket = Basket()\nassert basket.calculate_charge(2) == 2"
)
WORDS = topics("The Basket loses its calculated charge.")


def lookup(root, items, task=QUERY, keywords=WORDS):
    return reference(root, list(items), task, keywords)


def test_constructor_never_infers_a_runtime_method(repo):
    _, items = prepare(repo, lib=SOURCE)
    hint = lookup(repo, items)
    assert hint.lead.lines == ("Basket:1",)
    assert hint.declared == {"basket"}
    # Only actual declarations in the class are candidate terms.
    assert "charge" in hint.internal
    assert "basket" in hint.distinct
    (repo / "pkg/lib.py").write_text(SOURCE + "\n")
    assert not lookup(repo, items)


@pytest.mark.parametrize(
    "call",
    [
        "import pkg.lib as m\nm.Basket.calculate_charge(None,2)",
        "from pkg.lib import Basket as B\nB.calculate_charge(None,2)",
        "import pkg.lib\npkg.lib.Basket.calculate_charge(None,2)",
    ],
)
def test_qualified_method_requires_a_real_declaration(repo, call):
    _, items = prepare(repo, lib=SOURCE)
    hint = lookup(repo, items, block(call))
    assert hint.lead.lines == ("Basket.calculate_charge:2",)
    omitted = [r.model_copy(update={"body": "Basket:1"}) for r in items]
    assert lookup(repo, omitted, block(call)) is None


@pytest.mark.parametrize(
    "code",
    [
        "class Basket: pass",
        SOURCE + "    calculate_charge = None\n",
        SOURCE + "    def calculate_charge(self,units): pass\n",
        SOURCE + "Basket = None\n",
        SOURCE + "from elsewhere import *\n",
        "class Other:\n    def calculate_charge(self,v): pass\nclass Basket(Other): pass\n",
    ],
)
def test_uncertain_methods_do_not_count(repo, code):
    _, items = prepare(repo, lib=code)
    assert (
        lookup(
            repo, items, block("from pkg.lib import Basket\nBasket.calculate_charge(None,2)")
        )
        is None
    )


@pytest.mark.parametrize(
    "route",
    [
        "from .lib import Basket",
        "from pkg.lib import Basket",
        "from .lib import Basket as Bucket\n__all__=['Bucket']",
    ],
)
def test_static_package_alias_requires_both_sources_and_must_be_inside_the_scope(repo, route):
    _, items = prepare(repo, __init__=route + "\n", lib=SOURCE)
    call = "Bucket" if "Bucket" in route else "Basket"
    query = block(f"from pkg import {call}\n{call}()")
    assert lookup(repo, items, query).lead.record.title == "pkg/lib.py"
    for removed in ("pkg/lib.py", "pkg/__init__.py"):
        assert not lookup(repo, [v for v in items if v.title != removed], query)
        omitted = [
            v.model_copy(update={"body": "absent:8"}) if v.title == removed else v
            for v in items
        ]
        assert not lookup(repo, omitted, query)
    (repo / "pkg/__init__.py").write_text(route + "\n# change")
    assert not lookup(repo, items, query)


@pytest.mark.parametrize(
    "route",
    [
        "from ...lib import Basket",
        "from remote.lib import Basket",
        "from .other import Basket",
        "from .lib import *",
        "from .lib import Basket\nBasket=object",
        "from .lib import Basket\n__all__=[]",
    ],
)
def test_outside_ambiguous_and_two_hops_do_not_supply_a_hint(repo, route):
    _, items = prepare(
        repo,
        __init__=route + "\n",
        lib=SOURCE,
        other="from .lib import Basket\n__all__=['Basket']",
    )
    assert lookup(repo, items, block("from pkg import Basket\nBasket()")) is None


@pytest.mark.parametrize(
    "task",
    [
        "Find local_account",
        "Read rule.py",
        "Read /tmp/rule.py",
        "Locate not_here",
        "Revoked. Stop and wait.",
        "不要继续。",
        "Continue where we left off.",
        "Read pkg/a/rule.py",
    ],
)
def test_history_stops_explicit_paths_and_ambiguity_are_untouched(repo, task):
    pins, data = prepare(
        repo,
        **{"a.rule": "def local_account():pass\n", "b.rule": "def remote_account():pass\n"},
    )
    states = []
    for cls in (Navigation, Reports):
        engine = cls(repo, task, Recall(task=task, details=True), pins, ())
        answer = engine.retrieve(task, TrustedRetrievalScope(pins.revision, "f" * 64, data))
        states.append((engine.decision, answer, engine.locators, engine.hits))
    assert states[0] == states[1]


def test_one_shared_word_and_a_mislabeled_example_do_not_win(repo):
    _, items = prepare(repo, lib=SOURCE, main="def empty_basket_handler(): pass\n")
    hint = lookup(repo, items)
    assert not hint.distinct
    leads = text_leads(repo, list(items), "Fix empty handler")
    assert leads[0].record.title == "pkg/main.py"
    assert place(leads, hint, topics("Fix empty handler"))[0] == leads[0]
    assert place(leads, None, frozenset()) == leads


@pytest.mark.parametrize(
    "code,expected",
    [
        ("import pkg.lib as t\nx=t.Basket()\nx.calculate_charge(2)", True),
        ("from pkg.lib import Basket as C\nx=C()\nx.calculate_charge(2)", True),
        ("from pkg.lib import Basket\nx=Basket()\ny.calculate_charge(2)", False),
        ("from pkg.lib import Basket\nx=Basket()\nx=[]\nx.calculate_charge(2)", False),
        ("from pkg.lib import Basket\nx=Basket()\nx.note()", False),
        ("from pkg.lib import Basket\nx=Basket()\nprint('x.calculate_charge(2)')", False),
    ],
)
def test_non_called_peer_does_not_supply_a_term(repo, code, expected):
    _, items = prepare(repo, lib=SOURCE + "    def note(self): pass\n")
    hint = lookup(repo, items, block(code))
    assert ("charge" in hint.internal) == expected


@pytest.mark.parametrize(
    "code",
    [
        "from pkg.lib.Basket import calculate_charge\ncalculate_charge(1)",
        "import pkg.lib.Basket as B\nB.calculate_charge(1)",
        "import pkg.lib.Basket\npkg.lib.Basket.calculate_charge(1)",
    ],
)
def test_explicit_missing_module_never_falls_back_to_a_class(repo, code):
    _, items = prepare(repo, lib=SOURCE)
    assert not lookup(repo, items, block(code))


def test_do_not_follow_a_reexport_into_another_checkout(repo):
    _, items = prepare(
        repo, **{"a.shop.__init__": "from .lib import Basket\n", "b.shop.lib": SOURCE}
    )
    assert lookup(repo, items, block("from shop import Basket\nBasket()")) is None


def test_bilingual_terms_are_non_executable_evidence_only():
    assert "sort" in topics("排序")
    assert "token" in topics("分词")
    assert "nested" in topics("嵌套")
    assert not topics("module value name and the function")


def test_calling_a_module_alias_is_not_calling_a_named_export(repo):
    _, items = prepare(repo, __init__="def serve(): pass\n")
    assert not lookup(repo, items, block("import pkg.serve as s\ns()"))


@pytest.mark.parametrize(
    "caption",
    [
        "Unrelated diagnostic from the same terminal",
        "同一个终端里另一项无关检查",
        "## Minimal reproduction",
        "最小复现：",
    ],
)
def test_fence_labels_and_data_do_not_become_rank_terms(caption):
    from cairn_reports.ranking import narrative

    prose = "Basket total is stale\nThe price changes after the page reloads."
    code = block("from other import make_charge\nprint(make_charge('basket'))", caption)
    assert narrative(prose + "\n\n" + code) == narrative(prose)
    assert "Unrelated symptoms" in narrative("Unrelated symptoms\n" + code)


def test_real_report_and_two_conflicting_examples(repo):
    from cairn_reports.ranking import select_report

    pins, items = prepare(repo, lib=SOURCE, prices="def charge_tax(): pass\n")
    text = "Basket charge calculation fails\nThe Basket charge is wrong at checkout."
    example = text + "\n" + QUERY
    conflict = block("from pkg.prices import charge_tax\ncharge_tax()")

    def choose(q):
        leads, supported = select_report(repo, list(items), q)
        return [v.record.title for v in leads], supported

    plain, _ = choose(text)
    answer, supported = choose(example)
    assert supported and answer[0] == "pkg/lib.py"
    for x, y in ((QUERY, conflict), (conflict, QUERY)):
        assert choose(text + "\n" + x + "\n" + y) == (plain, False)
    engine = Reports(repo, example, Recall(task=example, details=True), pins, ())
    found = engine.retrieve(example, TrustedRetrievalScope(pins.revision, "f" * 64, items))
    assert engine.decision == "REPORT"
    ids = [d["memory_id"] for d in found.documents]
    mapping = {v.memory_id: v.title for v in items}
    assert [mapping[k] for k in ids] == answer[:3]
    assert len(ids) == len(set(ids)) <= 3
    assert set(ids) == engine.hits.keys() == engine.locators.keys()
    assert engine.locators[ids[0]] == "Basket:1"


def test_never_fill_an_empty_narrative_from_an_example(repo):
    from cairn_reports.ranking import select_report

    _, items = prepare(repo, lib=SOURCE)
    assert select_report(repo, list(items), QUERY) == ([], False)
