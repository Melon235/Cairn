"""Observe unlabelled questions with the installed G and B clients."""

import json
import os
import tempfile
import tomllib
from pathlib import Path

from cairn.binding import load
from cairn.dsh_recall import Recall
from cairn.first_contact import Manifest, Pins, search
from cairn.first_contact.bridge import Turn
from cairn.git import commit as head
from cairn.git import git
from cairn.guided import search as original
from cairn.safety import canonical, scan, sha
from cairn.service import MemoryService
from cloud.codex.p15b.common import receive, send
from cloud.codex.p18.questions import LIMIT
from tests.integration import p20_client as client
from tests.integration.p20_blind import evidence

from . import installer, packet
from .core import IDENTIFIER, digest, exact, need, raw

CHECK = (
    b"import tomllib\nfrom pathlib import Path\n\n"
    b"def test_entry():\n"
    b"    config = tomllib.loads(Path('app/pyproject.toml').read_text())\n"
    b"    assert len(config['project']['scripts']) == 1\n"
)


def estimate(home, repo, cfg, project, module, arm, text, pins, memory, tree):
    task = Recall(
        task=text,
        details=True,
        max_bytes=LIMIT[arm],
        minimum=[client.line.target_for(CHECK)] if arm == "B" else [],
    )
    scan(canonical(task))
    before = original(memory, task, repo)["display"]
    answer = search(memory, task, repo, pins=pins, reports=False)
    view = answer["display"]
    for key in ("rules", "wiki", "minimum"):
        exact(view.get(key), before.get(key))
    need(view["ranking"] == "LOCAL_HANDOFF" and len(canonical(view)) <= LIMIT[arm])
    need(not view.get("degraded") and not view.get("partial") and not view.get("more"))
    home.mkdir(mode=0o700)
    dsh, env = client.line.settings(home, cfg)
    if arm == "G":
        (home / "trace").mkdir(mode=0o700)
        flags = ["--assessment", "off", "--trace-dir", home / "trace"]
    else:
        flags = client.assistance(home, env, project, "app/" + module + ".py", "main", CHECK)
    turn = Turn(batch="offlineread", line=project, arm=arm, step=1)
    runtime = client.runtime(home, repo, cfg, turn, pins.revision, text, CHECK, None, project)
    rendered = []
    source = bool(view["evidence"])

    def choose(message):
        tools = {t["name"] for t in message["tools"]}
        need(
            len(raw(message)) <= 131072
            and "cairn_read" in tools
            and ("cairn_verify" in tools) == (arm == "B"),
            "CAPS",
        )
        shown = client.visible(message)
        exact(shown, view if source or arm == "B" else None)
        rendered.append(shown)
        if source:
            if len(rendered) == 1:
                return [("cairn_read", {"ref": "E1"})], ""
            result = json.loads(client.result_text(client.line.response(message, 1)))
            need(result["authority"] is False and result["trust"] == "untrusted_evidence")
            need(
                result["version"] == answer["memory"]["evidence"][0]["version"]
                and result["offset"] == 0
                and result["text"]
            )
        return [], "END"

    with client.line.local_messages(home, env, choose, limit=2) as received:
        out = client.line.run_flash(home, repo, env, dsh, flags, text.encode(), runtime=runtime)
    need(out.returncode == 0 and out.stdout.strip() == b"END")
    need(len(rendered) == len(received) == 1 + int(source))
    reason = client.trace(home, arm, rendered, pins.head, pins.revision)
    exact(reason, answer["retrieval"]["decision"])
    return dict(
        arm=arm,
        input=digest(text),
        route=reason,
        messages=len(received),
        detail=int(source),
        shown=int(rendered[0] is not None),
        guided=evidence(before, tree),
        handoff=evidence(view, tree),
    )


def observe(root, request):
    need(set(request) == {"files", "texts"} and set(request["files"]) >= {packet.MANIFEST})
    repo, cfg = root / "work", root / "binding"
    tree = {key: value.encode() for key, value in request["files"].items()}
    (name,) = tomllib.loads(tree[packet.MANIFEST].decode())["project"]["scripts"]
    need(IDENTIFIER.fullmatch(name))
    for key, value in tree.items():
        need(
            key == packet.MANIFEST
            or (
                key.startswith("app/")
                and key.endswith(".py")
                and ".." not in Path(key).parts
                and Path(key).as_posix() == key
            )
        )
        scan(value)
    tree[packet.CHECK] = CHECK
    client.create(repo, tree)
    project = "subject"
    client.bind(root, repo, cfg, project)
    client.commit(repo, "Bind the current source tree")
    need(git(repo, "rev-list", "--count", "--all").strip() == b"2")
    facts = client.index(repo, cfg, "app")
    need(facts["files"] == sum(p.endswith(".py") for p in tree if p.startswith("app/")))
    rev = facts["memory_revision"]
    manifest = Manifest(path=packet.MANIFEST, sha256=sha(tree[packet.MANIFEST]))
    pins = Pins(
        project=project, workspace="p17", head=head(repo), revision=rev, manifest=manifest
    )
    service = MemoryService(load(cfg))
    for i, question in enumerate(request["texts"]):
        for j, arm in enumerate(("G", "B") if i % 2 == 0 else ("B", "G")):
            home = root / f"session{i}-{j}"
            obs = estimate(home, repo, cfg, project, name, arm, question, pins, service, tree)
            need(
                head(repo) == pins.head
                and service.store.head() == rev
                and not git(repo, "status", "--porcelain")
            )
            need(all((repo / p).read_bytes() == body for p, body in tree.items()))
            send(obs)


def main():
    installer.child_ready()
    with tempfile.TemporaryDirectory(dir="/run") as tmp:
        observe(Path(tmp), receive())
    send("SEALED")
    exact(receive(), "CLOSE")
    send("DONE")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except Exception as exc:
        installer.stopped(exc)
        raise SystemExit(1) from None
