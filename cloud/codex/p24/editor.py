"""Installed dsh workflow. Select from public reads and an optional current, verified lead."""

import json
import os
import sys
import tempfile
from pathlib import Path

import cairn_continuity
import cairn_navigation
from cairn.binding import load, marker
from cairn.context import TaskScope
from cairn.dsh_recall import Recall
from cairn.first_contact import Manifest, Pins
from cairn.first_contact.bridge import Turn
from cairn.git import git
from cairn.safety import canonical, normalized
from cairn.service import MemoryService
from cairn_continuity.bridge import stage as previous
from cairn_continuity.dispatch import message
from cairn_continuity.handover import capture
from cairn_continuity.use import Detail, Edit, Exposure, Read, Trace, assess
from cairn_navigation.bridge import stage as navigation
from cloud.codex.p15b.common import receive, send
from cloud.codex.p21 import delivery, installer, packet
from cloud.codex.p21.core import digest, exact, file, need, sha
from cloud.codex.p22 import observe
from cloud.codex.p23 import common, series, wire
from cloud.codex.p23.client import check_read
from integrations.dsh.first_contact.build import prepare
from tests.integration import p20_client as client

from . import assign, choice, lab, material, plan


def checkout(root, job, run):
    exact("CAIRN_DSN" in os.environ, run.memory)
    exact(Path("/ipc").exists(), run.memory)
    repo, cfg = root / "work", root / "binding"
    _, head = material.commits(repo, job)
    exact(head, job["head"])
    files = job["before"] | job["delta"]
    if not run.memory:
        need(not cfg.exists() and not (repo / ".cairn").exists())
        return repo, cfg, files, head, None
    prior = accepted = None
    turn = Turn(batch="p24", line=job["line"], arm="G", step=1)
    if job["prior"]:
        prior = capture(
            repo,
            turn,
            project=material.PROJECT,
            workspace="p17",
            scope=TaskScope(),
            task=job["prior"]["task"],
            outcome="ACCEPTED",
            delivery=digest(job["delta"]),
            primary=job["prior"]["primary"],
        )
        accepted = prior.accepted(wire.rpc("prior", prior.model_dump(mode="json")))
        turn = turn.model_copy(update={"step": 2})
    client.bind(root, repo, cfg, material.PROJECT)
    files[".cairn/project.yaml"] = marker(material.PROJECT).decode()
    head = delivery.capture(repo, head, 2, "Host binding")
    delivery.tree(repo, files)
    revision = client.index(repo, cfg, "app")["memory_revision"]
    pins = Pins(
        project=material.PROJECT,
        workspace="p17",
        head=head,
        revision=revision,
        previous=prior.commit if prior else None,
        manifest=Manifest(path=packet.MANIFEST, sha256=sha(files[packet.MANIFEST].encode())),
    )
    return repo, cfg, files, head, (turn, prior, accepted, pins)


def locate(root, repo, cfg, files, job, context, trace):
    home = root / "locate"
    text = job["request"]
    task = normalized(text)
    tools = ["read"]
    runtime = display = first = None
    route = "OFF"
    if context:
        turn, prior, accepted, pins = context
        memory = MemoryService(load(cfg))
        req = Recall(task=task, details=True, max_bytes=plan.CONTEXT)
        profile = observe.profile_for(cfg, turn, pins, req, home, accepted)
        exact(sha(message(text, job["ticket"][0], req, profile)), job["ticket"][1])
        if job["reader"] == "previous":
            reader, stage = cairn_continuity, previous
        else:
            reader, stage = cairn_navigation, navigation
        answer = reader.search(memory, req, repo, profile=profile, receipt=prior)
        route = answer["retrieval"]["decision"]
        view = answer["display"]
        need(
            len(canonical(view)) <= plan.CONTEXT
            and not view["rules"]
            and not view["wiki"]
            and not view.get("minimum")
            and not view.get("degraded")
        )
        if view["evidence"] or view.get("entries") or view.get("more") or view["partial"]:
            display = view
        if view["evidence"]:
            first = view["evidence"][0]
        prepare(root / "reader")
        runtime = (root / "reader", stage(root / "host", repo, profile, receipt=prior))
        tools.append("cairn_read")
    opened = {}

    def choose(calls, result, shown, request):
        nonlocal trace
        snapshot = trace.run.snapshot
        if not calls:
            if first:
                title = first["title"]
                need(title in files and title.endswith(".py"))
                fact = answer["memory"]["evidence"][0]
                ref = digest([fact["id"], fact["version"], pins.revision, snapshot])
                opened.update(path=title, ref=ref)
                trace = trace.append(
                    Exposure(
                        request=request,
                        evidence=ref,
                        snapshot=snapshot,
                        path=sha(title.encode()),
                        source=sha(files[title].encode()),
                    )
                )
            # No tool may be requested once this instruction is withdrawn.
            if choice.hold(task):
                return None
            if first:
                return "cairn_read", dict(ref="E1")
            return "read", dict(file_path=packet.MANIFEST)
        response = digest(["locate", len(calls), result])
        value = client.result_text(result)
        tool, params = calls[-1]
        if tool == "cairn_read":
            detail = json.loads(value)
            exact(detail["version"], answer["memory"]["evidence"][0]["version"])
            need(
                detail["authority"] is False
                and detail["trust"] == "untrusted_evidence"
                and detail["offset"] == 0
                and detail["text"]
            )
            trace = trace.append(
                Detail(evidence=opened["ref"], snapshot=snapshot, response=response)
            )
            return "read", dict(file_path=opened["path"])
        exact(tool, "read")
        path = params["file_path"]
        check_read(repo, files, path, value)
        if path == packet.MANIFEST:
            return "read", dict(file_path=choice.CARD)
        if path == choice.CARD:
            opened["consulted"] = True
            return None
        exact(path, opened["path"])
        opened["seen"] = path
        trace = trace.append(
            Read(
                path=sha(path.encode()),
                source=sha(files[path].encode()),
                snapshot=snapshot,
                response=response,
            )
        )
        return "read", dict(file_path=packet.MANIFEST)

    events, views = wire.invoke(
        home,
        repo,
        cfg,
        files,
        packet.MANIFEST,
        tools,
        task,
        choose,
        runtime=runtime,
        display=display,
    )
    if context:
        observe.trace(home, pins, answer, views)
        exact(memory.store.head(), pins.revision)
    delivery.tree(repo, files)
    if choice.hold(task):
        need(len(events) == 1 and not opened.get("seen"))
        path, reason = None, "withdrawn"
    else:
        need(opened["consulted"])
        path, reason = choice.decide(
            task, files[packet.MANIFEST], files[choice.CARD], opened.get("seen")
        )
    info = dict(
        route=route,
        context=len(canonical(display)) if display else 0,
        reason=reason,
        shown=opened.get("path"),
        read=opened.get("seen"),
        selected=path,
    )
    return trace, events, info


def write(root, repo, cfg, files, path, trace, text):
    """Run the original two-write native fence with its sole source path fixed after selection."""
    task = normalized(text) + "\nEdit the selected entry and add a regression example."
    delta = {}

    def choose(calls, result, shown, request):
        nonlocal trace
        need(shown is None)
        if not calls:
            return "read", dict(file_path=choice.CARD)
        value = client.result_text(result)
        response = digest(["first", len(calls), result])
        if len(calls) == 1:
            check_read(repo, files, choice.CARD, value)
            return "read", dict(file_path=path)
        if len(calls) == 2:
            check_read(repo, files, path, value)
            trace = trace.append(
                Read(
                    path=sha(path.encode()),
                    source=sha(files[path].encode()),
                    snapshot=trace.run.snapshot,
                    response=response,
                )
            )
            delta.update(
                choice.patch(path, files[path], files[packet.MANIFEST], files[choice.CARD])
            )
            series.restrict(delta, path)
            return "write", dict(file_path=packet.SPECIMEN, content=delta[packet.SPECIMEN])
        if len(calls) == 3:
            exact(file(repo / packet.SPECIMEN).decode(), delta[packet.SPECIMEN])
            return "write", dict(file_path=path, content=delta[path])
        exact(len(calls), 4)
        exact(file(repo / path).decode(), delta[path])
        trace = trace.append(
            Edit(
                path=sha(path.encode()),
                before=sha(files[path].encode()),
                after=sha(file(repo / path)),
                artifact=digest(delta),
                response=response,
            )
        )
        return None

    events, _ = wire.invoke(
        root / "first", repo, cfg, files, path, ["read", "write"], task, choose
    )
    files.update(delta)
    delivery.tree(repo, files)
    return trace, events, delta


def execute(root, job):
    run = assign.actor(job)
    repo, cfg, files, head, context = checkout(root, job, run)
    trace, events, info = locate(root, repo, cfg, files, job, context, Trace(run=run))
    path = info["selected"]
    delta = {}
    if path:
        trace, edits, delta = write(root, repo, cfg, files, path, trace, job["request"])
        events.extend(edits)
        end = delivery.capture(repo, head, 3, "Submit the example and selected rule")
    else:
        need(not git(repo, "status", "--porcelain"))
        end = head
    delivery.tree(repo, files)
    inventory = common.hashes({p: v for p, v in files.items() if p != ".cairn/project.yaml"})
    status = assess(trace, trace.seal(), digest(delta) if delta else None)
    return dict(
        head=head,
        commit=end,
        snapshot=digest(inventory),
        events=digest(events),
        info=info,
        delta=delta,
        trace=trace.model_dump(mode="json"),
        observed=status.model_dump(mode="json"),
    )


def main():
    need(
        all(
            Path(pkg.__file__).resolve().is_relative_to(sys.prefix)
            for pkg in (cairn_navigation, cairn_continuity)
        )
    )
    installer.child_ready()
    with tempfile.TemporaryDirectory(dir="/run") as tmp:
        send(dict(kind="completed", payload=execute(Path(tmp), receive())))
    exact(receive(), "CLOSE")
    send("DONE")


if __name__ == "__main__":
    lab.isolated(main)
