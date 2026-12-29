"""Same current bytes, different authorization histories. No fabricated empty receipt."""

from pathlib import Path

from pydantic import ValidationError

import cairn_continuity as extension
from cairn.binding import load
from cairn.context import TaskScope
from cairn.dsh_detail import DetailRequest, read_detail
from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.first_contact import Pins
from cairn.first_contact.bridge import Turn
from cairn.git import commit as head
from cairn.service import MemoryService
from cairn_continuity.handover import bind, capture
from cloud.codex.p15b.common import receive, send
from cloud.codex.p21 import delivery
from cloud.codex.p21.core import digest, exact, file, need
from cloud.codex.p22 import observe
from tests.integration import p20_client as client

from . import lab, probes


def guards(repo, cfg, home, turn, pins, proof, accepted, memory):
    task = "Continue where we left off."
    req = Recall(task=task, details=True, max_bytes=3672)
    profile = observe.profile_for(cfg, turn, pins, req, home, accepted)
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


def experiment(root, data):
    need(
        not any(
            Path("/" + p).exists()
            for p in ("labels", "subjects", "long", "adjacent", "vault", "out")
        )
    )
    with_history = "change" in data
    keys = {"files", "texts", "line"} | ({"change", "prior"} if with_history else set())
    exact(sorted(data), sorted(keys))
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
        start = observe.collect(
            root / "before", repo, cfg, memory, turn, pins, data["prior"], tree, follow=True
        )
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
    for name, task in zip(probes.HISTORY, data["texts"], strict=True):
        # The explicit switch in the fresh control starts a different work line.
        current = (
            turn
            if with_history or name != "switch"
            else turn.model_copy(update={"line": "newsubject"})
        )
        row = observe.collect(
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
            follow=True,
            compare=True,
        )
        need(all(file(repo / k) == body for k, body in tree.items()))
        send(row)
        exact(receive(), "NEXT")
    if with_history:
        send(guards(repo, cfg, root / "continue", turn, pins, prior, accepted, memory))
        exact(receive(), "NEXT")


if __name__ == "__main__":
    lab.isolated(lambda: observe.run(experiment))
