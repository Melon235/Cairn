"""Installed four-arm client. Receives only visible files and a controller-approved prefix."""

import json
import os
import sys
import tempfile
from pathlib import Path

import cairn_continuity as extension
from cairn.binding import load, marker
from cairn.context import TaskScope
from cairn.dsh_recall import Recall
from cairn.first_contact import Manifest, Pins
from cairn.first_contact.bridge import Turn
from cairn.git import git
from cairn.safety import canonical, normalized
from cairn.service import MemoryService
from cairn_continuity.bridge import stage
from cairn_continuity.dispatch import message
from cairn_continuity.handover import capture
from cairn_continuity.use import Check, Detail, Edit, Exposure, Read, Run, Trace, assess
from cloud.codex.p15b.common import receive, send
from cloud.codex.p21 import delivery, installer, packet
from cloud.codex.p21.core import digest, exact, file, need, sha
from cloud.codex.p22 import observe, opening
from integrations.dsh.first_contact.build import prepare
from tests.integration import p20_client as client

from . import common, lab, orders, plan, series, wire

PROJECT = "workshop"


def prepare_tree(root, job, run):
    mem = run.memory
    exact("CAIRN_DSN" in os.environ, mem)
    exact(Path("/ipc").exists(), mem)
    repo, cfg = root / "work", root / "binding"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "fixture")
    cell = job["cell"]
    brief = job["brief"]
    prime = series.prelude(cell)
    files = job["seed"].copy()
    if prime:
        path = series.step(brief)
        files[path] = "def main():\n    raise SystemExit(2)\n"
    delivery.apply(repo, files)
    head = delivery.capture(repo, "", 0, "Initial application")
    if mem:
        client.bind(root, repo, cfg, PROJECT)
        files[".cairn/project.yaml"] = marker(PROJECT).decode()
    prior = None
    previous = None

    def turn(k):
        return Turn(batch=cell["batch"], line=series.line(cell), arm="G", step=k)

    def append(values, label, number):
        nonlocal head
        delivery.apply(repo, values)
        files.update(values)
        head = delivery.capture(repo, head, number, label)

    if prime:
        append({packet.MANIFEST: job["seed"][packet.MANIFEST]}, "Historic policy", 1)
        delta = {path: job["seed"][path]}
        append(delta, "Historic release", 2)
        if mem:
            prior = capture(
                repo,
                turn(1),
                project=PROJECT,
                workspace="p17",
                scope=TaskScope(),
                task="Historic ceiling policy for loader configuration. Raise nonpositive values to one.",
                outcome="ACCEPTED",
                delivery=digest(delta),
                primary=path,
            )
    for k, entry in enumerate(job["history"], 1):
        previous_brief = entry["brief"]
        append(previous_brief["meta"], f"Release {k}", 2 * k - 1)
        exact(head, entry["base"], "PRIOR_BASE")
        append(entry["delta"], f"Contribution {k}", 2 * k)
        exact(head, entry["commit"], "PRIOR_COMMIT")
        if mem:
            prior = capture(
                repo,
                turn(k),
                project=PROJECT,
                workspace="p17",
                scope=TaskScope(),
                task=previous_brief["request"],
                outcome="ACCEPTED" if entry["passed"] else "FAILED",
                delivery=digest(entry["delta"]),
                primary=series.step(previous_brief) if entry["passed"] else None,
            )
    slot = cell["step"] + int(prime)
    if prior is not None:
        expected = wire.rpc("prior", prior.model_dump(mode="json"))
        previous = prior.accepted(expected)
    append(brief["meta"], f"Release {slot}", 2 * slot - 1)
    delivery.tree(repo, files)
    need(not git(repo, "remote") and not (repo / ".git/objects/info/alternates").exists())
    exact(int(git(repo, "rev-list", "--count", "--all")), 2 * slot)
    current = {k: v for k, v in files.items() if k != ".cairn/project.yaml"}
    exact(digest(common.hashes(current)), run.snapshot, "TREE")
    context = None
    if mem:
        revision = client.index(repo, cfg, "app")["memory_revision"]
        pins = Pins(
            project=PROJECT,
            workspace="p17",
            head=head,
            revision=revision,
            previous=prior.commit if prior else None,
            manifest=Manifest(
                path=packet.MANIFEST, sha256=sha(files[packet.MANIFEST].encode())
            ),
        )
        context = (turn(slot), prior, previous, pins)
    else:
        need(not cfg.exists() and not (repo / ".cairn").exists())
    return repo, cfg, files, head, context


def check_read(repo, files, path, text):
    exact(file(repo / path).decode(), files[path], "SOURCE")
    need(all(line.strip() in text for line in files[path].splitlines()), "READ")


def locate(root, repo, cfg, files, job, context, trace):
    home = root / "locate"
    text = job["brief"]["request"]
    task = normalized(text)
    tools = ["read"]
    runtime = display = first = None
    route = "OFF"
    if context:
        turn, prior, accepted, pins = context
        memory = MemoryService(load(cfg))
        req = Recall(task=task, details=True, max_bytes=plan.LIMITS["context_bytes"])
        profile = observe.profile_for(cfg, turn, pins, req, home, accepted)
        exact(sha(message(text, job["text"][0], req, profile)), job["text"][1])
        answer = extension.search(memory, req, repo, profile=profile, receipt=prior)
        route = answer["retrieval"]["decision"]
        view = answer["display"]
        need(
            len(canonical(view)) <= 3672
            and not view["rules"]
            and not view["wiki"]
            and not view.get("minimum")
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
            return "read", opening.request(first)
        p = params["file_path"]
        if p == packet.MANIFEST:
            check_read(repo, files, p, value)
            return "read", dict(file_path=orders.NOTES)
        if p == orders.NOTES:
            check_read(repo, files, p, value)
            opened["target"] = series.resolve(
                {k: files[k] for k in (packet.MANIFEST, orders.NOTES)}
            )
            return None
        exact(p, opened["path"])
        body = file(repo / p)
        need(body == files[p].encode())
        opened["proof"] = opening.checked(first, repo, body, value)
        trace = trace.append(
            Read(path=sha(p.encode()), source=sha(body), snapshot=snapshot, response=response)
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
    info = dict(
        route=route,
        context=len(canonical(display)) if display else 0,
        opened=opened.get("proof"),
        matched=opened.get("path") == opened["target"],
    )
    return opened["target"], trace, events, info


def write(root, repo, cfg, files, path, trace, text, prior=None):
    label = "revise" if prior else "first"
    task = normalized(text) + "\nEdit the selected entry and add a regression example."
    if prior:
        exact(prior["example"], False)
        task += " The independent installation failed the published example. Revise both files."
    delta = {}

    def choose(calls, result, shown, request):
        nonlocal trace
        need(shown is None)
        if not calls:
            return "read", dict(file_path=orders.NOTES)
        value = client.result_text(result)
        response = digest([label, len(calls), result])
        if len(calls) == 1:
            check_read(repo, files, orders.NOTES, value)
            return "read", dict(file_path=path)
        if len(calls) == 2:
            check_read(repo, files, path, value)
            trace = trace.append(
                Read(
                    path=sha(path.encode()),
                    source=sha(files[path].encode()),
                    snapshot=prior["artifact"] if prior else trace.run.snapshot,
                    response=response,
                )
            )
            delta.update(
                wire.rpc(
                    "script", dict(phase=label, path=path, source=sha(files[path].encode()))
                )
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
        root / label, repo, cfg, files, path, ["read", "write"], task, choose
    )
    files.update(delta)
    delivery.tree(repo, files)
    return trace, events, delta


def execute(root, job):
    run = Run.model_validate(series.describe(job))
    repo, cfg, files, base, context = prepare_tree(root, job, run)
    path, trace, events, info = locate(root, repo, cfg, files, job, context, Trace(run=run))
    exact(path, series.step(job["brief"]))
    previous = None
    for i in (1, 2):
        trace, observed, delta = write(
            root, repo, cfg, files, path, trace, job["brief"]["request"], previous
        )
        events.extend(observed)
        reply = wire.rpc("draft", dict(sequence=i, delta=delta, base=base, trace=trace.seal()))
        if not run.verification:
            exact(reply, {"sealed": True})
            break
        exact(sorted(reply), sorted(["artifact", "example", "receipt"]))
        exact(reply["artifact"], digest(delta))
        trace = trace.append(
            Check(artifact=digest(delta), passed=reply["example"], response=reply["receipt"])
        )
        if reply["example"] or i == 2:
            break
        previous = reply
    slot = job["cell"]["step"] + int(series.prelude(job["cell"]))
    commit = delivery.capture(repo, base, slot * 2, f"Contribution {slot}")
    delivery.tree(repo, files)
    end = common.hashes({k: v for k, v in files.items() if k != ".cairn/project.yaml"})
    if run.memory:
        exact(load(cfg).project_id, PROJECT)
    result = assess(trace, trace.seal(), digest(delta))
    return dict(
        base=base,
        commit=commit,
        end=digest(end),
        events=digest(events),
        selection=info,
        trace=trace.model_dump(mode="json"),
        observed=result.model_dump(mode="json"),
    )


def main():
    need(Path(extension.__file__).resolve().is_relative_to(sys.prefix))
    installer.child_ready()
    with tempfile.TemporaryDirectory(dir="/run") as tmp:
        send({"kind": "completed", "payload": execute(Path(tmp), receive())})
    exact(receive(), "CLOSE")
    send("DONE")


if __name__ == "__main__":
    lab.isolated(main)
