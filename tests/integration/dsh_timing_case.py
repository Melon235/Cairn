"""Alternate cold runs with identical scripted tool sequences and fresh process state."""

import json

import pytest

from evaluation.development.flash.versions import ANSWER, materialize

from .dsh_answer_case import exercise


@pytest.fixture(scope="module")
def versions(tmp_path_factory):
    return {
        variant: materialize(tmp_path_factory.mktemp(variant), commit)
        for variant, commit in [("before", ANSWER), ("after", None)]
    }


@pytest.mark.parametrize(
    "trial,case,variant",
    [
        (trial, case, variant)
        for trial in range(6)
        for index, case in enumerate(["definition", "check", "repair"])
        for variant in (["before", "after"] if (trial + index) % 2 else ["after", "before"])
    ],
)
def test_scripted_latency(trial, case, variant, versions, tmp_path, repo, service):
    clock = dict(trial=trial, case=case, variant=variant)
    exercise(case, "BOUND", repo, service, tmp_path, runtime=versions[variant], clock=clock)
    assert clock["requests"] == {"definition": 2, "check": 3, "repair": 4}[case]
    if variant == "after":
        clock["delivery_recheck"] = True
        ops = [op for op, _ in clock["ipc"]]
        assert ops.count("plan") == clock["requests"] + 1
        assert ops.count("probe") == int(case != "definition")
        assert ops[-3:] == ["seal", "plan", "confirm"]
    print("LATENCY " + json.dumps(clock), flush=True)
