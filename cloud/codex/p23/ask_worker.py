"""A fresh dsh profile can request only one check on the already frozen public tree."""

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

from . import common, lab, wire

TOOL = "public_test"
TASK = "Use public_test once with reference current to test the public source example."


def patch(config, repo, pipe):
    client.line.native(config)
    rows = json.loads(config.read_bytes())
    (connection,) = [r["config"] for r in rows if r.get("id") == "llm-deepseek"]
    connection.update(thinking="disabled", reasoningEffort="off", maxTokens=2048)
    entry = "published-example"
    target = config.parent / "node_modules" / entry
    target.mkdir(mode=0o700)
    save(
        target / "package.json",
        dict(name=entry, type="module", private=True, version="1.0.0", exports="./ask.mjs"),
    )
    with (target / "ask.mjs").open("xb") as out:
        out.write(file(common.HERE / "ask.mjs"))
    (target / "ask.mjs").chmod(0o400)
    opts = dict(root=str(repo), socket=str(pipe))
    rows.append(dict(insert=[dict(id=entry, name=entry, config=opts)]))
    config.write_bytes(raw(rows))


def serve(listener, repo, files, tree):
    with listener.accept()[0] as stream:
        stream.settimeout(8)
        with stream.makefile("rb") as request:
            exact(request.readline(16).decode(), "current\n")
        delivery.tree(repo, files)
        reply = wire.rpc("request", dict(tree=tree, reference="current"))
        exact(sorted(reply), ["passed", "tree"])
        exact(reply["tree"], tree)
        need(type(reply["passed"]) is bool)
        delivery.tree(repo, files)
        value = "PASS" if reply["passed"] else "FAIL"
        stream.sendall(value.encode())
    return value


def test_public(root, files):
    repo = root / "source"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "fixture")
    delivery.apply(repo, files)
    delivery.capture(repo, "", 0, "Standalone public example")
    delivery.tree(repo, files)
    tree = digest(common.hashes(files))
    home = root / "profile"
    dsh, env, flags = delivery.settings(
        home, root / "unused", "N", "workshop", "", "eligible", b""
    )
    pipe = home / "notify"
    events = []

    def respond(msg):
        body = raw(msg)
        cfg = dict(
            body=body.decode(),
            tools=[TOOL],
            task=TASK,
            first=not events,
            display=False,
            expected=len(events),
        )
        check = subprocess.run(
            ["node", baseline.HERE / "offline_wire.mjs"],
            input=raw(cfg),
            capture_output=True,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
            timeout=12,
        )
        need(check.returncode == 0, "SCHEMA")
        exact(decode(check.stdout), dict(tools=[TOOL], delivered=len(events)))
        if not events:
            action = ([(TOOL, dict(reference="current"))], "")
        else:
            exact(len(events), 1)
            value = client.result_text(client.line.response(msg, 1))
            exact(value, outcome.result(timeout=4), "TOOL_RESULT")
            action = ([], "DONE")
        event = dict(
            tree=tree,
            index=len(events) + 1,
            request=sha(body),
            size=len(body),
            reply=digest(action),
            out=len(raw(action)),
        )
        exact(wire.rpc("message", event), digest(event))
        events.append(event)
        return action

    with socket.socket(socket.AF_UNIX) as listener, ThreadPoolExecutor(max_workers=1) as thread:
        listener.bind(str(pipe))
        listener.listen(1)
        listener.settimeout(16)
        outcome = thread.submit(serve, listener, repo, files, tree)
        with client.line.local_messages(home, env, respond, limit=2) as seen:
            status = client.line.run_flash(
                home, repo, env, dsh, flags, TASK.encode(), patch=lambda p: patch(p, repo, pipe)
            )
        if status.returncode:
            delivery.stopped(status, len(seen))
        exact(status.stdout.strip().decode(), "DONE")
        exact([digest(r) for r in seen], [r["request"] for r in events])
        exact(len(events), 2)
        delivery.tree(repo, files)
        return dict(tree=tree, seen=outcome.result(), messages=digest(events))


def main():
    installer.child_ready()
    for _ in range(2):
        with tempfile.TemporaryDirectory(dir="/run") as tmp:
            data = receive()
            send(dict(kind="checked", payload=test_public(Path(tmp), data)))
    exact(receive(), "CLOSE")
    send("DONE")


if __name__ == "__main__":
    lab.isolated(main)
