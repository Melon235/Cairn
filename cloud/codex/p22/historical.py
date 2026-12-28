"""One unlabelled case. Historical source is data only and is never imported."""

import base64
from pathlib import Path

from cairn.binding import load
from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.first_contact import Pins
from cairn.first_contact.bridge import Turn
from cairn.git import commit as head
from cairn.git import git
from cairn.safety import canonical, scan
from cairn.service import MemoryService
from cloud.codex.p15b.common import receive, send
from cloud.codex.p20.blind import packet
from cloud.codex.p21.core import exact, file, need
from tests.integration import p20_client as client

from . import lab, observe


def experiment(root, data, *, page=False):
    for name in (
        "archives",
        "judge",
        "keys",
        "subjects",
        "output",
        "audit",
        "case",
        "workspace/cairn-progress",
    ):
        need(not (Path("/") / name).exists())
    exact(sorted(data), ["files", "scope", "task", "tree"])
    folder = data["scope"]
    need(folder.isascii() and folder.isalpha())
    tree = {
        str(packet.relative(p)): base64.b64decode(v, validate=True)
        for p, v in data["files"].items()
    }
    need(all(p.startswith(folder + "/") and p.endswith(".py") for p in tree))
    exact(packet.inventory(tree), data["tree"])
    text = data["task"]
    stage = "QUESTION"

    def progress(name):
        nonlocal stage
        stage = name

    try:
        scan(canonical(Recall(task=text, details=True, max_bytes=3672)))
        stage = "INDEX"
        repo, cfg = root / "work", root / "binding"
        client.create(repo, tree)
        client.bind(root, repo, cfg, "fresh")
        client.commit(repo, "Bind one historical tree")
        exact(git(repo, "rev-list", "--count", "--all").strip().decode(), "2")
        revision = client.index(repo, cfg, folder)["memory_revision"]
        memory = MemoryService(load(cfg))
        pins = Pins(project="fresh", workspace="p17", head=head(repo), revision=revision)
        turn = Turn(batch="exercise", arm="G", step=1, line="handoff")
        stage = "CLIENT"
        row = observe.collect(
            root / "session",
            repo,
            cfg,
            memory,
            turn,
            pins,
            text,
            tree,
            compare=True,
            page=page,
            progress=progress if page else None,
        )
        stage = "SNAPSHOT"
        need(all(file(repo / p) == v for p, v in tree.items()))
        result = dict(status="OK", row=row)
    except CairnError as exc:
        result = dict(status="BLOCKED" if exc.code == "SECRET_DETECTED" else stage)
    except Exception:
        result = dict(status=stage)
    send(result)
    exact(receive(), "NEXT")


if __name__ == "__main__":
    lab.isolated(lambda: observe.run(experiment), child=True)
