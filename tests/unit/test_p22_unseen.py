"""Disjoint holdout tests are label free. Use a two-file fixture, never the real subjects."""

from copy import deepcopy

import pytest

from cloud.codex.p21.core import Stop, digest, sha
from cloud.codex.p22 import (
    field,
    opening,
    paired,
    sample,
    selection,
    unseen,
    variations,
    verdict,
)

MAIN = "pkg/core.py"
BODY = b"# demo\n\ndef invoice_total(): return 1\n"
TREE = {MAIN: BODY, "pkg/tester.py": b"def debug_flag(): return False\n"}
FIRST = dict(title=MAIN, text="invoice_total:3", kind="IMPLEMENTATION_FACT")
TEXT = "Invoice export fails.\r\nFind invoice_total"


def source(n, *, target=None, project=selection.DJ):
    return dict(
        identity=f"item{n}",
        project=project,
        base=f"{n:040x}",
        target=target or f"path{n}.py",
        text=TEXT + str(n),
    )


def test_holdout_deduplicates_ids_text_base_and_target_before_enforcement():
    rows = [source(i, target=f"{i % 5}.py") for i in range(12)]
    other = [source(20 + i, project="pydata/xarray") for i in range(10)]
    all_rows = rows + other + [dict(other[0])]
    with pytest.raises(Stop):
        sample.sample(all_rows + [dict(other[0], target="different.py")])
    chosen = sample.sample(all_rows)
    assert sample.sample(list(reversed(all_rows))) == chosen
    assert len(chosen) == 9
    assert len({(r["project"], r["target"]) for r in chosen}) == 9
    assert all(len({r[k] for r in chosen}) == 9 for k in ("identity", "base", "text"))


def test_historical_and_first_wave_files_are_both_excluded(monkeypatch):
    old = source(1)
    follow = source(2, project="pydata/xarray")
    recent = source(3)
    current = source(4)
    overlap = [source(i, target=old["target"]) for i in range(5, 7)]
    overlap.append(source(7, target=recent["target"]))
    overlap.append(dict(source(8), text=old["text"]))
    overlap.append(dict(source(9), base=recent["base"]))
    overlap.append(dict(source(10), identity=recent["identity"]))
    django = [
        dict(
            x, controls=["one", "two"], text=x["text"] + " supporting facts to keep long enough"
        )
        for x in (old, recent, current, *overlap)
    ]
    monkeypatch.setattr(selection.old, "select", lambda _: [django[0]])
    monkeypatch.setattr(selection.confirm, "select", lambda _: [follow])
    monkeypatch.setattr(selection.old, "candidates", lambda _: django)
    monkeypatch.setattr(
        selection.confirm,
        "eligible",
        lambda _: [
            dict(
                follow,
                identity="new",
                base="a" * 40,
                text=TEXT + " secondary facts to keep long enough",
            )
        ],
    )
    monkeypatch.setattr(selection, "plan", lambda _: selection.PLAN)
    monkeypatch.setattr(selection, "select", lambda _: [django[1]])
    assert selection.pools([], [], disjoint=True) == [django[2]]


@pytest.mark.parametrize("n", [1, 2])
def test_probes_only_append_to_the_original(n):
    assert variations.prompt(TEXT, n, "original", TREE) == TEXT
    assert variations.prompt(TEXT, n, "example", TREE).endswith("debug_flag")
    absent = variations.prompt(TEXT, n, "missing", TREE)
    assert absent.startswith(TEXT + "\n\n")
    token = absent.split()[-1]
    assert token not in TEXT and all(token.encode() not in b for b in TREE.values())
    with pytest.raises(Stop):
        variations.prompt(TEXT, n, "missing", dict(TREE, other=token.encode()))
    with pytest.raises(Stop):
        variations.prompt(TEXT, n, "example", {MAIN: BODY})


def result(task=TEXT):
    info = dict(view="5" * 64, size=101, candidates=[[sha(MAIN.encode()), 62]])
    return dict(
        status="OK",
        row=dict(
            arm="G",
            input=digest(task),
            route="SYMBOL",
            shown=1,
            detail=1,
            messages=3,
            opened=[opening.receipt(MAIN, BODY, 3)],
            **{m: deepcopy(info) for m in field.METHODS},
        ),
    )


@pytest.mark.parametrize("broken", ["path", "offset", "body", "kind", "no_line", "oversized"])
def test_dsh_returned_line_is_verified_before_counting_it(tmp_path, broken):
    page = opening.request(FIRST)
    assert page == dict(file_path=MAIN, offset=3, limit=1)
    response = f"<path>{tmp_path / MAIN}</path>\n<type>file</type>\n<content>\n3: def invoice_total(): return 1\n</content>"
    assert opening.checked(FIRST, tmp_path, BODY, response) == opening.receipt(MAIN, BODY, 3)
    info = dict(FIRST)
    if broken == "path":
        response = response.replace(MAIN, "pkg/tester.py")
    elif broken == "offset":
        response = response.replace("3: ", "1: ")
    elif broken == "body":
        response = response.replace("return 1", "return 2")
    elif broken == "kind":
        info["kind"] = "BUSINESS_RULE"
    elif broken == "oversized":
        info["text"] = "invoice_total:9999999"
    else:
        info["text"] = "invoice_total"
    with pytest.raises(Stop):
        opening.checked(info, tmp_path, BODY, response)


@pytest.mark.parametrize(
    "wrong", ["id", "source", "number", "digest", "swapped", "messages", "missing", "dropped"]
)
def test_check_signed_input_and_opened_page_against_same_version(wrong):
    record = result()
    field.validate(record, TEXT, TREE, page=True)
    with pytest.raises(Stop):
        field.validate(record, TEXT, TREE)
    row = record["row"]
    proof = row["opened"][0]
    if wrong == "id":
        proof[0] = "a" * 64
    if wrong == "source":
        proof[1] = "a" * 64
    if wrong == "number":
        proof[2] = 1
    if wrong == "digest":
        proof[3] = "a" * 64
    if wrong == "swapped":
        row["candidate"]["candidates"][0][0] = sha(b"pkg/tester.py")
    if wrong == "messages":
        row["messages"] = 2
    if wrong == "missing":
        row["opened"] = []
    if wrong == "dropped":
        row["detail"] = 0
    with pytest.raises((Stop, ValueError)):
        field.validate(record, TEXT, TREE, page=True)


def test_no_reissue_or_relabel_after_interruption(tmp_path, monkeypatch):
    monkeypatch.setattr(field, "live", lambda *args, **kwargs: pytest.fail("duplicate"))
    monkeypatch.setattr(unseen, "version", lambda: "v1")
    meta = dict(version="v1", number=1, trial="original")
    path = tmp_path / "01.intent"
    field.commit(path, meta)
    entry = unseen.issue(tmp_path, 1, meta, TEXT, TREE, "pkg", True)
    assert entry["entry"] == dict(observation=dict(status="INTERRUPTED"), image=None)
    assert unseen.issue(tmp_path, 1, meta, TEXT, TREE, "pkg", True) == entry
    with pytest.raises(Stop):
        unseen.issue(tmp_path, 1, dict(meta, trial="missing"), TEXT, TREE, "pkg", True)


def test_jobs_in_the_same_order_only_after_originals():
    jobs = unseen.schedule()
    assert len(jobs) == len(set(jobs)) == 48
    assert jobs[:16] == [(i, "original") for i in range(1, 17)]
    assert jobs[-1] == (16, "missing")


def table():
    rows = {t: [] for t in sample.TRIALS}
    for n, p in enumerate(sample.projects(), 1):
        for t in rows:
            item = result()
            if t == "missing":
                item["row"].update(detail=0, opened=[], messages=1, shown=0, route="ABSENT")
                item["row"]["candidate"]["candidates"] = []
            row = verdict.row(n, t, dict(project=p, target=MAIN), TREE, TEXT, item, result())
            row["files"] = sample.FILES - sample.COUNT + 1 if n == 1 else 1
            rows[t].append(row)
    return rows


def test_probes_cannot_inflate_the_position_or_correct_open_count():
    rows = table()
    out = verdict.summarize(rows)
    assert out["eligible"]
    assert out["actual_opens"] == out["details"] == 32 and out["requests"] == 112
    assert out["ranges"]["packages"]["opened_target"] == 13
    assert out["ranges"]["django"]["counts"]["candidate"]["n"] == 3
    probes = out["probes"]
    assert probes["paired"] == probes["unchanged"] == probes["absent"] == 16
    assert probes["false_positive"]["candidate"] == 0
    assert probes["false_positive"]["strict"] == 16
    rows["example"][0]["stable"] = 0
    assert not verdict.summarize(rows)["eligible"]


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "position",
        "opened",
        "stable",
        "out",
        "count",
        "choice",
        "order",
        "substitute",
        "skip",
    ],
)
def test_public_summaries_refuse_swaps_missing_or_impossible_counts(fault):
    rows = table()
    if fault == "missing":
        rows["missing"].pop()
    if fault == "position":
        rows["missing"][0]["guided"]["rank"] = 1
    if fault == "opened":
        rows["original"][1]["opened"] = 0
    if fault == "stable":
        rows["example"][0]["candidate"]["bytes"] += 2
    if fault == "out":
        rows["original"][1]["within"] = 0
    if fault == "count":
        rows["example"][1]["files"] += 1
    if fault == "choice":
        rows["original"][0]["candidate"]["count"] = 8
    if fault == "order":
        rows["original"].reverse()
    if fault == "substitute":
        rows["original"] = rows["example"]
    if fault == "skip":
        rows["example"][1]["status"] = "CLIENT"
    with pytest.raises(Stop):
        verdict.summarize(rows)


def test_technical_errors_remain_in_the_denom_and_block_interpretation():
    rows = table()
    for k in ("original", "example"):
        row = verdict.row(
            1,
            k,
            dict(project=selection.DJ, target=MAIN),
            TREE,
            TEXT,
            dict(status="CLIENT"),
            dict(status="CLIENT"),
        )
        row["files"] = rows[k][0]["files"]
        rows[k][0] = row
    z = verdict.summarize(rows)
    assert not z["eligible"]
    assert z["ranges"]["django"]["counts"]["candidate"]["technical"] == 1
    assert z["probes"]["paired"] == 15
    assert z["sessions"] == 48 and z["status"]["CLIENT"] == 2


def pair(n):
    old = dict(
        phase="RAN",
        wheel="a" * 64,
        tests="c" * 64,
        exit=1,
        extra=0,
        events=["FAIL", "ERROR", "PASS", "PASS"],
    )
    fixed = dict(old, wheel="b" * 64, exit=0, events=["PASS"] * 4)
    return dict(n=n, pair=dict(old=old, fixed=fixed), defects=2, controls=2, outcome="VERIFIED")


@pytest.mark.parametrize(
    "fault", ["missing", "pass", "control", "duplicate", "identity", "tests", "wheel"]
)
def test_whole_project_grade_cannot_call_an_incomplete_pair_verified(fault):
    pairs = [pair(n) for n in (1, 2, 3)]
    assert paired.summary(pairs)["all_verified"]
    a = pairs[1]["pair"]["old"]
    if fault == "missing":
        pairs.pop()
    if fault == "pass":
        a["events"][1] = "PASS"
    if fault == "control":
        a["events"][3] = "ERROR"
    if fault == "duplicate":
        a["events"][0] = "DUPLICATE"
    if fault == "identity":
        pairs[1]["n"] = 3
    if fault == "tests":
        a["tests"] = "e" * 64
    if fault == "wheel":
        a["wheel"] = "b" * 64
    with pytest.raises((Stop, ValueError)):
        paired.summary(pairs)


@pytest.mark.parametrize("stage", ["PROJECTION", "TRACE", "OPEN", "LOOPBACK", "BINDING"])
def test_diagnostic_stage_has_no_arbitrary_output(stage):
    field.validate(dict(status=stage), TEXT, TREE, page=True)
    for invalid in (
        dict(status=stage, error="raw"),
        dict(status=stage.lower()),
        dict(status="unrecognized"),
    ):
        with pytest.raises(Stop):
            field.validate(invalid, TEXT, TREE, page=True)


@pytest.mark.parametrize(
    "substitution", ["version", "questions", "probes", "results", "installation"]
)
def test_seal_synthetic_episodes_before_any_grade(monkeypatch, tmp_path, substitution):
    from cloud.codex.p20.blind.packet import inventory
    from cloud.codex.p21.core import put, save

    subjects, sealed = tmp_path / "subjects", tmp_path / "observed"
    for folder in subjects, sealed:
        folder.mkdir(mode=0o700)
    monkeypatch.setattr(field, "SUBJECTS", subjects)
    monkeypatch.setattr(sample, "COUNT", 2)
    monkeypatch.setattr(sample, "DJANGO", 2)
    monkeypatch.setattr(sample, "PROJECTS", {selection.DJ: 2})
    monkeypatch.setattr(unseen, "version", lambda: "synthetic")
    tree = {"django/core.py": BODY, "django/noise.py": TREE["pkg/tester.py"]}
    inputs = []
    probes = []
    for n in (1, 2):
        root = subjects / f"{n:02d}"
        for path in root, root / "code", root / "code/django":
            path.mkdir(mode=0o700)
        for k, b in tree.items():
            put(root / "code" / k, b)
        task = TEXT + f"\nSynthetic case {n}."
        record = dict(ordinal=n, project=selection.DJ, task=task, tree=inventory(tree))
        save(root / "request.json", record)
        inputs.append(record)
        probes.extend(digest(variations.prompt(task, n, t, tree)) for t in sample.TRIALS)
    monkeypatch.setattr(sample, "INPUTS", digest(inputs))
    monkeypatch.setattr(sample, "PROMPTS", digest(probes))
    dispatched = []

    def mock(info, files, scope, *, page):
        assert set(info) == {"task"} and files == tree and scope == "django" and page
        dispatched.append(digest(info["task"]))
        item = result(info["task"])
        line = opening.receipt("django/core.py", BODY, 3)
        item["row"]["opened"] = [line]
        for m in field.METHODS:
            item["row"][m]["candidates"][0][0] = line[0]
        return dict(observation=item, image={"sha256": "a" * 64})

    monkeypatch.setattr(field, "live", mock)
    with pytest.raises((Stop, OSError)):
        unseen.chain(sealed)
    assert not dispatched
    first = unseen.chain(sealed, capture=True)
    assert dispatched == [probes[i] for i in (0, 3, 1, 4, 2, 5)]
    assert unseen.chain(sealed) == unseen.chain(sealed, capture=True) == first
    if substitution == "version":
        monkeypatch.setattr(unseen, "version", lambda: "different")
    elif substitution == "questions":
        monkeypatch.setattr(sample, "INPUTS", "f" * 64)
    elif substitution == "probes":
        monkeypatch.setattr(sample, "PROMPTS", "e" * 64)
    else:
        path = sealed / "03.json"
        raw = field.sealed(path)
        if substitution == "results":
            raw["entry"]["observation"]["row"]["opened"][0][3] = "1" * 64
        else:
            raw["entry"]["image"]["sha256"] = "b" * 64
        patch = tmp_path / "changed"
        field.commit(patch, raw)
        patch.replace(path)
    with pytest.raises(Stop):
        unseen.chain(sealed, capture=True)
    assert len(dispatched) == 6
