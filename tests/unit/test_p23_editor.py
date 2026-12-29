import shutil
import subprocess

import pytest

from cloud.codex.p21.core import Stop, digest, load, raw
from cloud.codex.p23 import ask, common, editor, series


def test_fixed_edit_action_filters_paths_content_and_tool_arguments(tmp_path):
    for path in (
        common.HERE / "editor.mjs",
        common.HERE / "ask.mjs",
        common.HERE.parent / "p21" / "fence.mjs",
    ):
        shutil.copyfile(path, tmp_path / path.name)
    test = """
        import {checkAction} from "./editor.mjs";
        import assert from "node:assert/strict";
        import {createHash} from "node:crypto";
        const path = "app/demo.py";
        const content = "new\\n";
        const before = {file_path:path};
        const edit = {...before,content};
        const review = {reference:"current"};
        const check=(k,args)=>checkAction(k,args,path,createHash("sha256").update(content).digest("hex"));
        check("read",before);
        check("write",edit);
        for (const c of ["installed_example","public_test"]) {
            check(c,review);
            for (const args of [null, {}, "current", {reference:"before"},
                   {...review,file_path:path},{...review,command:"something"}])
                assert.throws(()=>check(c,args));
        }
        assert.throws(()=>check("other",review));
        assert.throws(()=>check("read",{file_path:path+"/../demo.py"}));
        for (const args of [before,{...edit,file_path:"elsewhere"},
               {...edit,content:"new"},{...edit,mode:777}])
            assert.throws(()=>check("write",args));
    """
    subprocess.run(
        [shutil.which("node"), "--input-type=module", "-e", test],
        cwd=tmp_path,
        check=True,
        env={},
        capture_output=True,
        timeout=10,
    )


@pytest.mark.parametrize("extra", [False, True])
def test_editor_rejects_a_stale_result_replay_extra_tools_and_over_quota(extra):
    before, after = digest("old"), digest("new")
    (files, brief, _), (updated, _, _) = ask.inputs()
    path = series.step(brief)
    assert files[path] != updated[path]
    actions = editor.script(extra, path, updated[path])
    assert len(actions) == 5 + 2 * int(extra)
    assert sum(a[0] == "write" for a in actions) == 1
    assert sum(a[0] == editor.EXTRA for a in actions) == 2 * int(extra)
    seen = []
    total = 0
    for n, action in enumerate(actions, 1):
        expected = editor.reply(action)
        changed = n > 3 + int(extra)
        observed = None
        if n > 1 and actions[n - 2][0] in (editor.SOURCE, editor.EXTRA):
            observed = "PASS" if changed else "FAIL"
        kw = dict(
            before=before,
            after=after,
            extra=extra,
            index=n,
            action=action,
            observed=observed,
            seen=seen,
            total=total,
        )
        msg = dict(
            index=n,
            request=digest(n),
            size=643,
            tools=editor.tools(extra),
            tree=after if changed else before,
            seen=observed,
            reply=digest(expected),
            out=len(raw(expected)),
        )
        for variant in [
            dict(size=True),
            dict(size=131073),
            dict(seen="UNKNOWN"),
            dict(tools=editor.tools(not extra)),
            dict(reply=digest("fake")),
            dict(tree=before if changed else after),
            dict(unused=True),
        ]:
            with pytest.raises(Stop):
                editor.validate(msg | variant, **kw)
        with pytest.raises(Stop):
            editor.validate(msg, **(kw | dict(total=1250000000)))
        if seen:
            with pytest.raises(Stop):
                editor.validate(msg | dict(request=seen[-1]), **kw)
        total = editor.validate(msg, **kw)
        seen.append(msg["request"])
    assert total > 0


def test_edit_proof_does_not_claim_another_trial():
    proof = load(common.HERE / "editing.json")
    assert editor.summary(proof) == dict(
        profiles=4,
        loopback=24,
        source=8,
        installed=4,
        edits=4,
        single_session=True,
        inside_trials=False,
        live=False,
    )


@pytest.mark.parametrize(
    "change", ["profile", "grant", "stale", "charge", "other", "wrong_source"]
)
def test_a_resigned_alteration_to_the_integrated_edit_is_still_invalid(change):
    body = load(common.HERE / "editing.json")["payload"]
    n, g, v, b = body["records"]
    if change == "profile":
        n["seed"] = g["seed"]
    elif change == "grant":
        g["checks"] = v["checks"]
    elif change == "stale":
        b["checks"][-1]["tree"] = b["trees"][0]
    elif change == "charge":
        body["account"] = 1
    elif change == "other":
        n["checks"][-1]["result"] = digest(3)
    else:
        body["program"] = digest("version")
    with pytest.raises((Stop, ValueError)):
        editor.summary(common.attested(editor.PURPOSE, body))
