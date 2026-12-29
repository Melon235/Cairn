"""Only an in-namespace loopback fixture can answer the installed client's requests."""

import os
import subprocess

from cloud.codex.p15b.common import receive, send
from cloud.codex.p21 import delivery
from cloud.codex.p21.core import decode, digest, exact, need, raw, sha
from cloud.codex.p22 import lab as baseline
from tests.integration import p20_client as client
from tests.integration.p20_blind import delivered

from . import plan


def rpc(kind, payload):
    send({"kind": kind, "payload": payload})
    return receive()


def invoke(home, repo, cfg, files, path, tools, task, choose, *, runtime=None, display=None):
    arm = "G" if runtime else "N"
    if arm == "N" and "CAIRN_DSN" in os.environ:
        home.mkdir(mode=0o700)
        dsh, env = client.line.settings(home, cfg)
        del env["CAIRN_DSN"], env["CAIRN_CONFIG"]
        flags = ["--assessment", "off"]
    else:
        dsh, env, flags = delivery.settings(home, cfg, arm, "workshop", path, "eligible", b"")
    if arm == "N":
        need(not any(name.startswith("CAIRN_") for name in env))
    records = []
    calls = []
    views = []

    def respond(msg):
        body = raw(msg)
        need(len(body) <= plan.LIMITS["request_bytes"], "BODY")
        shown = delivered(msg)
        exact(shown, display, "DISPLAY")
        views.append(shown)
        inputs = dict(
            body=body.decode(),
            tools=tools,
            task=task,
            first=not records,
            display=bool(display),
            expected=len(calls),
        )
        check = subprocess.run(
            ["node", baseline.HERE / "offline_wire.mjs"],
            input=raw(inputs),
            capture_output=True,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
            timeout=12,
        )
        need(check.returncode == 0, "SCHEMA")
        exact(decode(check.stdout), dict(tools=sorted(tools), delivered=len(calls)))
        result = client.line.response(msg, len(calls)) if calls else None
        action = choose(calls, result, shown, sha(body))
        if action:
            need(action[0] in tools)
            calls.append(action)
        reply = ([action], "") if action else ([], "DONE")
        # The independent controller closes the durable local-request record
        # before the script is permitted to return this particular response.
        event = dict(
            phase=home.name,
            index=len(records) + 1,
            request=sha(body),
            bytes=len(body),
            reply=digest(reply),
            out=len(raw(reply)),
            tool=action[0] if action else "end",
            tools=sorted(tools),
            visible=bool(shown),
        )
        exact(rpc("message", event), digest(event), "WITNESS")
        records.append(event)
        return reply

    with client.line.local_messages(home, env, respond, limit=6) as seen:
        out = client.line.run_flash(
            home,
            repo,
            env,
            dsh,
            flags,
            task.encode(),
            runtime=runtime,
            patch=lambda p: delivery.secure_patch(p, arm, tools, repo, files, path),
        )
    if out.returncode:
        delivery.stopped(out, len(seen))
    exact(out.stdout.strip().decode(), "DONE")
    exact([digest(m) for m in seen], [row["request"] for row in records], "REQUEST_COUNT")
    exact(len(seen), len(calls) + 1)
    if arm == "N":
        need(not (home / "trace").exists())
    return records, views
