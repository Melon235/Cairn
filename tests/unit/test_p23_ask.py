import shutil
import subprocess

import pytest

from cloud.codex.p21.core import Stop, digest, load, raw
from cloud.codex.p23 import ask, common


def test_request_selector_has_no_command_or_path():
    test = """
        import {request} from "./ask.mjs";
        import assert from "node:assert/strict";
        assert.equal(request({reference:"current"}), "current\\n");
        for (const args of [null, {}, [], 1, "current", {reference:"previous"},
            {reference:"current", args:[]}, {reference:"current",command:"other"},
            {reference:"current",path:"."}, {reference:"current\\n"}]) {
            assert.throws(()=>request(args));
        }
    """
    subprocess.run(
        [shutil.which("node"), "--input-type=module", "-e", test],
        cwd=common.HERE,
        check=True,
        env={},
        capture_output=True,
        timeout=10,
    )


def test_controller_cannot_return_a_different_tree_or_claim_an_unseen_pass():
    tree = digest(dict(files=True))
    request = dict(tree=tree, reference="current")
    with pytest.raises(Stop):
        ask.judge(1, request, tree, None, [], 0)
    assert ask.judge(1, request, tree, None, [0], 0) == 0
    for variant in [
        dict(tree=digest("elsewhere")),
        dict(path="check"),
        dict(reference="other"),
        dict(passed=True),
    ]:
        with pytest.raises(Stop):
            ask.judge(1, request | variant, tree, None, [0], 0)
    seen = dict(tree=tree, seen="PASS", messages=digest([0, 1]))
    assert ask.judge(3, seen, tree, True, [0, 1], 0) == 0
    with pytest.raises(Stop):
        ask.judge(3, seen, tree, False, [0, 1], 0)


def test_public_test_has_no_budget_or_sequence_exception():
    tree = digest([])
    event = dict(
        tree=tree,
        index=1,
        request=digest(0),
        size=1024,
        reply=digest(ask.ACTIONS[0]),
        out=len(raw(ask.ACTIONS[0])),
    )
    messages = []
    n = ask.judge(0, event, tree, None, messages, 0)
    assert n > 0 and messages == [event]
    for position, items, budget in ((0, messages, n), (2, [], 0), (0, [], 1250000000)):
        with pytest.raises(Stop):
            ask.judge(position, event, tree, None, items, budget)
    for change in (dict(size=True), dict(size=131073), dict(reply=digest("hidden"))):
        with pytest.raises(Stop):
            ask.judge(0, event | change, tree, None, [], 0)


def test_auxiliary_check_does_not_certify_the_two_trial_batches():
    body = load(common.HERE / "optional.json")
    assert ask.summary(body) == dict(
        profiles=4, checks=8, loopback=16, standalone=True, inside_trials=False
    )
    raw_body = body["payload"]
    raw_body["records"][0]["checks"][0]["passed"] = True
    with pytest.raises(Stop):
        ask.summary(common.attested("public_tool", raw_body))
