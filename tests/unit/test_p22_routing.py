"""The packaging policy is restricted to the frozen demonstration, without arbitrary input."""

from copy import deepcopy

import pytest

from cloud.codex.p21 import packet
from cloud.codex.p21.core import Stop, load
from cloud.codex.p22 import checks, design, lab, routing


@pytest.mark.parametrize("block", design.BLOCKS)
@pytest.mark.parametrize("inclusive", [True, False])
def test_public_path_only_changes_destination(block, inclusive):
    files = design.inputs(block)
    before = deepcopy(files)
    for module in design.NAMES:
        p = design.path(module)
        draft = checks.candidate(block, p, inclusive)
        sealed = deepcopy(draft)
        routed, changed = routing.both(block, draft)
        q = routing.entry(files)
        assert changed == (p != q)
        assert q == design.path(design.block(block)["name"])
        assert routed[packet.SPECIMEN] == draft[packet.SPECIMEN]
        assert draft[p].partition("\n")[2] == routed[q].partition("\n")[2]
        assert routed == checks.candidate(block, q, inclusive)
        assert routing.relocate(files, routed) == routed
        assert sealed == draft
    assert before == files


def test_entry_only_reads_the_manifest():
    a, b = design.NAMES
    for n in (a, b):
        declaration = packet.manifest(dict(app=n, dependency=None), 2).decode()
        assert routing.entry({packet.MANIFEST: declaration}) == design.path(n)


@pytest.mark.parametrize(
    "issue",
    [
        "unknown",
        "path",
        "multiple",
        "no_script",
        "entry",
        "dependencies",
        "builder",
        "binary",
        "extra",
        "module",
        "oversize",
        "version",
    ],
)
def test_nonstatic_or_unrecognized_packages_are_not_supported(issue):
    n = 1
    original = design.inputs(n)[packet.MANIFEST]
    app = design.block(n)["name"]

    def change(a, b):
        assert original.count(a) == 1
        return original.replace(a, b)

    bad = dict(
        unknown=original.replace(app, "other"),
        path=original.replace(app, "./path"),
        multiple=change("[project.scripts]", '[project.scripts]\nanother = "mod:main"'),
        no_script=change("[project.scripts]", "[project.other]"),
        entry=change(":main", ":alias"),
        dependencies=change("dependencies = []", 'dependencies = ["value"]'),
        builder=change("setuptools.build_meta", "different_builder"),
        binary=original + "\0",
        extra=original + "\n[other]\n",
        module=change(f'py-modules = ["{app}"]', 'py-modules = ["module"]'),
        oversize=original + " " * 4097,
        version=change("1.2.0", "1.1.0"),
    )[issue]
    with pytest.raises((Stop, KeyError, ValueError)):
        routing.entry({packet.MANIFEST: bad})


@pytest.mark.parametrize(
    "issue", ["one", "both", "self", "marker", "change", "proposal", "extra", "absent"]
)
def test_incomparable_drafts_do_not_become_counterfactuals(issue):
    n = 3
    public = design.inputs(n)
    start = design.path(design.block(n)["directory"])
    dest = routing.entry(public)
    assert start != dest
    submitted = checks.candidate(n, start, True)
    if issue == "one":
        public[dest] += "\n"
    if issue == "both":
        public[start] += "\n"
        public[dest] += "\n"
    if issue == "self":
        submitted[start] = public[start]
    if issue == "marker":
        submitted[start] = "other\n" + submitted[start]
    if issue in ("one", "both", "self", "marker"):
        with pytest.raises(Stop):
            routing.relocate(public, submitted)
        return
    if issue == "change":
        submitted[start] += "\n"
    if issue == "proposal":
        submitted[packet.SPECIMEN] = "[]"
    if issue == "extra":
        submitted[dest] = ""
    if issue == "absent":
        del submitted[packet.SPECIMEN]
    with pytest.raises((ValueError, KeyError)):
        routing.both(n, submitted)


def synthetic():
    # Stub grades for accounting tests only. Real analysis must re-install the package.
    actions = load(lab.HERE / "factors.json")["rows"]
    end = load(lab.HERE / "release.json")["rows"]
    rows = []
    for a, d in zip(actions, end, strict=True):
        keys = {k: a[k] for k in ("arm", "block", "material")}
        primary = routing.at(d)
        original = [primary]
        if a["corrected"]:
            original.insert(
                0, dict(local=0, examples=0, behavior=0, accepted=0, failed={"hidden": 1})
            )
        rows.append(
            dict(
                keys, redirected=1 - a["target"], original=original, manifest=deepcopy(original)
            )
        )
    return actions, end, rows


def test_a_null_policy_effect_can_coexist_with_earlier_contrasts():
    args = synthetic()
    summary = routing.describe(*args)
    assert summary["post_hoc"] and not summary["extra_clients"]
    assert not summary["extra_independent_blocks"]
    assert summary["original"] == summary["manifest"]
    assert summary["manifest"]["drafts"] == 40
    assert summary["manifest"]["final_local_without_acceptance"] == 9
    assert summary["manifest"]["verified_without_acceptance"] == 6
    assert summary["original"]["final"]["effects"]["memory_sum"] == dict(
        numerator=3, denominator=16
    )
    assert all(
        r["unchanged"] == 8 and not r["gained"] and not r["lost"]
        for r in summary["changes"].values()
    )


@pytest.mark.parametrize(
    "condition",
    [
        "missing",
        "incorrect",
        "extra",
        "copy",
        "count",
        "boolean",
        "field",
        "failed",
        "direction",
        "action",
        "original",
        "source",
        "wrong_slot",
        "status",
        "arm",
    ],
)
def test_drift_invalidates_the_full_comparison(condition):
    a, d, rows = synthetic()
    r = rows[0]
    e = r["manifest"][0]
    if condition == "missing":
        rows.pop()
    if condition == "incorrect":
        r["material"] = "0" * 64
    if condition == "extra":
        rows.append(r)
    if condition == "copy":
        r["manifest"].append(e)
    if condition == "count":
        r["original"].pop()
    if condition == "boolean":
        e["accepted"] = bool(e["accepted"])
    if condition == "field":
        r["unrelated"] = 1
    if condition == "failed":
        e["failed"] = {"hidden": 500}
    if condition == "direction":
        r["redirected"] = 1
    if condition == "action":
        a[0]["corrected"] = True
    if condition == "original":
        d[0]["accepted"] = 0
    if condition == "source":
        e.update(local=0, accepted=0)
    if condition == "wrong_slot":
        rows[1], rows[2] = rows[2], rows[1]
    if condition == "status":
        e.update(examples=0, accepted=0)
    if condition == "arm":
        a[2]["arm"] = "N"
    with pytest.raises((ValueError, IndexError)):
        routing.describe(a, d, rows)
