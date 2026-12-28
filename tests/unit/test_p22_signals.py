"""Only a diagnostic. Do not enable the extra ranking terms in the product."""

from types import SimpleNamespace

import pytest

from cairn_continuity.reports import Intent
from cloud.codex.p21.core import Stop
from cloud.codex.p22 import cue_study, signals


@pytest.mark.parametrize(
    "code,expected",
    [
        ("import orders as o\no.load_data()", {"load_data"}),
        (
            "import orders.sub as lib\nobj=lib.open_invoice()\nobj.total_cost()",
            {"open_invoice", "total_cost"},
        ),
        ("from orders import lookup as f\nf()", {"lookup"}),
        (
            "from orders.details import Lookup\nx=Lookup()\nx.verify_total()",
            {"Lookup", "verify_total"},
        ),
        (
            ">>> import orders as lib\n>>> lib.open_invoice()\nreported.value()",
            {"open_invoice"},
        ),
        ("from other import lookup\nlookup()", set()),
        ("import orders_v2 as lib\nlib.open_invoice()", set()),
        ("from .orders import lookup\nlookup()", set()),
        ("from orders import *\nlookup()", set()),
        ("import orders as o\no=foreign()\no.lookup()", set()),
        ("from orders import lookup\nimport other as lookup\nlookup()", set()),
        ("import orders as o\nignore=(o:=other)\no.lookup()", set()),
        ("import orders as o\nfor x in items:\n    o.lookup()\no.after()", set()),
        ("import orders as o\no._private()", set()),
        ("import orders as o\nprint('o.lookup()') # o.lookup()", set()),
        ("import orders as o\no.lookup(", set()),
        ("from orders import lookup\nvalue = lookup", set()),
        ("import orders\norders = 'x'\norders.lookup()", set()),
        ("import orders\norders.run_job(content='other.name()')", {"run_job"}),
    ],
)
def test_only_syntactic_calls_in_simple_project_bindings(code, expected):
    assert signals.inferred(code, "orders") == expected


def test_only_complete_short_python_blocks():
    assert list(signals.blocks("~~~Python\nfoo()\n~~~")) == ["foo()"]
    for example in (
        "foo()",
        "~~~python\nfoo()",
        "~~~python\nfoo()\n~~~~",
        "~~~bash\nfoo()\n~~~",
        "~~~py\n" + "a\n" * 101 + "~~~",
        "~~~\n" + "a" * 8193 + "\n~~~",
        "a" * 32769 + "\n~~~\na()\n~~~",
    ):
        assert not list(signals.blocks(example))


FACTS = [SimpleNamespace(body="Box.load_data:12\nquote:42")]
CODE = "~~~python\nimport orders as o\no.load_data()\no.undeclared()\n~~~"


def test_only_an_existing_declaration_can_augment_a_report():
    job = Intent(report=True, subject="Failed to load a record\nIncorrect results")
    other, n = signals.extend(job, CODE, "orders", FACTS)
    assert n == 1 and other.subject == job.subject + "\nload_data"
    assert other.report and not other.names and not other.excluded
    assert signals.extend(job, CODE, "others", FACTS) == (job, 0)
    assert signals.extend(other, CODE, "orders", FACTS) == (other, 0)


@pytest.mark.parametrize(
    "job",
    [
        Intent(),
        Intent(names=("absent",)),
        Intent(excluded=True),
        Intent(names=("load_data",), report=True, subject="Title"),
        Intent(report=True, subject=""),
    ],
)
def test_signals_cannot_rescue_an_abstention_or_override_a_name(job):
    assert signals.extend(job, CODE, "orders", FACTS) == (job, 0)


def test_too_many_new_terms_is_a_refusal():
    names = [f"extra_{i}" for i in range(9)]
    code = "~~~\nimport orders as o\n" + "\n".join(f"o.{v}()" for v in names) + "\n~~~"
    job = Intent(report=True, subject="Unexpected behavior\nWrong type")
    assert signals.extend(job, code, "orders", [SimpleNamespace(body="\n".join(names))]) == (
        job,
        0,
    )


def test_probe_draws_from_current_view_without_using_the_target():
    msg = cue_study.perturbation("orders", FACTS, "Cannot quote")
    assert "probe_api.load_data()" in msg
    assert "Box" not in msg and ":12" not in msg
    with pytest.raises(Stop):
        cue_study.perturbation("orders", FACTS, "load_data quote")


def identical():
    return [
        dict(
            tag=tag,
            n=n,
            size=0,
            marked=0,
            base_stable=True,
            candidate_stable=True,
            **{k: value for k in cue_study.FIELDS},
        )
        for tag in cue_study.SOURCES
        for n, value in enumerate(cue_study.registered(tag), 1)
        if value is not None
    ]


@pytest.mark.parametrize(
    "fault", ["rank", "order", "size", "probe", "same", "missing", "excess", "impute"]
)
def test_keep_each_original_denominator_and_do_not_impute_interrupted_dispatches(fault):
    rows = identical()
    data = cue_study.summarize(rows)
    assert len(rows) == 55 and sum(v["assigned"] for v in data.values()) == 56
    assert data["M_packages"]["n"] == 5 and all(v["extended"] == 0 for v in data.values())
    if fault == "rank":
        rows[0]["base"] = (rows[0]["base"] + 1) % 4
    elif fault == "order":
        rows.reverse()
    elif fault == "size":
        rows[1]["size"] = True
    elif fault == "probe":
        rows[0]["marked_candidate"] = 4
    elif fault == "same":
        rows[-1]["candidate_stable"] = 1
    elif fault == "missing":
        rows.pop()
    elif fault == "excess":
        rows.append(rows[0])
    else:
        rows.insert(-2, dict(rows[-1], n=8))
    with pytest.raises(Stop):
        cue_study.summarize(rows)
