"""A temporary native editing profile. No PG socket, credentials or test runner here."""

import json
import socket
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cairn.git import git
from cloud.codex.p15b.common import receive, send
from cloud.codex.p21 import delivery, installer
from cloud.codex.p21.core import decode, digest, exact, file, need, raw, save, sha
from cloud.codex.p22 import lab as baseline
from tests.integration import p20_client as client

from . import common, editor, lab, wire

TASK = (
    "Read the current entry. Check this draft with all published tools. "
    "If the published example fails, repair it and check the new bytes again."
)


def patch(config, opts):
    client.line.native(config)
    rows = json.loads(config.read_bytes())
    (connection,) = [r["config"] for r in rows if r.get("id") == "llm-deepseek"]
    connection.update(thinking="disabled", reasoningEffort="off", maxTokens=2048)
    name = "published-edit"
    target = config.parent / "node_modules" / name
    target.mkdir(mode=0o700)
    save(
        target / "package.json",
        dict(name=name, type="module", private=True, version="1.0.0", exports="./editor.mjs"),
    )
    for source in (
        common.HERE / "editor.mjs",
        common.HERE / "ask.mjs",
        Path(delivery.__file__).with_name("fence.mjs"),
    ):
        dest = target / source.name
        with dest.open("xb") as out:
            out.write(file(source))
        dest.chmod(0o400)
    rows.append(dict(insert=[dict(id=name, name=name, config=opts)]))
    config.write_bytes(raw(rows))


def serve(listener, repo, states, extra):
    for files in states:
        tree = digest(common.hashes(files))
        for tool in [editor.SOURCE, editor.EXTRA] if extra else [editor.SOURCE]:
            with listener.accept()[0] as stream:
                stream.settimeout(8)
                with stream.makefile("rb") as request:
                    exact(request.readline(32).decode(), tool + "\n")
                delivery.tree(repo, files)
                reply = wire.rpc("test", dict(tree=tree, tool=tool, reference="current"))
                exact(sorted(reply), ["passed", "tool", "tree"])
                exact(reply["tree"], tree)
                exact(reply["tool"], tool)
                need(type(reply["passed"]) is bool)
                delivery.tree(repo, files)
                stream.sendall(b"PASS" if reply["passed"] else b"FAIL")


def exercise(root, files, path, extra, replacement):
    repo = root / "current"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "fixture")
    delivery.apply(repo, files)
    delivery.capture(repo, "", 0, "Published editor fixture")
    delivery.tree(repo, files)
    states = [files, files | {path: replacement}]
    home = root / "profile"
    pipe = home / "view"
    opts = dict(
        root=str(repo),
        file=path,
        before=sha(files[path].encode()),
        after=sha(replacement.encode()),
        socket=str(pipe),
        extra=extra,
    )
    dsh, env, flags = delivery.settings(
        home, root / "unused", "N", "workshop", "", "eligible", b""
    )
    actions = editor.script(extra, path, replacement)
    tools = editor.tools(extra)
    events = []
    edited = False

    def respond(msg):
        nonlocal edited
        index = len(events)
        need(index < len(actions))
        body = raw(msg)
        cfg = dict(
            body=body.decode(),
            tools=tools,
            task=TASK,
            first=index == 0,
            display=False,
            expected=index,
        )
        check = subprocess.run(
            ["node", baseline.HERE / "offline_wire.mjs"],
            input=raw(cfg),
            capture_output=True,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
            timeout=12,
        )
        need(check.returncode == 0, "SCHEMA")
        exact(decode(check.stdout), dict(tools=tools, delivered=index))
        status = None
        if index:
            prior = actions[index - 1][0]
            value = client.result_text(client.line.response(msg, index))
            if prior == "read":
                need(all(line.strip() in value for line in files[path].splitlines()))
            elif prior == "write":
                need(not edited)
                edited = True
            else:
                status = value
                exact(status, "PASS" if edited else "FAIL", "TEST_RESPONSE")
        delivery.tree(repo, states[int(edited)])
        act = actions[index]
        if act[0] == "write":
            exact(status, "FAIL")
        answer = editor.reply(act)
        event = dict(
            index=index + 1,
            request=sha(body),
            size=len(body),
            tools=tools,
            tree=digest(common.hashes(states[int(edited)])),
            seen=status,
            reply=digest(answer),
            out=len(raw(answer)),
        )
        exact(wire.rpc("message", event), digest(event))
        events.append(event)
        return answer

    with socket.socket(socket.AF_UNIX) as listener, ThreadPoolExecutor(max_workers=1) as thread:
        listener.bind(str(pipe))
        listener.listen(1)
        listener.settimeout(25)
        serving = thread.submit(serve, listener, repo, states, extra)
        with client.line.local_messages(home, env, respond, limit=len(actions)) as seen:
            status = client.line.run_flash(
                home, repo, env, dsh, flags, TASK.encode(), patch=lambda p: patch(p, opts)
            )
        if status.returncode:
            delivery.stopped(status, len(seen))
        serving.result(timeout=10)
    exact(status.stdout.strip().decode(), "DONE")
    exact([digest(r) for r in seen], [r["request"] for r in events])
    exact(len(events), len(actions))
    delivery.tree(repo, states[-1])
    return dict(tree=digest(common.hashes(states[-1])), messages=digest(events))


def main():
    installer.child_ready()
    with tempfile.TemporaryDirectory(dir="/run") as tmp:
        send(dict(kind="completed", payload=exercise(Path(tmp), **receive())))
    exact(receive(), "CLOSE")
    send("DONE")


if __name__ == "__main__":
    lab.isolated(main)
