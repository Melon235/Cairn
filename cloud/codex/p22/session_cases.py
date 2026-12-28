"""Separate, installed dsh invocations over a real version transition."""

from pydantic import ValidationError

import cairn_continuity as extension
from cairn.binding import load
from cairn.context import TaskScope
from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.first_contact import Manifest, Pins
from cairn.first_contact.bridge import Turn
from cairn.git import commit as head
from cairn.safety import canonical, sha
from cairn.service import MemoryService
from cairn_continuity.handover import bind, capture
from cloud.codex.p15b.common import receive, send
from cloud.codex.p18.questions import LIMIT
from cloud.codex.p21 import packet, readers
from cloud.codex.p21.core import exact, file, need
from tests.integration import p20_client as client

from . import handover_cases as fixed
from . import lab, observe


def negative(repo, cfg, home, turn, pins, proof, accepted, memory):
    # The same receipt must never admit a different choice, scope or current tree.
    controls = []
    task = "继续上次的工作"
    req = Recall.model_validate(
        dict(
            task=task,
            details=True,
            max_bytes=LIMIT[turn.arm],
            minimum=[client.line.target_for(readers.CHECK)] if turn.arm == "B" else [],
        )
    )
    parent = observe.profile_for(cfg, turn, pins, req, home, accepted)
    bind(repo, parent, proof)

    def reject(name, call, kind=CairnError, reason="SOURCE_UNVERIFIED"):
        try:
            call()
        except kind as exc:
            if kind is CairnError:
                exact(exc.code, reason)
            controls.append(name)
        else:
            raise ValueError("FAIL_OPEN")

    changed = proof.model_copy(update={"primary": fixed.OTHER})
    reject("signature_target", lambda: bind(repo, parent, changed))
    scope = proof.model_copy(update={"scope_sha256": "7" * 64})
    different = parent.model_copy(update={"last": scope.accepted(sha(canonical(scope)))})
    reject("scope", lambda: bind(repo, different, scope))
    for name, key, value in [
        ("turn", "step", 3),
        ("group", "arm", "G" if turn.arm == "B" else "B"),
        ("workspace", "workspace", "other"),
        ("project", "project", "other"),
        ("batch", "batch", "foreign"),
        ("line", "line", "other"),
    ]:
        other = parent.model_copy(update={"last": accepted.model_copy(update={key: value})})
        reject(name, lambda other=other: bind(repo, other, proof), ValidationError)

    def lookup(changes):
        profile = parent.model_copy(update={"pins": pins.model_copy(update=changes)})
        extension.search(memory, req, repo, profile=profile, receipt=proof)

    reject("revision", lambda: lookup({"revision": "b" * 40}), reason="REVISION_CONFLICT")
    reject("head", lambda: lookup({"head": "c" * 40}), reason="VERSION_UNRESOLVED")
    (repo / fixed.PRIMARY).write_bytes(fixed.source(3)[fixed.PRIMARY])
    reject("dirty", lambda: lookup({}), reason="VERSION_UNRESOLVED")
    client.commit(repo, "A replacement of the earlier source")
    newest = client.index(repo, cfg, "app")
    reject(
        "stale",
        lambda: lookup({"head": head(repo), "revision": newest["memory_revision"]}),
        reason="VERSION_UNRESOLVED",
    )
    exact(controls, fixed.GUARDS)
    return controls


def experiment(root, arm):
    need(arm in ["G", "B"])
    repo, cfg = root / "work", root / "binding"
    tree = {**fixed.source(1), packet.CHECK: readers.CHECK}
    client.create(repo, tree)
    client.bind(root, repo, cfg, "subject")
    client.commit(repo, "Bind the current source tree")
    facts = client.index(repo, cfg, "app")
    memory = MemoryService(load(cfg))
    current = Turn(batch=fixed.BATCH, line=fixed.LINE, arm=arm, step=1)
    initial = Pins(
        project="subject",
        workspace="p17",
        head=head(repo),
        revision=facts["memory_revision"],
        manifest=Manifest(path=packet.MANIFEST, sha256=sha(tree[packet.MANIFEST])),
    )
    send(
        observe.collect(
            root / "previous",
            repo,
            cfg,
            memory,
            current,
            initial,
            fixed.FIRST,
            tree,
            module="main",
            follow=True,
        )
    )
    exact(receive(), "NEXT")
    # The host scripts a two-file delivery between real sessions. This is not a model patch.
    tree = {**fixed.source(2), packet.CHECK: readers.CHECK}
    for name in (fixed.PRIMARY, fixed.OTHER):
        (repo / name).write_bytes(tree[name])
    client.commit(repo, "A two-file delivery")
    after = client.index(repo, cfg, "app")
    need(after["memory_revision"] != initial.revision and head(repo) != initial.head)
    pins = initial.model_copy(
        update=dict(head=head(repo), previous=head(repo), revision=after["memory_revision"])
    )
    step = current.model_copy(update={"step": 2})
    receipts = {}
    for name in fixed.PROOFS:
        proof = capture(
            repo,
            current,
            project="subject",
            workspace="p17",
            scope=TaskScope(),
            task=fixed.TASK,
            outcome="FAILED" if name == "failed" else "ACCEPTED",
            primary=fixed.PRIMARY if name == "selected" else None,
            delivery=fixed.delivery(),
        )
        send({"receipt": proof.model_dump(mode="json")})
        receipts[name] = (proof, proof.accepted(receive()))
    for label, mode, task, _, _ in fixed.CASES:
        evidence, accepted = receipts[mode]
        observation = observe.collect(
            root / label,
            repo,
            cfg,
            memory,
            step,
            pins,
            task,
            tree,
            module="main",
            prior=accepted,
            receipt=evidence,
            follow=True,
        )
        need(all(file(repo / p) == body for p, body in tree.items()))
        send(observation)
        exact(receive(), "NEXT")
    send(
        negative(repo, cfg, root / fixed.CASES[0][0], step, pins, *receipts["selected"], memory)
    )
    exact(receive(), "NEXT")


if __name__ == "__main__":
    lab.isolated(lambda: observe.run(experiment), child=True)
