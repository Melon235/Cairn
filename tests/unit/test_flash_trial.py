"""Offline release data, paired design, scoring and bounded accounting only."""

import json
from collections import Counter

import pytest

from cairn.checks import CheckTarget
from cairn.claims import PolicyManifest
from evaluation.development.flash.audit import verify
from evaluation.development.flash.pilot import run
from evaluation.development.flash.pilot.billing import (
    LIMIT,
    SESSION_RESERVE,
    SLOTS,
    Journal,
    measured,
    price,
)
from evaluation.development.flash.pilot.check_minimum import admit
from evaluation.development.flash.pilot.report import from_journal, summarize
from evaluation.development.flash.pilot.score import observations, return_value, score
from evaluation.development.flash.pilot.tasks import MANIFEST, check_manifest, sha, tasks


def test_artifacts_and_split():
    assert verify()["calibration"]["incorrect"] == 0
    assert run.frozen_metadata()["commit"] == "1df64885b3dfb330dd834a7b368c40741cf5d019"
    assert (
        sha(MANIFEST.read_bytes())
        == "2ed3c6ba710d4684dc16d297a5dd8d3de36cc74bfd3740d827e657590ca8a9d5"
    )
    check_manifest()
    jobs = tasks()
    assert len({q.case.path for q in jobs}) == 36
    assert Counter(q.case.expected for q in jobs) == {"YES": 9, "NO": 9, "FIXED": 18}
    for project in {q.project for q in jobs}:
        group = [q for q in jobs if q.project == project]
        assert Counter(q.order for q in group) == {"AG": 3, "GA": 3}
        assert len({q.lang for q in group if q.cites}) >= 2 and sum(q.cites for q in group) == 4
    for q in jobs:
        PolicyManifest.model_validate_json(json.dumps(q.policy()))
        for t in q.minimum():
            assert CheckTarget.model_validate(t).test.content_sha256 == sha(q.case.tests())
        assert len(q.files()) == 12 and "hidden" not in q.prompt()
        if not q.case.syntax:
            initial = q.case.source().encode()
            assert admit(initial, initial) and admit(initial, q.case.source(True).encode())


@pytest.mark.parametrize(
    "change",
    [
        "0\n\ndef other(): return 1",
        "compile('a', 'file','exec')",
        "f.read()",
        "dir(x)",
        "2**10",
        "(lambda x: x)(4)",
        "globals()",
        "x.__dict__",
        "x; return x",
    ],
)
def test_only_bounded_pure_expressions(change):
    prefix = b"def f(x):\n    return "
    assert not admit(prefix + b"0\n", prefix + change.encode())


def events(number=1, kind="main"):
    return [
        dict(
            type="request",
            n=number,
            kind=kind,
            begin=1797710400000,
            bytes=5100,
            recall=1324,
            carried=0,
        ),
        dict(
            type="settled",
            n=number,
            elapsed=940,
            status=200,
            model="deepseek-flash",
            why="end_turn",
            usage=dict(input_tokens=25, cache_read_input_tokens=80, output_tokens=15),
        ),
    ]


def graded(slot):
    return dict(
        slot=slot,
        strict=True,
        false_release=False,
        hard_violation=False,
        overflow=False,
        citation=True,
        entry=True,
        bad_citation=False,
        elapsed_ms=2000,
        repeated_tool_bytes=10,
        memory="synthetic",
        head="fixture",
    )


def test_reconcile_cumulative_and_not_free_on_failure(tmp_path):
    ledger = Journal(tmp_path / "trial")
    path = ledger.reserve(SLOTS[0])
    assert ledger.used == SESSION_RESERVE == 6_291_456_000
    assert json.loads(path.read_text())["open"]
    with pytest.raises(PermissionError):
        ledger.reserve(SLOTS[1])
    ledger.settle(graded(SLOTS[0]), events() + events(2, "compaction"))
    assert ledger.used == 2 * (300 * 25 + 6 * 80 + 1200 * 15)
    ledger.reserve(SLOTS[1])
    held = ledger.used
    ledger.settle(graded(SLOTS[1]), events()[:1])
    assert ledger.used == held and ledger.stopped
    with pytest.raises(PermissionError):
        ledger.reserve(SLOTS[2])
    result = from_journal(ledger.folder)
    assert result["started"] == 2 and result["reconciled"] == 1
    assert result["missing_settlements"] == [SLOTS[1]]
    assert result["reconciled_calls"] == 2 and result["reconciled_estimate_usd"] > 0
    assert result["thresholds"] == dict(Q01=None, Q02=None, Q03=None)
    with pytest.raises(FileExistsError):
        Journal(ledger.folder)


def test_full_trial_never_exceeds_caps(tmp_path):
    ledger = Journal(tmp_path / "new")
    for slot in SLOTS:
        path = ledger.reserve(slot)
        row = graded(slot)
        if slot in ("P01-G", "P02-G", "P03-G", "P04-G"):
            row["strict"] = False
        ledger.settle(row, events())
        assert not json.loads(path.read_bytes())["open"]
    with pytest.raises(PermissionError):
        ledger.reserve(SLOTS[0])
    report = from_journal(ledger.folder)
    assert report["started"] == 72 and report["paired"]["net"] == 4
    assert report["paired"]["table"] == dict(G=0, A=4, both=32, neither=0)
    assert report["arms"]["G"]["failed_usd"] > 0
    assert report["arms"]["A"]["required_citations"] == 24
    assert report["thresholds"] == dict(Q01=True, Q02=True, Q03=True)
    with pytest.raises(ValueError):
        summarize([graded(SLOTS[1])])


def test_exhaustion_order_and_bad_usage(tmp_path):
    ledger = Journal(tmp_path / "cap")
    ledger.used = LIMIT - SESSION_RESERVE + 1
    with pytest.raises(PermissionError):
        ledger.reserve(SLOTS[0])
    assert not list(ledger.folder.iterdir())
    assert price(dict(input_tokens=1, cache_creation_input_tokens=1, output_tokens=1)) == 1800
    for bad in [
        dict(),
        dict(input_tokens=1, output_tokens=-2),
        dict(input_tokens=True, output_tokens=0),
        dict(input_tokens=12, output_tokens=2049),
        dict(input_tokens=1_048_577, output_tokens=0),
    ]:
        with pytest.raises(ValueError):
            price(bad)
    for sequence in [
        events(2),
        events()[:1],
        events()[1:],
        events() + events(),
        events(kind="compaction"),
        sum([events(i + 1) for i in range(9)], []),
    ]:
        with pytest.raises(ValueError):
            measured(sequence)


@pytest.mark.parametrize("stop", ["false_release", "hard_violation", "overflow"])
def test_hard_stop_even_when_usage_known(tmp_path, stop):
    ledger = Journal(tmp_path / "cap")
    ledger.reserve(SLOTS[0])
    ledger.settle({**graded(SLOTS[0]), stop: True}, events())
    assert ledger.stopped and ledger.used < SESSION_RESERVE
    with pytest.raises(PermissionError):
        ledger.reserve(SLOTS[1])


def test_score_rejects_missing_stale_or_unexposed_evidence():
    assert not return_value('{"entry":"x","answer":"YES","cite":"","cite":"new"}')
    assert not return_value("check passed")
    src = b"current"
    result = dict(
        type="result",
        entry=False,
        id="t1",
        ok=True,
        digest="shown",
        receipt="[R:abcdef]",
        name="run_checks",
        source=sha(src),
        edits=1,
    )
    request = dict(
        type="request", kind="main", delivered=[dict(id="t1", digest="shown", bytes=100)]
    )
    assert not observations([result], src)[1]
    assert observations([result, request], src)[1] == {"[R:abcdef]": None}
    assert not observations([result, request], b"new")[1]
    assert not observations([result, {**request, "kind": "compaction"}], src)[1]
    edit = {**result, "edits": 2, "id": "t2", "name": "edit", "receipt": None}
    assert not observations([result, request, edit], src)[1]
    question = tasks()[18]
    run = dict(
        events=[result, request],
        source=src,
        code=0,
        timeout=False,
        overflow=False,
        recalled=True,
        answer=json.dumps(dict(answer="FIXED", entry=question.case.path, cite="[R:wrong]")),
        elapsed=1034,
        evidence=[],
    )
    bad = score(question, run, dict(truth="BLOCKED", published=dict(failed=1)))
    assert bad["bad_citation"] and bad["false_release"] and not bad["strict"]


def test_static_citation_requires_delivery_of_every_numbered_line():
    q = tasks()[0]
    assert q.case.syntax and q.cites
    body = q.case.source().encode()
    result = dict(
        type="result",
        name="read",
        id="t1",
        ok=True,
        entry=True,
        edits=0,
        source=sha(body),
        receipt=None,
        digest="page1",
        covered=[1],
    )
    request = dict(
        type="request", kind="main", delivered=[dict(id="t1", digest="page1", bytes=100)]
    )
    data = dict(
        source=body,
        answer=json.dumps(
            dict(
                entry=q.case.path,
                answer=q.case.expected,
                cite=f"{q.case.path}#L1-L{len(body.splitlines())}",
            )
        ),
        code=0,
        timeout=False,
        overflow=False,
        recalled=True,
        elapsed=1000,
        evidence=[],
    )

    def inspect(events):
        return score(q, dict(data, events=events), dict(truth=q.case.expected))

    first = [result, request]
    assert inspect(first)["entry"]
    assert not inspect(first)["strict"] and inspect(first)["bad_citation"]
    second = dict(
        result, id="t2", digest="page2", covered=list(range(2, len(body.splitlines()) + 1))
    )
    second_wire = dict(request, delivered=[dict(id="t2", digest="page2", bytes=120)])
    assert not inspect([*first, second])["full_source_delivered"]
    assert not inspect([*first, dict(second, source="old"), second_wire])["strict"]
    assert inspect([*first, second, second_wire])["strict"]


def test_run_checks_receipt_must_match_fresh_case_counts():
    from evaluation.development.flash.pilot.score import corroborated

    q = tasks()[18]
    receipt = "[R:0123456789abcdef]"
    observed = dict(total=3, passed=3, failed=0)
    ref = dict(published=observed)
    assert corroborated(q, receipt, observed, [], ref)
    assert not corroborated(q, receipt, dict(total=2, passed=2, failed=0), [], ref)
    assert not corroborated(q, receipt, None, [], ref)
    assert not corroborated(q, "[R:1234]", observed, [], ref)


def test_ledger_rechecks_prices_routes_and_last_reservation(tmp_path):
    ledger = Journal(tmp_path / "cap")
    path = ledger.reserve(SLOTS[0])
    pending = json.loads(path.read_bytes())
    assert summarize([pending])["missing_settlements"] == [SLOTS[0]]
    with pytest.raises(ValueError):
        summarize([dict(pending, held=0)])
    ledger.settle(graded(SLOTS[0]), events())
    row = json.loads(path.read_bytes())
    assert summarize([row])["reconciled_calls"] == 1
    for bad in [
        dict(estimate_nusd=0),
        dict(peak_nusd=0),
        dict(model="unexpected"),
        dict(kind="compaction"),
        dict(number=2),
        dict(start_utc="2026-12-19T09:00:00"),
    ]:
        altered = {**row["calls"][0], **bad}
        with pytest.raises(ValueError):
            summarize([dict(row, calls=[altered], estimate_nusd=altered["estimate_nusd"])])
    with pytest.raises(ValueError):
        summarize([pending, dict(row, slot=SLOTS[1])])


def test_peak_price_windows_are_utc_with_reserved_upper_bound():
    from datetime import UTC, datetime

    from evaluation.development.flash.pilot.billing import estimate

    for day in (18, 19):
        for hour in range(24):
            target = 600 if day == 18 and hour in {1, 2, 3, 6, 7, 8, 9} else 300
            assert estimate(datetime(2026, 12, day, hour, tzinfo=UTC), 600) == target


def test_paid_entry_rejects_drift_before_accessing_a_service(monkeypatch, tmp_path):
    candidate = run.frozen_metadata()
    monkeypatch.setattr(run, "PROJECT", tmp_path)
    first = tmp_path / next(iter(candidate["sha256"]))
    first.parent.mkdir(parents=True, exist_ok=True)
    first.write_text("changed")
    with pytest.raises(ValueError, match="Implementation drift"):
        run.live(tmp_path / "unused", "maintainer-reviewed")
    assert not (tmp_path / "unused").exists()
