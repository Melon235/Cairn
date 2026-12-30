"""Exercise the installed reader in dsh. No answer manifest enters this namespace."""

import json
import sys
import tempfile
from pathlib import Path

from pydantic import ValidationError

import cairn_continuity
import cairn_navigation as extension
from cairn.binding import load
from cairn.context import TaskScope
from cairn.dsh_detail import DetailRequest, read_detail
from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.first_contact import Pins
from cairn.first_contact.bridge import Turn
from cairn.git import commit as head
from cairn.git import git
from cairn.guided import search as guided
from cairn.safety import canonical, scan, sha
from cairn.service import MemoryService
from cairn_continuity.dispatch import message
from cairn_continuity.handover import bind, capture
from cairn_navigation.bridge import stage
from cloud.codex.p15b.common import receive, send
from cloud.codex.p21 import delivery, installer
from cloud.codex.p21.core import digest, exact, file, need, raw
from cloud.codex.p22 import opening
from cloud.codex.p22.observe import profile_for, trace
from cloud.codex.p23 import probes
from integrations.dsh.first_contact.build import prepare
from tests.integration import p20_client as client
from tests.integration.p20_blind import delivered, evidence

from . import lab


def guards(repo, cfg, home, turn, pins, proof, accepted, memory):
    task = "Continue where we left off."
    req = Recall(task=task, details=True, max_bytes=3672)
    profile = profile_for(cfg, turn, pins, req, home, accepted)
    bind(repo, profile, proof)
    hits = []

    def reject(key, fn, code):
        try:
            fn()
        except CairnError as e:
            exact(e.code, code)
        except ValidationError:
            exact(code, "SCHEMA")
        else:
            need(False, "FAIL_OPEN")
        hits.append(key)

    changed = proof.model_copy(update={"primary": None})
    reject("changed", lambda: bind(repo, profile, changed), "SOURCE_UNVERIFIED")
    for k, v in (
        ("step", 3),
        ("arm", "B"),
        ("batch", "elsewhere"),
        ("line", "foreign"),
        ("workspace", "neighbor"),
        ("project", "neighbor"),
    ):
        other = profile.model_copy(update={"last": accepted.model_copy(update={k: v})})
        reject(k, lambda other=other: bind(repo, other, proof), "SCHEMA")

    def lookup(change):
        test = profile.model_copy(update={"pins": pins.model_copy(update=change)})
        extension.search(memory, req, repo, profile=test, receipt=proof)

    reject("revision", lambda: lookup({"revision": "b" * 40}), "REVISION_CONFLICT")
    reject("head", lambda: lookup({"head": "c" * 40}), "VERSION_UNRESOLVED")
    # A fabricated evidence ID must not open a record even with valid scope and snapshot.
    state = memory.read()
    ask = DetailRequest(
        revision=state.revision,
        snapshot=state.code.fingerprint,
        id="unpublished-record",
        version="f" * 64,
    )
    reject("read", lambda: read_detail(memory, ask, repo), "NOT_FOUND")
    path = repo / proof.primary
    path.write_bytes(file(path) + b"\n# updated\n")
    reject("dirty", lambda: lookup({}), "VERSION_UNRESOLVED")
    client.commit(repo, "Replace the prior implementation")
    refreshed = client.index(repo, cfg, "app")
    reject(
        "stale",
        lambda: lookup({"head": head(repo), "revision": refreshed["memory_revision"]}),
        "VERSION_UNRESOLVED",
    )
    return hits


def collect(
    home, repo, cfg, memory, turn, pins, task, tree, *, prior=None, receipt=None, page=False
):
    arm = turn.arm
    exact(arm, "G")
    home.mkdir(mode=0o700)
    dsh, env = client.line.settings(home, cfg)
    flags = ["--assessment", "off", "--trace-dir", home / "trace"]
    (home / "trace").mkdir(mode=0o700)
    request = Recall(task=task, details=True, max_bytes=3672)
    scan(canonical(request))
    profile = profile_for(cfg, turn, pins, request, home, prior)
    # The supervisor compares this original-input digest to the sealed manifest.
    ticket = digest(task)
    wire = message(task, ticket, request, profile)
    answer = extension.search(memory, request, repo, profile=profile, receipt=receipt)
    exact(answer["retrieval"]["task_bytes"], len(wire))
    view = answer["display"]
    need(len(canonical(view)) <= 3672 and not view.get("degraded"))
    need("minimum" not in view)
    context = guided(memory, request, repo)["display"]
    earlier = cairn_continuity.search(memory, request, repo, profile=profile, receipt=receipt)[
        "display"
    ]
    for key in ("rules", "wiki", "minimum"):
        exact(view.get(key), context.get(key))
        exact(view.get(key), earlier.get(key))
    other = {"previous": evidence(earlier, tree)}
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
        or view["rules"]
        or view["wiki"]
    )

    def respond(msg):
        tools = {t["name"] for t in msg["tools"]}
        need(
            len(raw(msg)) <= 131072 and "cairn_read" in tools and "cairn_verify" not in tools,
            "TOOLS",
        )
        shown = delivered(msg)
        exact(shown, view if expected else None, "PROJECTION")
        displays.append(shown)
        if source and len(displays) < 3:
            if len(displays) == 1:
                return [("cairn_read", {"ref": "E1"})], ""
            result = json.loads(client.result_text(client.line.response(msg, 1)))
            need(result["authority"] is False and result["trust"] == "untrusted_evidence")
            need(
                result["version"] == answer["memory"]["evidence"][0]["version"]
                and result["offset"] == 0
                and result["text"]
            )
            target = shown["evidence"][0]["title"]
            need(target in tree and file(repo / target) == tree[target])
            options = {"file_path": target}
            if page:
                options = opening.request(shown["evidence"][0])
                opening.receipt(target, tree[target], options["offset"])
            return [("read", options)], ""
        if len(displays) == 3:
            target = shown["evidence"][0]["title"]
            body = file(repo / target)
            content = client.result_text(client.line.response(msg, 2))
            need(body == tree[target])
            if page:
                opened.append(opening.checked(shown["evidence"][0], repo, body, content))
            else:
                need(all(v.strip() in content for v in body.decode().splitlines()))
                opened.append([sha(target.encode()), sha(body)])
        return [], "END"

    with client.line.local_messages(home, env, respond, limit=3) as received:
        out = client.line.run_flash(home, repo, env, dsh, flags, wire, runtime=runtime)
    need(out.returncode == 0 and out.stdout.strip() == b"END")
    need(len(received) == len(displays) == 1 + int(source) * 2)
    need(len(opened) == int(source))
    other.update(opened=opened)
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


def experiment(root, data):
    need(
        not any(
            Path("/" + p).exists()
            for p in ("labels", "subjects", "long", "adjacent", "vault", "out")
        )
    )
    report = "report" in data
    if report:
        exact(data.pop("report"), True)
    with_history = "change" in data
    keys = {"files", "texts", "line"} | ({"change", "prior"} if with_history else set())
    exact(sorted(data), sorted(keys))
    need(not (report and with_history))
    repo, cfg = root / "work", root / "binding"
    tree = {k: v.encode() for k, v in data["files"].items()}
    client.create(repo, tree)
    client.bind(root, repo, cfg, "subject")
    client.commit(repo, "Bind the public tree")
    facts = client.index(repo, cfg, "app")
    memory = MemoryService(load(cfg))
    turn = Turn(batch="mechanism", line=data["line"], arm="G", step=1)
    pins = Pins(
        project="subject", workspace="p17", head=head(repo), revision=facts["memory_revision"]
    )
    prior = accepted = None
    if with_history:
        start = collect(root / "before", repo, cfg, memory, turn, pins, data["prior"], tree)
        change = data["change"]
        (target,) = change
        delivery.apply(repo, change)
        tree.update({target: change[target].encode()})
        client.commit(repo, "Accept a change on this line")
        updated = client.index(repo, cfg, "app")
        need(head(repo) != pins.head and updated["memory_revision"] != pins.revision)
        pins = pins.model_copy(
            update={
                "head": head(repo),
                "previous": head(repo),
                "revision": updated["memory_revision"],
            }
        )
        prior = capture(
            repo,
            turn,
            project="subject",
            workspace="p17",
            scope=TaskScope(),
            task=data["prior"],
            outcome="ACCEPTED",
            delivery=digest(change),
            primary=target,
        )
        send(dict(start=start, receipt=prior.model_dump(mode="json")))
        accepted = prior.accepted(receive())
        turn = turn.model_copy(update={"step": 2})
    for name, task in zip(
        probes.TYPES if report else probes.HISTORY, data["texts"], strict=True
    ):
        # The explicit switch in the fresh control starts a different work line.
        current = (
            turn
            if with_history or name != "switch"
            else turn.model_copy(update={"line": "newsubject"})
        )
        row = collect(
            root / name,
            repo,
            cfg,
            memory,
            current,
            pins,
            task,
            tree,
            prior=accepted,
            receipt=prior,
            page=report,
        )
        need(all(file(repo / k) == body for k, body in tree.items()))
        send(row)
        exact(receive(), "NEXT")
    if with_history:
        send(guards(repo, cfg, root / "continue", turn, pins, prior, accepted, memory))
        exact(receive(), "NEXT")


def main():
    for pkg in (extension, cairn_continuity):
        need(Path(pkg.__file__).resolve().is_relative_to(sys.prefix))
    installer.child_ready()
    with tempfile.TemporaryDirectory(dir="/run") as tmp:
        experiment(Path(tmp), receive())
    send("SEALED")
    exact(receive(), "CLOSE")
    send("DONE")


if __name__ == "__main__":
    lab.isolated(main)
