"""Same current bytes, different authorization histories. No fabricated empty receipt."""

from pathlib import Path

from cairn.binding import load
from cairn.context import TaskScope
from cairn.dsh_recall import Recall
from cairn.dsh_search import _PY_PATH
from cairn.errors import CairnError
from cairn.first_contact import Pins, search
from cairn.first_contact.bridge import Turn
from cairn.git import commit as head
from cairn.service import MemoryService
from cairn_continuity.handover import capture
from cloud.codex.p15b.common import receive, send
from cloud.codex.p21 import delivery
from cloud.codex.p21.core import digest, exact, file, need
from cloud.codex.p22 import observe
from tests.integration import p20_client as client
from tests.integration.p20_blind import evidence

from . import lab, probes, recall


def direct_projections(row, text, memory, root, pins, tree):
    # Only these two controls use explicit paths. The candidate has already
    # authenticated the full current profile and performed its normal lookup.
    need(_PY_PATH.search(text))
    req = Recall(task=text, details=True, max_bytes=3672)
    if pins.previous:
        try:
            search(memory, req, root, pins=pins)
        except CairnError as error:
            exact(error.code, "INVALID_REQUEST", "LEGACY_PATH")
        else:
            need(False, "LEGACY_GUARD")
    current = pins.model_copy(update={"previous": None})
    for method in ("strict", "report"):
        answer = search(memory, req, root, pins=current, reports=method == "report")
        exact(answer["retrieval"]["decision"], "DIRECT")
        row[method] = evidence(answer["display"], tree)


def experiment(root, data):
    need(
        not any(
            Path("/" + p).exists()
            for p in ("labels", "subjects", "long", "adjacent", "vault", "out")
        )
    )
    resume = data.pop("resume")
    with_history = "change" in data
    need(not resume or (with_history and data["line"] == "history1"))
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
        start = (
            None
            if resume
            else observe.collect(
                root / "before", repo, cfg, memory, turn, pins, data["prior"], tree, follow=True
            )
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
        if resume and name not in ("exact", "basename"):
            continue
        direct = name in ("exact", "basename")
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
            compare=not direct,
        )
        if direct:
            direct_projections(row, task, memory, repo, pins, tree)
        need(all(file(repo / k) == body for k, body in tree.items()))
        send(row)
        exact(receive(), "NEXT")
    if with_history:
        send(recall.guards(repo, cfg, root / "continue", turn, pins, prior, accepted, memory))
        exact(receive(), "NEXT")


if __name__ == "__main__":
    lab.isolated(lambda: observe.run(experiment))
