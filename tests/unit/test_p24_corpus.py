"""Eligibility and seal checks that do not need any private material."""

import ast
import copy

import pytest

from cloud.codex.p21.core import Stop, digest, file, load, sha
from cloud.codex.p24 import corpus, fetch, lock, measure, plan


def metadata():
    archive = load(corpus.HERE / "releases.json")["bidict"]
    return {
        "info": {"name": "bidict", "version": "0.23.1"},
        "urls": [
            dict(
                packagetype=k,
                filename=archive[k]["file"],
                yanked=False,
                size=archive[k]["bytes"],
                digests={"sha256": archive[k]["sha256"]},
                url=archive[k]["url"],
                upload_time_iso_8601=archive[k]["time"],
            )
            for k in ("sdist", "bdist_wheel")
        ],
    }


def test_frozen_release_names_versions_and_license_counts():
    path = corpus.HERE / "releases.json"
    assert sha(file(path)) == corpus.RELEASES
    catalog = load(path)
    assert {k: v["version"] for k, v in catalog.items()} == dict(plan.PACKAGES)
    assert sum(s["modules"] for s in catalog.values()) == 60
    assert {s["license"] for s in catalog.values()} == {"MIT", "MPL-2.0"}
    assert measure.source() == lock.READER
    assert fetch.release(metadata(), "bidict", "0.23.1")["sdist"] == catalog["bidict"]["sdist"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("url", "https://example.org/package"),
        ("url", "http://files.pythonhosted.org/packages/test"),
        ("size", False),
        ("size", -1),
        ("size", fetch.CAP + 1),
        ("filename", "../bidict-0.23.1.tar.gz"),
        ("digests", {"sha256": "z" * 64}),
        ("yanked", True),
    ],
)
def test_release_fails_closed(field, value):
    item = metadata()
    item["urls"][0][field] = value
    with pytest.raises((Stop, ValueError)):
        fetch.release(item, "bidict", "0.23.1")


def fixture():
    table = [
        dict(
            file=n,
            language="en",
            symbol=n + "_impl",
            body="Summary\n" + "ordinary long text " * 58,
            proof=f"from test import {n}\nassert {n}()",
            noise=2 if n == "first" else 1,
        )
        for n in ("first", "second")
    ]
    files = {"app/test/" + r["file"] + ".py": f"def {r['symbol']}(): pass\n" for r in table}
    return table, files


def test_pairing_keeps_context_and_target():
    items, files = fixture()
    texts, label = corpus.check_case("test", items, 0, files)
    assert len({digest(x) for x in texts}) == 3
    assert texts[2].startswith(texts[1]) and texts[1].startswith(texts[0])
    assert (
        label["target"] == "app/test/first.py" and label["distractor"] == "app/test/second.py"
    )
    assert all(label["target"] not in text for text in texts)
    assert ast.parse(
        corpus.test_module("test/first.py", "0" * 64, "trial", "assert True", "positive")
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("proof", "import sys\nassert True"),
        ("proof", "from .test import x\nassert x"),
        ("proof", "from test import calculate\ncalculate()"),
        ("proof", "assert True\n#```"),
        ("body", "abc"),
        ("body", "path.py\n" + "a" * 905),
        ("symbol", "missing_function"),
        ("language", "wrong"),
        ("noise", 1),
        ("noise", False),
    ],
)
def test_invalid_material_cannot_enter_the_holdout(field, value):
    table, files = fixture()
    bad = copy.deepcopy(table)
    bad[0][field] = value
    with pytest.raises(Stop):
        corpus.check_case("test", bad, 0, files)


def test_scope_change_preserves_text_answer_and_verification():
    from cloud.codex.p24 import sealed

    cases = corpus.pinned()
    assert len(cases) == 32
    assert digest(load(corpus.HERE / "corpus.json")["payload"]) == sealed.ELIGIBLE
    checks = set()
    texts = set()
    for p in range(1, 5):
        languages = []
        for i in range(1, 5):
            first, second = (cases[f"{p}-{i}-{s}"] for s in plan.SCOPES)
            assert first["subjects"] != second["subjects"]
            for key in ("texts", "labels", "tests", "language"):
                assert first[key] == second[key]
            assert sorted(first["tests"]) == ["distractor", "interrupt", "positive", "sequence"]
            languages.append(first["language"])
            checks.update(first["tests"].values())
            texts.update(t[0] for t in first["texts"])
        assert sorted(languages) == ["en", "en", "zh", "zh"]
    assert (len(checks), len(texts)) == (64, 48)
