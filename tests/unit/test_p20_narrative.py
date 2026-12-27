"""Excerpts in a report are not navigation orders."""

import pytest
from pydantic import ValidationError
from test_p20_bridge import approved
from test_p20_contact import prepare

from cairn.dsh_recall import Recall
from cairn.evidence import TrustedRetrievalScope
from cairn.first_contact import Reader
from cairn.first_contact.bridge import Profile
from cairn.first_contact.select import narrative
from cairn.safety import canonical, sha

ISSUE = (
    "Invoice totals omit a row after the table is filtered.\nThe example sets debug_flag=True."
)


@pytest.mark.parametrize(
    "text",
    [
        ISSUE,
        "导出订单后没有扣除已经归档的记录。\n示例中 sample_row 仍在列表里。",
        "Invoices disappear during export for a project.\n>>> demo_flag = True",
    ],
)
def test_multiline_example(text):
    assert narrative(text)


@pytest.mark.parametrize(
    "text",
    [
        "invoice debug_flag",
        "invoice\ndebug_flag",
        "find debug_flag",
        "Where is debug_flag defined?\nThis is what a working sample looks like.",
        "Which file defines the debug_flag used for the project?\nAlso check its scope.",
        "请问 debug_flag 的定义是什么\n这个文件中需要包含完整的实现",
        "flags_for_shipping = row_count + debug_flag\n>>> prepare_shipping_label()",
        "This command is a part of the example.\nWhere is\ndebug_flag",
        "Locate\nThe missing symbol debug_flag and nearby callers.",
        "debug_flag()\nWhat happens if I remove this single function?",
        "请定位 debug_flag\n这个文件中需要包含完整的实现",
        "项目结算功能缺少一个必须的入口\n查找 debug_flag",
        "Define the exact algorithm for a row.\nNo identifiers here.",
        "The name debug_flag appeared alongside other requirements.\n\n",
    ],
)
def test_not_a_report(text):
    assert not narrative(text)


def observe(repo, records, pins, text, reports):
    engine = Reader(repo, text, Recall(task=text), pins, ())
    engine.reports = reports
    result = engine.retrieve(text, TrustedRetrievalScope(pins.revision, "b" * 64, records))
    names = {r.memory_id: r.title for r in records}
    return engine.decision, [names[d["memory_id"]] for d in result.documents]


def test_opt_in_and_scope(repo):
    pins, records = prepare(
        repo, totals="def invoice_totals(): pass\n", other="def preserve_star(): pass\n"
    )
    pins = pins.model_copy(update={"manifest": None})

    def run(q, enabled):
        return observe(repo, records, pins, q, enabled)

    assert run(ISSUE, False) == ("ABSENT", [])
    assert run(ISSUE, True) == ("REPORT", ["pkg/totals.py"])
    assert run("find debug_flag\n" + ISSUE, True) == ("ABSENT", [])
    subset = tuple(r for r in records if r.title == "pkg/other.py")
    assert observe(repo, subset, pins, ISSUE, True) == ("ABSENT", [])
    assert run("find invoice_totals\n" + ISSUE, True)[0] == "SYMBOL"
    assert run("pkg/totals.py\n" + ISSUE, True) == run("pkg/totals.py\n" + ISSUE, False)


def test_report_still_abstains_on_duplicate_definition(repo):
    pins, records = prepare(
        repo, a="def invoice_totals(): pass\n", b="def invoice_totals(): pass\n"
    )
    pins = pins.model_copy(update={"manifest": None})
    assert observe(repo, records, pins, ISSUE, True) == ("AMBIGUOUS", [])


def test_report_choice_is_strict_and_pinned():
    profile = approved()[1]
    assert profile.reports is False
    confirmed = Profile.model_validate({**profile.model_dump(), "reports": True})
    assert sha(canonical(confirmed)) != sha(canonical(profile))
    for value in (1, "false", None):
        with pytest.raises(ValidationError):
            Profile.model_validate({**profile.model_dump(), "reports": value})


def test_evidence_projects_only_in_scope():
    from cloud.codex.p20.blind.packet import encode
    from cloud.codex.p20.follow import run
    from cloud.codex.p20.selection import digest

    record = {"ordinal": 1}
    tree = {"src/items.py": b"pass"}
    row = dict(
        input=digest(encode(record)), status="OK", arrivals=2, before="SYMBOL", route="REPORT"
    )
    item = [digest(b"src/items.py"), 33]
    for method in run.METHODS:
        row[method] = dict(size=300, view="a" * 64, candidates=[item])
    run.verify(row, record, tree)
    for change in [
        dict(before="REPORT"),
        dict(route="guess"),
        dict(arrivals=1),
        dict(guided={**row["guided"], "size": 3673}),
        dict(report={**row["report"], "candidates": [item, item]}),
        dict(report={**row["report"], "candidates": [["b" * 64, 5]]}),
        dict(before="PREVIOUS"),
        dict(extra=0),
        dict(input="0" * 64),
    ]:
        with pytest.raises(ValueError):
            run.verify({**row, **change}, record, tree)


def test_no_legacy_drift():
    from cloud.codex.p20.follow.score import compare

    item = dict(candidates=[["a" * 64, 14], ["b" * 64, 14]], size=110)
    old = dict(guided=item, handoff=item, route="MATCH")
    new = dict(guided=item, handoff=item, before="MATCH")
    compare(new, old)
    for change in [
        dict(before="ABSENT"),
        dict(guided={**item, "size": 109}),
        dict(handoff={**item, "candidates": list(reversed(item["candidates"]))}),
    ]:
        with pytest.raises(ValueError):
            compare({**new, **change}, old)


@pytest.mark.parametrize("step", [1, 2, 3, 4])
@pytest.mark.parametrize("enabled", [False, True])
def test_only_trusted_host_can_enable_on_first_turn(repo, monkeypatch, step, enabled):
    import io
    from types import SimpleNamespace

    from cairn.errors import CairnError
    from cairn.first_contact import bridge

    request, approved_profile = approved()
    request = request.model_copy(update={"task": ISSUE})
    form = approved_profile.model_dump()
    form.update(reports=enabled, request_sha256=sha(canonical(request)), last=None)
    form["turn"]["step"] = step
    form["pins"]["previous"] = None
    profile = Profile.model_validate(form)
    bound = SimpleNamespace(
        repo=repo, project_id=profile.pins.project, workspace_id=profile.pins.workspace
    )
    seen = []

    def read(*args, **kwargs):
        seen.append(kwargs["reports"])
        return {"display": {}, "retrieval": {}}

    monkeypatch.setattr(bridge, "search", read)

    def wire(payload):
        stream = SimpleNamespace(buffer=io.BytesIO(canonical(payload)))
        monkeypatch.setattr(bridge.sys, "stdin", stream)
        return bridge._read(
            SimpleNamespace(bound=bound),
            repo,
            profile,
            ("dsh-recall", "--host-json", "--retrieval", "handoff"),
        )

    assert wire(request)
    with pytest.raises((CairnError, ValidationError)):
        wire({**request.model_dump(), "reports": True})
    assert seen == [enabled and step == 1]


@pytest.mark.parametrize("source", ["manifest", "previous", "fresh"])
def test_no_narrative_when_checkout_supplies_an_entry(repo, monkeypatch, source):
    import cairn.first_contact as package
    from cairn.errors import CairnError

    pins, _ = prepare(repo, totals="def invoice_totals(): pass\n")
    if source != "manifest":
        pins = pins.model_copy(
            update={"manifest": None, "previous": pins.head if source == "previous" else None}
        )
    req = Recall(task=ISSUE)
    monkeypatch.setattr(package, "_bound", lambda *args: ())

    class Checked(Exception):
        pass

    def inspect(service, req, root, text, reader):
        assert reader.reports is (source == "fresh")
        raise Checked

    monkeypatch.setattr(package, "_build", inspect)
    with pytest.raises(Checked):
        package.search(None, req, repo, pins=pins, reports=True)
    with pytest.raises(CairnError):
        package.search(None, req, repo, pins=pins, reports=1)


@pytest.mark.parametrize(
    "strict,report,approved",
    [
        ([1, 2], [1, 2], False),  # No gain
        ([1, 2], [1, 1], True),
        ([1, 2], [2, 3], False),
        ([1, 4, 4], [1, 1, 0], False),  # Better first, but worse top five
        ([1, 2, 0], [1, 1, -1], False),  # Better first, but a new wrong-only result
        ([-1, 2], [0, 1], True),
    ],
)
def test_predeclared_verdict(strict, report, approved):
    from cloud.codex.p20.follow.review import verdict

    # Zero denotes an empty list and -1 denotes a list with only a wrong file.
    def metric(label, position):
        return {
            label + "_rank": str(max(position, 0)),
            label + "_count": str(abs(position)),
            label + "_other": "0",
        }

    rows = [
        dict(status="OK", **metric("handoff", a), **metric("report", b))
        for a, b in zip(
            strict + [0] * (24 - len(strict)), report + [0] * (24 - len(report)), strict=True
        )
    ]
    assert verdict(rows, "handoff") == approved
    rows[-1]["status"] = "WORKER"
    assert not verdict(rows, "handoff")
    with pytest.raises(ValueError):
        verdict(rows[:-1], "handoff")


def test_every_project_and_observation_must_be_present(tmp_path):
    import csv

    from cloud.codex.p20 import blind_report
    from cloud.codex.p20.follow import review

    original = blind_report.ranks(blind_report.ROOT / "rank.csv")
    rows = []
    for item in original:
        row = dict(
            n=item["n"],
            project=item["module"],
            files=item["files"],
            in_scope="1",
            status="OK",
            before=item["route"],
            after=item["route"],
            arrivals=item["arrivals"],
            seal=item["seal"],
        )
        for method in review.METHODS:
            for field in review.FIELDS:
                prefix = "handoff" if method == "report" else method
                row[method + "_" + field] = item[prefix + "_" + field]
        rows.append(row)
    target = tmp_path / "contrast.csv"

    def write(values):
        with target.open("w", newline="") as fp:
            writer = csv.DictWriter(fp, fieldnames=review.HEADER)
            writer.writeheader()
            writer.writerows(values)

    write(rows)
    assert review.load("contrast", tmp_path) == rows
    for change in [
        dict(n="2"),
        dict(files="0"),
        dict(project="other"),
        dict(in_scope="0"),
        dict(report_rank="123"),
        dict(handoff_count="0"),
        dict(before="REPORT"),
        dict(seal=rows[2]["seal"]),
        dict(status="INDEX"),
        dict(arrivals="0"),
    ]:
        write([dict(rows[0], **change), *rows[1:]])
        with pytest.raises(ValueError):
            review.load("contrast", tmp_path)
    write(rows[:-1])
    with pytest.raises(ValueError):
        review.load("contrast", tmp_path)


@pytest.mark.parametrize("damage", ["end", "earlier", "mode", "change", "unknown"])
def test_incomplete_observations_are_not_repeated(tmp_path, monkeypatch, damage):
    import json

    from cloud.codex.p20.follow import run

    source = tmp_path / "source"
    out = tmp_path / "out"
    source.mkdir()
    out.mkdir()
    for i in range(1, 25):
        (source / f"{i:02}").mkdir()
    attempts = []

    def observe(path, *, group):
        assert group == "follow"
        attempts.append(int(path.name))
        return None  # Keep even a worker failure in its original position.

    stopped = False

    def record(mode, path):
        nonlocal stopped
        n = int(path.name)
        if n == 5 and not stopped:
            stopped = True
            raise RuntimeError("restart")
        return {"ordinal": n}, {}

    monkeypatch.setattr(run, "FOLDER", out)
    monkeypatch.setattr(run, "Path", lambda path: source if path == "/blind" else None)
    monkeypatch.setattr(run, "identity", lambda: "a" * 64)
    monkeypatch.setattr(run, "check", record)
    monkeypatch.setattr(run.run, "observe", observe)
    with pytest.raises(RuntimeError, match="restart"):
        run.collect("narratives")
    assert attempts == [1, 2, 3, 4] and not (out / "complete").exists()
    run.collect("narratives")
    run.collect("narratives")
    assert attempts == list(range(1, 25))
    assert json.loads((out / "01.json").read_bytes())["data"]["status"] == "WORKER"
    mode = "narratives"
    if damage == "end":
        (out / "24.json").rename(tmp_path / "removed")
    elif damage == "earlier":
        (out / "02.json").rename(tmp_path / "removed")
    elif damage == "unknown":
        (out / "extra").touch()
    elif damage == "change":
        monkeypatch.setattr(run, "identity", lambda: "b" * 64)
    else:
        mode = "contrast"
    with pytest.raises(ValueError):
        run.collect(mode)
    assert attempts == list(range(1, 25))
