"""Three real cold dsh hosts with only synthetic loopback responses and the revised meter."""

import inspect
import os
import tempfile
from pathlib import Path

from evaluation.development.flash.multifile import request_host, request_run, run
from evaluation.development.flash.multifile.host import prepare, versions
from evaluation.development.flash.multifile.oracle import facts
from evaluation.development.flash.multifile.score import grade
from evaluation.development.flash.multifile.tasks import tasks
from evaluation.development.flash.pilot.host import seed

from .dsh_multifile_case import script


def test_offline_meter(tmp_path, monkeypatch):
    assert inspect.getsource(request_host.session) == inspect.getsource(run.session)
    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    builds = versions(tmp_path)
    monkeypatch.setattr(
        request_run,
        "verify_prefix",
        lambda _: dict(
            starts=65,
            completed=60,
            retried=["M18-B", "M19-A", "M19-B", "M20-B"],
            upper_nusd=3_989_402_880,
            retry_due=True,
        ),
    )
    (tmp_path / "meter").mkdir()
    meter = request_run.Metered(tmp_path)
    for task in tasks()[20:22]:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="meter-test-") as tmp:
            root = Path(tmp)
            pin = seed(root, task)
            for arm in task.order:
                slot = task.id + "-" + arm
                prepared = prepare(root, task, arm, pin, dsh, builds, retry=meter.retry_due)
                lease = meter.reserve(slot, retry=meter.retry_due)
                with script(task, arm) as port:
                    observed = request_host.launch(*prepared, dsh, task, port=port, lease=lease)
                result = grade(task, observed, facts(root, task.case, observed["changes"]))
                assert result["final"]["strict"]
                row = meter.settle(slot, observed["events"], observed["elapsed"], result)
                assert len(row["meter"]) == 2 * (3 + task.case.fix)
                assert row["previous_nusd"] + row["held"] == meter.used
                assert not meter.stop and not meter.retry_due
                print("METER", slot, row["attempt"], len(row["calls"]), flush=True)
    assert meter.done == 66 and meter.started == 71 and meter.extras == 5
