"""Run one real, installed client at a time. Only unlabelled inputs cross into this process."""

import json
import os
import sys
import tempfile
import tomllib
from pathlib import Path

import cairn_continuity as extension
from cairn.binding import load
from cairn.dsh_recall import Recall
from cairn.first_contact import Manifest, Pins, search
from cairn.first_contact.bridge import Profile, Turn
from cairn.git import commit as head
from cairn.git import git
from cairn.guided import search as guided
from cairn.safety import canonical, scan, sha
from cairn.service import MemoryService
from cairn_continuity.bridge import stage
from cairn_continuity.dispatch import message
from cloud.codex.p15b.common import receive, send
from cloud.codex.p18.questions import LIMIT
from cloud.codex.p21 import installer, packet, readers, review
from cloud.codex.p21.core import digest, exact, file, need, raw
from integrations.dsh.first_contact.build import prepare
from tests.integration import p20_client as client
from tests.integration.p20_blind import delivered, evidence

from .lab import isolated


def profile_for(cfg, turn, pins, req, home, prior=None):
    return Profile(
        turn=turn,
        pins=pins,
        config_sha256=sha(file(cfg)),
        request_sha256=sha(canonical(req)),
        last=prior,
        policy_sha256=sha(file(home / "policy.json")) if turn.arm == "B" else None,
    )


def trace(home, pins, answer, displays):
    (path,) = (home / "trace").glob("cairn-*.jsonl")
    rows = [json.loads(row) for row in file(path, private=True).splitlines()]
    need(all(r["seq"] == i and r["schema"] == 1 for i, r in enumerate(rows, 1)))
    first, last = rows[0], rows[-1]
    need(
        first["event"] == "recall"
        and first["revision"] == pins.revision
        and first["head"] == pins.head
    )
    exact(first["ranking"], answer["display"]["ranking"])
    need(not first["degraded"])
    exact(first["retrieval"]["display_sha256"], sha(canonical(answer["display"])))
    exact(first["retrieval"]["decision"], answer["retrieval"]["decision"])
    need(
        last["event"] == "end" and last["complete"] is True and last["terminal"] == "completed"
    )
    observed = [r for r in rows if r["event"] == "request"]
    exact([r["request"] for r in observed], list(range(1, len(displays) + 1)))
    exact([r["included"] for r in observed], [v is not None for v in displays])


def collect(
    home,
    repo,
    cfg,
    memory,
    turn,
    pins,
    task,
    tree,
    *,
    module=None,
    prior=None,
    receipt=None,
    compare=False,
    follow=False,
    page=False,
    progress=None,
):
    def mark(name):
        if progress is not None:
            progress(name)

    mark("BINDING")
    need(not (follow and page))
    if page:
        from . import opening

        follow = True
    arm = turn.arm
    home.mkdir(mode=0o700)
    dsh, env = client.line.settings(home, cfg)
    flags = ["--assessment", "off", "--trace-dir", home / "trace"]
    check = readers.CHECK
    if arm == "B":
        flags = client.assistance(
            home, env, pins.project, "app/" + module + ".py", "main", check
        )
    else:
        (home / "trace").mkdir(mode=0o700)
    mark("REQUEST")
    request = Recall.model_validate(
        dict(
            task=task,
            details=True,
            max_bytes=LIMIT[arm],
            minimum=[client.line.target_for(check)] if arm == "B" else [],
        )
    )
    scan(canonical(request))
    profile = profile_for(cfg, turn, pins, request, home, prior)
    # The supervisor compares this original-input digest to the sealed manifest.
    ticket = digest(task)
    wire = message(task, ticket, request, profile)
    mark("RETRIEVAL")
    answer = extension.search(memory, request, repo, profile=profile, receipt=receipt)
    exact(answer["retrieval"]["task_bytes"], len(wire))
    view = answer["display"]
    need(len(canonical(view)) <= LIMIT[arm] and not view.get("degraded"))
    if arm == "B":
        (target,) = view["minimum"]
        need(target["action"] == "RUN" and target["status"] == "NOT_RUN")
    else:
        need("minimum" not in view)
    mark("COMPARISON")
    context = guided(memory, request, repo)["display"]
    for key in ("rules", "wiki", "minimum"):
        exact(view.get(key), context.get(key))
    other = {}
    if compare:
        for method in ("strict", "report"):
            other[method] = evidence(
                search(memory, request, repo, pins=pins, reports=method == "report")["display"],
                tree,
            )
    mark("INSTALL")
    bundle = home / "client"
    prepare(bundle)
    runtime = (bundle, stage(home / "host", repo, profile, receipt=receipt))
    displays = []
    opened = []
    source = bool(view["evidence"])
    expected = bool(
        source
        or view.get("entries")
        or view.get("more")
        or view["partial"]
        or arm == "B"
        or view["rules"]
        or view["wiki"]
    )

    def respond(msg):
        mark("TOOLS")
        tools = {t["name"] for t in msg["tools"]}
        need(
            len(raw(msg)) <= 131072
            and "cairn_read" in tools
            and ("cairn_verify" in tools) == (arm == "B"),
            "TOOLS",
        )
        mark("PROJECTION")
        shown = delivered(msg)
        exact(shown, view if expected else None, "PROJECTION")
        displays.append(shown)
        if source and len(displays) < 3:
            mark("DETAIL")
            if len(displays) == 1:
                return [("cairn_read", {"ref": "E1"})], ""
            result = json.loads(client.result_text(client.line.response(msg, 1)))
            need(result["authority"] is False and result["trust"] == "untrusted_evidence")
            need(
                result["version"] == answer["memory"]["evidence"][0]["version"]
                and result["offset"] == 0
                and result["text"]
            )
            if follow:
                mark("OPEN")
                target = shown["evidence"][0]["title"]
                need(target in tree and file(repo / target) == tree[target])
                options = {"file_path": target}
                if page:
                    options = opening.request(shown["evidence"][0])
                    opening.receipt(target, tree[target], options["offset"])
                return [("read", options)], ""
        if len(displays) == 3:
            mark("OPEN")
            target = shown["evidence"][0]["title"]
            body = file(repo / target)
            content = client.result_text(client.line.response(msg, 2))
            need(body == tree[target])
            if page:
                opened.append(opening.checked(shown["evidence"][0], repo, body, content))
            else:
                need(all(v.strip() in content for v in body.decode().splitlines()))
                opened.append([sha(target.encode()), sha(body)])
        mark("FINALIZE")
        return [], "END"

    mark("LOOPBACK")
    with client.line.local_messages(home, env, respond, limit=2 + int(follow)) as received:
        out = client.line.run_flash(home, repo, env, dsh, flags, wire, runtime=runtime)
    need(out.returncode == 0 and out.stdout.strip() == b"END")
    need(len(received) == len(displays) == 1 + int(source) * (1 + int(follow)))
    if follow:
        need(len(opened) == int(source))
        other.update(opened=opened)
    mark("TRACE")
    trace(home, pins, answer, displays)
    exact([head(repo), memory.store.head()], [pins.head, pins.revision])
    need(not git(repo, "status", "--porcelain"))
    return dict(
        input=ticket,
        arm=arm,
        shown=int(expected),
        detail=int(source),
        messages=len(received),
        route=answer["retrieval"]["decision"],
        guided=evidence(context, tree),
        candidate=evidence(view, tree),
        **other,
    )


def regression(root, request):
    tree = {k: v.encode() for k, v in request["files"].items()}
    (module,) = tomllib.loads(tree[packet.MANIFEST].decode())["project"]["scripts"]
    tree[packet.CHECK] = readers.CHECK
    for name, value in tree.items():
        need(
            name == packet.CHECK
            or name == packet.MANIFEST
            or (
                name.startswith("app/")
                and name.endswith(".py")
                and ".." not in Path(name).parts
                and Path(name).as_posix() == name
            )
        )
        scan(value)
    repo, cfg = root / "work", root / "binding"
    client.create(repo, tree)
    client.bind(root, repo, cfg, "subject")
    client.commit(repo, "Bind the current source tree")
    facts = client.index(repo, cfg, "app")
    need(facts["files"] == len(tree) - 2)
    memory = MemoryService(load(cfg))
    pins = Pins(
        project="subject",
        workspace="p17",
        head=head(repo),
        revision=facts["memory_revision"],
        manifest=Manifest(path=packet.MANIFEST, sha256=sha(tree[packet.MANIFEST])),
    )
    for i, text in enumerate(request["texts"]):
        for j in range(2):
            turn = Turn(batch="offline", line="regression", arm=review.arm(2 * i + j), step=1)
            result = collect(
                root / f"session{i}-{j}",
                repo,
                cfg,
                memory,
                turn,
                pins,
                text,
                tree,
                module=module,
            )
            need(all(file(repo / p) == body for p, body in tree.items()))
            send(result)
            exact(receive(), "NEXT")


def run(function):
    need(Path(extension.__file__).resolve().is_relative_to(sys.prefix))
    installer.child_ready()
    with tempfile.TemporaryDirectory(dir="/run") as tmp:
        function(Path(tmp), receive())
    send("SEALED")
    exact(receive(), "CLOSE")
    send("DONE")


if __name__ == "__main__":
    os.umask(0o077)
    isolated(lambda: run(regression), child=True)
