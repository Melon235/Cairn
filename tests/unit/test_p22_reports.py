"""Published current definitions only. No target path or example can become a grant."""

import csv
import io
import os

import pytest
from test_p20_contact import MAIN, prepare

from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.evidence import TrustedRetrievalScope
from cairn.first_contact.bridge import Profile, Turn
from cairn.first_contact.manifest import scripts
from cairn.safety import canonical, sha
from cairn_continuity import Continuity
from cairn_continuity.bridge import stage
from cairn_continuity.reports import intent
from cloud.codex.p21.core import HERE, Stop
from cloud.codex.p22.replay import report


def view(repo, pins, items, task):
    local = Continuity(repo, task, Recall(task=task, details=True), pins, scripts(repo, pins))
    scope = TrustedRetrievalScope(pins.revision, "a" * 64, items)
    result = local.retrieve(task, scope)
    paths = {r.memory_id: r.title for r in items}
    return local.decision, [paths[d["memory_id"]] for d in result.documents]


@pytest.mark.parametrize(
    "task",
    [
        "发票导出失败，示例中 debug_flag = True，现象不变。",
        "Invoice export drops a line.\nThe example sets debug_flag=True.",
        "导出 invoice 时月底金额丢失。\n示例 debug_flag=True。",
        "Invoice fails to render totals\n\x60\x60\x60python\nfind debug_flag\n\x60\x60\x60",
        "The invoice command drops the last item\n>>> client.value = debug_flag",
        "发票更新后会出现错误\nTraceback (most recent call last):\n    debug_flag = 1",
        "Invoice export fails. For example, debug_flag=True",
    ],
)
def test_example_is_not_a_lookup(repo, task):
    pins, items = prepare(repo, core=MAIN, debug="def debug_flag(): pass\n")
    route, found = view(repo, pins, items, task)
    assert route == "REPORT" and found[0] == "pkg/core.py"


@pytest.mark.parametrize(
    "ask",
    [
        "查找 \x60absent_name\x60 的定义。",
        "请定位函数 absent_name",
        "absent_name 在哪个文件？",
        "Where is absent_name defined?",
        "Find the definition of absent_name",
        "Locate absent_name",
        "Show me the implementation of absent_name",
        "Go to absent_name",
        "absent_name",
        "definition of\nabsent_name",
    ],
)
def test_missing_name_is_not_rescued_by_an_example_or_entry(repo, ask):
    pins, items = prepare(repo, core=MAIN, debug="def debug_flag(): pass\n")
    assert view(
        repo, pins, items, ask + "\nInvoice data is missing. Example debug_flag=True."
    ) == ("ABSENT", [])


def test_symbol_not_query_text_or_topic_decides(repo):
    pins, items = prepare(repo, core=MAIN, debug="def debug_flag(): pass\n")
    assert view(
        repo, pins, items, "Find debug_flag.\nInvoice export fails with bogus_key."
    ) == ("SYMBOL", ["pkg/debug.py"])


def test_cannot_prefer_one_equal_definition(repo):
    pins, items = prepare(
        repo, core=MAIN, a="def debug_flag(): pass\n", b="def debug_flag(): pass\n"
    )
    assert view(repo, pins, items, "Where is debug_flag?") == ("AMBIGUOUS", [])


def test_no_manifest_report_uses_prose(repo):
    pins, items = prepare(
        repo, core="def invoice_totals(): pass\n", noise="def debug_flag(): pass\n"
    )
    pins = pins.model_copy(update={"manifest": None})
    task = "Invoice totals are wrong after a second invoice.\nFor example debug_flag=True."
    assert view(repo, pins, items, task)[1][0] == "pkg/core.py"


def test_omitted_and_changed_records_are_not_validated_by_manifest(repo):
    pins, items = prepare(repo, core=MAIN)
    task = "Invoice totals are missing.\nExample: random_key=1."
    assert view(repo, pins, (), task) == ("ABSENT", [])
    (repo / "pkg/core.py").write_text(MAIN + "\n")
    assert view(repo, pins, items, task) == ("ABSENT", [])


def test_task_profile_binds_the_current_input(repo, tmp_path):
    pins, _ = prepare(repo, core=MAIN)
    req = Recall(
        task="Issue with invoices.\nThe debug_flag did not help.", details=True, max_bytes=3160
    )
    profile = Profile(
        turn=Turn(batch="sample", line="line", arm="G", step=1),
        pins=pins,
        config_sha256="f" * 64,
        request_sha256=sha(canonical(req)),
    )
    profile.matches(req)
    with pytest.raises(CairnError):
        profile.matches(req.model_copy(update={"task": req.task + " more"}))
    with pytest.raises(CairnError):
        stage(repo / "embedded", repo, profile)
    with pytest.raises(CairnError):
        stage(tmp_path / "double", repo, profile.model_copy(update={"reports": True}))
    folder = tmp_path / "private"
    folder.mkdir(mode=0o700)
    cli = stage(folder / "turn", repo, profile)
    assert cli.stat().st_mode & 0o777 == 0o500
    assert cli.with_name("profile.json").read_bytes() == canonical(profile)
    with pytest.raises(FileExistsError):
        stage(folder / "turn", repo, profile)
    os.chmod(folder, 0o755)
    with pytest.raises(CairnError):
        stage(folder / "shared", repo, profile)


def test_reader_does_not_grade_the_guided_column():
    data = (HERE / "retrieval.csv").read_bytes().replace(b"handoff,", b"candidate,", 1)
    result = report(data)
    for a in "GB":
        assert result["groups"][a]["long"]["omitted"] == 18
        assert result["groups"][a]["unknown"]["false_positive"] == 0
    assert not result["checklist"] and result["details"] == 72
    with pytest.raises(Stop):
        report(data[:-100])


@pytest.mark.parametrize("kind", ["first", "exact", "unrelated", "unknown"])
def test_no_label_or_task_switch_in_aggregate(kind):
    text = (HERE / "retrieval.csv").read_text().replace("handoff,", "candidate,", 1)
    rows = list(csv.DictReader(io.StringIO(text)))
    row = next(r for r in rows if r["kind"] == kind)
    row["lang"] = "other"
    stream = io.StringIO()
    w = csv.DictWriter(stream, fieldnames=list(row))
    w.writeheader()
    w.writerows(rows)
    with pytest.raises(Stop):
        report(stream.getvalue().encode())


def test_plain_or_single_symbol_request():
    assert not intent("debug_flag").report
    assert not intent("账单").report


def test_all_named_definitions_and_never_a_spare_example(repo):
    pins, items = prepare(
        repo, core=MAIN, a="def apply_change(): pass\n", b="def finish_job(): pass\n"
    )
    for sep in (" and ", ", ", "、"):
        direct = "Find apply_change" + sep + "finish_job"
        assert set(view(repo, pins, items, direct)[1]) == {"pkg/a.py", "pkg/b.py"}
        assert view(repo, pins, items, direct.replace("finish_job", "unknown_job")) == (
            "ABSENT",
            [],
        )


def test_sample_assignment_alone_cannot_nominate_noisy_module(repo):
    pins, items = prepare(repo, core=MAIN, noise="def debug_flag(): pass\n")
    assert view(
        repo, pins, items, "Thermal radiation drops after sunrise.\nExample: debug_flag=True."
    ) == ("ABSENT", [])
