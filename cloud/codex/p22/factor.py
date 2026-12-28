"""One installed client for one causal-mechanism exercise. No network beyond loopback."""

import json
import os
import re
import subprocess
from pathlib import Path

import cairn_continuity as extension
from cairn.binding import load, marker
from cairn.context import TaskScope
from cairn.dsh_recall import Recall
from cairn.first_contact import Pins
from cairn.first_contact.bridge import Turn
from cairn.git import commit as head
from cairn.git import git
from cairn.safety import canonical, scan
from cairn.service import MemoryService
from cairn_continuity.bridge import stage
from cairn_continuity.handover import capture
from cairn_continuity.use import Check, Detail, Edit, Exposure, Read, Run, Trace, assess
from cloud.codex.p15b.common import receive, send
from cloud.codex.p21 import delivery, packet
from cloud.codex.p21.core import decode, digest, exact, file, need, raw, sha
from integrations.dsh.first_contact.build import prepare
from tests.integration import p20_client as client
from tests.integration.p20_blind import delivered

from . import checks, design, lab, observe

PROJECT = "workshop"


def setup(root, request, run):
    mem = run.memory
    exact("CAIRN_DSN" in os.environ, mem)
    exact(Path("/ipc").exists(), mem)
    repo, cfg = root / "work", root / "binding"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "fixture")
    files = request["initial"].copy()
    delivery.apply(repo, files)
    seed = delivery.capture(repo, "", 0, "Initial application")
    if mem:
        client.bind(root, repo, cfg, PROJECT)
        files[".cairn/project.yaml"] = marker(PROJECT).decode()
    delivery.apply(repo, request["update"])
    files.update(request["update"])
    latest = delivery.capture(repo, seed, 1, "Prior contribution")
    delivery.tree(repo, files)
    current = {p: sha(v.encode()) for p, v in files.items() if p != ".cairn/project.yaml"}
    exact(digest(current), run.snapshot)
    exact(
        digest(
            [
                {p: v for p, v in files.items() if p != ".cairn/project.yaml"},
                design.SCOPE,
                design.WRITER,
            ]
        ),
        run.material,
    )
    if not mem:
        exact(set(request) == {"run", "initial", "update"}, True)
        need(not cfg.exists() and not (repo / ".cairn").exists())
        return repo, cfg, files, latest, None
    approval = request["approval"]
    turn = Turn(batch="workshop", arm="G", line=approval["line"], step=1)
    receipt = capture(
        repo,
        turn,
        project=PROJECT,
        workspace="p17",
        scope=TaskScope(),
        task=design.WRITER,
        outcome="ACCEPTED",
        delivery=digest(request["update"]),
        primary=approval["primary"],
    )
    send(dict(receipt=receipt.model_dump(mode="json")))
    grant = receipt.accepted(receive())
    revision = client.index(repo, cfg, "app")["memory_revision"]
    pins = Pins(
        project=PROJECT, workspace="p17", head=latest, previous=latest, revision=revision
    )
    return repo, cfg, files, latest, (turn.model_copy(update={"step": 2}), receipt, grant, pins)


def invoke(home, repo, cfg, files, path, tools, task, decide, *, runtime=None, display=None):
    arm = "G" if runtime else "N"
    if arm == "N" and "CAIRN_DSN" in os.environ:
        # Even for a memory-assisted reader the separate writer runs unloaded.
        home.mkdir(mode=0o700)
        dsh, env = client.line.settings(home, cfg)
        del env["CAIRN_DSN"], env["CAIRN_CONFIG"]
        flags = ["--assessment", "off"]
    else:
        dsh, env, flags = delivery.settings(home, cfg, arm, PROJECT, path, "eligible", b"")
    if arm == "N":
        need(not any(k.startswith("CAIRN_") for k in env))
    events = []
    calls = []
    views = []

    def respond(msg):
        body = raw(msg)
        exact(delivered(msg), display)
        views.append(delivered(msg))
        control = dict(
            body=body.decode(),
            tools=tools,
            task=task,
            first=not events,
            display=bool(display),
            expected=len(calls),
        )
        response = subprocess.run(
            ["node", lab.HERE / "offline_wire.mjs"],
            input=raw(control),
            capture_output=True,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
            timeout=12,
        )
        need(response.returncode == 0, "WIRE")
        exact(decode(response.stdout), dict(tools=sorted(tools), delivered=len(calls)))
        result = client.line.response(msg, len(calls)) if calls else None
        action = decide(calls, result, delivered(msg), sha(body))
        events.append(
            dict(
                request=sha(body),
                tools=sorted(tools),
                size=len(body),
                visible=bool(delivered(msg)),
                op=action[0] if action else "end",
            )
        )
        if action:
            need(action[0] in tools)
            calls.append(action)
            return [action], ""
        return [], "DONE"

    with client.line.local_messages(home, env, respond, limit=6) as received:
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
        delivery.stopped(out, len(received))
    exact(out.stdout.strip().decode(), "DONE")
    exact(len(received), len(calls) + 1)
    if arm == "N":
        need(not (home / "trace").exists())
    return events, views


def locate(root, repo, cfg, files, context, trace):
    home = root / "locate"
    tools = ["read"]
    display = runtime = answer = None
    if context:
        turn, receipt, accepted, pins = context
        memory = MemoryService(load(cfg))
        req = Recall(task=design.SCOPE, details=True, max_bytes=3672)
        profile = observe.profile_for(cfg, turn, pins, req, home, accepted)
        answer = extension.search(memory, req, repo, profile=profile, receipt=receipt)
        view = answer["display"]
        need(
            len(canonical(view)) <= 3672
            and not view["rules"]
            and not view["wiki"]
            and not view.get("minimum")
            and not view["partial"]
        )
        if view["evidence"]:
            display = view
        prepare(root / "reader")
        runtime = (root / "reader", stage(root / "host", repo, profile, receipt=receipt))
        tools.append("cairn_read")
    chosen = {}

    def decide(calls, result, shown, request):
        nonlocal trace
        snap = trace.run.snapshot
        if not calls:
            if not shown:
                return "read", dict(file_path=design.INDEX)
            title = shown["evidence"][0]["title"]
            need(title in files and title.endswith(".py"))
            fact = answer["memory"]["evidence"][0]
            ref = digest([fact["id"], fact["version"], context[-1].revision, snap])
            chosen.update(path=title, ref=ref)
            trace = trace.append(
                Exposure(
                    request=request,
                    evidence=ref,
                    snapshot=snap,
                    path=sha(title.encode()),
                    source=sha(files[title].encode()),
                )
            )
            return "cairn_read", dict(ref="E1")
        value = client.result_text(result)
        response = digest(["locate", len(calls), result])
        if len(calls) == 1:
            if calls[-1][0] == "cairn_read":
                body = json.loads(value)
                exact(body["version"], answer["memory"]["evidence"][0]["version"])
                need(
                    body["authority"] is False
                    and body["trust"] == "untrusted_evidence"
                    and body["offset"] == 0
                    and body["text"]
                )
                trace = trace.append(
                    Detail(evidence=chosen["ref"], snapshot=snap, response=response)
                )
            else:
                (chosen["path"],) = re.findall(r"Module (app/[a-z]+\.py)", value)
            return "read", dict(file_path=chosen["path"])
        exact(len(calls), 2)
        p = chosen["path"]
        need("def eligible(amount):" in value and files[p].splitlines()[0] in value)
        need(file(repo / p) == files[p].encode())
        trace = trace.append(
            Read(
                path=sha(p.encode()),
                source=sha(files[p].encode()),
                response=response,
                snapshot=snap,
            )
        )
        return None

    requests, views = invoke(
        home,
        repo,
        cfg,
        files,
        design.INDEX,
        tools,
        design.SCOPE,
        decide,
        runtime=runtime,
        display=display,
    )
    if context:
        observe.trace(home, pins, answer, views)
        exact(memory.store.head(), pins.revision)
    delivery.tree(repo, files)
    return chosen["path"], trace, requests, (len(canonical(display)) if display else 0)


def write(root, repo, cfg, files, path, trace, *, feedback=None):
    # The same bounded script in every arm. The initial edit assumes a closed
    # interval. Only a measured failure at the lower endpoint triggers a revision.
    label = "revise" if feedback else "first"
    home = root / label
    rule = {}
    draft = {}
    task = design.WRITER
    if feedback:
        exact(feedback["failures"], [1])
        task += " The lower endpoint failed the public example. Correct its comparison."

    def decide(calls, result, shown, request):
        nonlocal trace
        need(not shown)
        if not calls:
            return "read", dict(file_path=design.TICKET)
        body = client.result_text(result)
        response = digest([label, len(calls), result])
        if len(calls) == 1:
            (text,) = re.findall(
                r'\{"include_min":(?:true|false),"lower":\d+,"upper":\d+\}', body
            )
            rule.update(json.loads(text))
            return "read", dict(file_path=path)
        if len(calls) == 2:
            former = files[path]
            need(all(line.strip() in body for line in former.splitlines()))
            exact(file(repo / path).decode(), former)
            snapshot = feedback["artifact"] if feedback else trace.run.snapshot
            trace = trace.append(
                Read(
                    path=sha(path.encode()),
                    source=sha(former.encode()),
                    response=response,
                    snapshot=snapshot,
                )
            )
            old = checks.expression(rule, True) if feedback else design.POLICY
            exact(former.count(old), 1)
            new = checks.expression(rule, rule["include_min"] if feedback else True)
            draft[path] = former.replace(old, new)
            draft[packet.SPECIMEN] = raw(checks.proposal(rule)).decode() + "\n"
            return "write", dict(file_path=packet.SPECIMEN, content=draft[packet.SPECIMEN])
        if len(calls) == 3:
            exact(file(repo / packet.SPECIMEN).decode(), draft[packet.SPECIMEN])
            return "write", dict(file_path=path, content=draft[path])
        exact(len(calls), 4)
        source = file(repo / path)
        need(source == draft[path].encode())
        trace = trace.append(
            Edit(
                path=sha(path.encode()),
                before=sha(files[path].encode()),
                after=sha(source),
                artifact=digest(draft),
                response=response,
            )
        )
        return None

    requests, _ = invoke(home, repo, cfg, files, path, ["read", "write"], task, decide)
    for v in draft.values():
        scan(v.encode())
    files.update(draft)
    delivery.tree(repo, files)
    return draft, trace, requests


def execute(root, request):
    run = Run.model_validate(request["run"])
    repo, cfg, files, base, context = setup(root, request, run)
    path, trace, lookup, size = locate(root, repo, cfg, files, context, Trace(run=run))
    exact(head(repo), base)
    need(not git(repo, "status", "--porcelain"))
    feedback = None
    outputs = []
    for _attempt in (1, 2):
        draft, trace, posts = write(root, repo, cfg, files, path, trace, feedback=feedback)
        outputs.append(dict(content=draft, requests=posts))
        if not run.verification:
            break
        send(dict(probe=draft))
        feedback = receive()
        exact(feedback["artifact"], digest(draft))
        trace = trace.append(
            Check(artifact=digest(draft), response=digest(feedback), passed=feedback["passed"])
        )
        if feedback["passed"]:
            break
    delivery.tree(repo, files)
    after = delivery.capture(repo, base, 2, "Completed offline change")
    exact(head(repo), after)
    need(not git(repo, "status", "--porcelain"))
    result = assess(trace, trace.seal(), digest(draft))
    send(
        dict(
            trace=trace.model_dump(mode="json"),
            seal=trace.seal(),
            result=result.model_dump(),
            responses=outputs,
            lookup=lookup,
            projection=size,
        )
    )
    exact(receive(), "NEXT")


if __name__ == "__main__":
    lab.isolated(lambda: observe.run(execute), child=True)
