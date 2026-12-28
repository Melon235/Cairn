"""Installed observation on successive real snapshots. No project code is imported."""

from pydantic import ValidationError

from cairn.binding import load
from cairn.errors import CairnError
from cairn.first_contact import Pins
from cairn.first_contact.bridge import Profile, Turn
from cairn.git import commit as head
from cairn.service import MemoryService
from cairn_continuity.handover import bind, capture
from cloud.codex.p15b.common import receive, send
from cloud.codex.p21.core import exact, file, need
from tests.integration import p20_client as client

from . import chapters, lab, observe


def stale(repo, pins, turn, past):
    proof, prior = past
    previous = pins.model_copy(update={"previous": proof.commit})

    def profile(step):
        return Profile(
            turn=turn.model_copy(update={"step": step}),
            pins=previous,
            last=prior,
            request_sha256="1" * 64,
            config_sha256="2" * 64,
        )

    # The previous delivery was authentic. It must not authorize the turn after next.
    rejected = []
    try:
        profile(turn.step)
    except ValidationError:
        rejected.append("round")
    # Even a replay of the old step has to reject its changed files at the newer HEAD.
    try:
        bind(repo, profile(turn.step - 1), proof)
    except CairnError as exc:
        exact(exc.code, "VERSION_UNRESOLVED")
        rejected.append("content")
    exact(rejected, ["round", "content"])
    return rejected


def experiment(root, packet):
    name = packet["line"]
    need(name in chapters.NAMES)
    repo, cfg = root / "subject", root / "binding"
    tree = chapters.historical(0, packet["tree"])
    client.create(repo, tree)
    client.bind(root, repo, cfg, "timeline")
    client.commit(repo, "Bind working history")
    history = []
    for i, (task, _) in enumerate(chapters.QUESTIONS[name]):
        revision = client.index(repo, cfg, "cairn")["memory_revision"]
        turn = Turn(batch="archived", line=name, arm="G", step=i + 1)
        proof, prior = history[-1] if i else (None, None)
        pins = Pins(
            project="timeline",
            workspace="p17",
            head=head(repo),
            revision=revision,
            previous=proof.commit if proof else None,
        )
        guards = stale(repo, pins, turn, history[-2]) if i > 1 else []
        hot = None
        cold = None
        modes = ["receipt", "fresh"] if i else ["receipt"]
        if (chapters.NAMES.index(name) + i) % 2:
            modes.reverse()
        for mode in modes:
            # Keep the source and index identical, vary only the previous-delivery binding.
            paired = mode == "receipt"
            observation = observe.collect(
                root / f"step-{i + 1}-{mode}",
                repo,
                cfg,
                MemoryService(load(cfg)),
                turn if paired else turn.model_copy(update={"step": 1}),
                pins if paired else pins.model_copy(update={"previous": None}),
                task,
                tree,
                prior=prior if paired else None,
                receipt=proof if paired else None,
                page=True,
            )
            if paired:
                hot = observation
            else:
                cold = observation
            need(all(file(repo / p) == body for p, body in tree.items()))
        send(dict(head=pins.head, revision=revision, hot=hot, cold=cold, guards=guards))
        if i == 3:
            exact(receive(), "END")
            return
        tree = chapters.historical(i + 1, receive())
        for p, body in tree.items():
            path = repo / p
            path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
            path.write_bytes(body)
        client.commit(repo, "Next historical snapshot")
        status, primary = chapters.decision(name, i + 1)
        proof = capture(
            repo,
            turn,
            project=pins.project,
            workspace=pins.workspace,
            scope=pins.scope,
            task=task,
            outcome=status,
            delivery=chapters.TREES[i + 1],
            primary=primary,
        )
        send(dict(record=proof.model_dump(mode="json")))
        history.append((proof, proof.accepted(receive())))
    raise ValueError("INCOMPLETE")


if __name__ == "__main__":
    lab.isolated(lambda: observe.run(experiment), child=True)
