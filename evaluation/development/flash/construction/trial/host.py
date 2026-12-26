"""A fresh native dsh process, a private worktree and a pinned synthetic memory per slot."""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from cairn.binding import bind
from cairn.dsh_history import publish
from cairn.git import git
from cairn.service import MemoryService

from ...pilot.host import FAKE, PLUGIN, read_events, write
from ..exercise import write as materialize
from .base import APP, PUBLIC, SCOPE, SELECTOR, changed, encode, scope, sha, tree_hash
from .cases import visible_test
from .ledger import COMMON
from .tickets import TICKETS, prompt

HERE = Path(__file__).resolve().parent
SECONDS = 1200
TOOLS = COMMON
HOST_VERSION = "0.2.2-rc.1"


def policy(project):
    return dict(
        schema=1,
        policy_id="yard",
        project_id=project,
        workspace_id="dev",
        roots=SCOPE[:2],
        test_roots=SCOPE[2:],
        execution_mode="isolated",
        claim_templates=[
            dict(key="api", predicate="defines_symbol", subject="process", path=APP + "api.py")
        ],
        probe_groups=[
            dict(
                id="public",
                adapter="pytest_minimum",
                endpoint_id="pytest_v1",
                minimum_keys=["minimum"],
            )
        ],
    )


def smoke(test):
    return [
        dict(
            key="minimum",
            require_fresh=True,
            expected_cases=[sha(SELECTOR.encode())],
            test=dict(
                path=PUBLIC, runner="pytest", symbol="test_public", content_sha256=sha(test)
            ),
        )
    ]


def approved(feature, stage, snapshots):
    visible = {PUBLIC: visible_test(feature, stage)}
    if stage > 1:
        notes = []
        for i in range(1, stage):
            notes.append(f"Milestone {i}\n" + TICKETS[feature][i - 1])
            old = snapshots[i - 1]
            for p in changed(old, snapshots[i]):
                if p in old and p.startswith(APP):
                    visible[f"history/before{i}/" + Path(p).name + ".txt"] = old[p]
        visible["history/decisions.md"] = ("\n\n".join(notes) + "\n").encode()
    return visible


def commit(repo, index, message):
    """Generate the same synthetic history for identical input, irrespective of wall time."""
    git(repo, "add", "--all")
    tree = git(repo, "write-tree").decode().strip()
    parent = (
        "" if index == 0 else "parent " + git(repo, "rev-parse", "HEAD").decode().strip() + "\n"
    )
    identity = f"Yard <yard@example.invalid> {1700000000 + index} +0000"
    raw = (
        f"tree {tree}\n{parent}author {identity}\ncommitter {identity}\n\n{message}\n".encode()
    )
    oid = git(repo, "hash-object", "-w", "-t", "commit", "--stdin", data=raw).decode().strip()
    git(repo, "update-ref", "HEAD", oid)


def setup(root, folder, slot, snapshots, project):
    feature, stage, arm = slot["feature"], slot["stage"], slot["arm"]
    if len(snapshots) != stage:
        raise ValueError("Wrong snapshot generation")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    repo = root / "work"
    visible = approved(feature, stage, snapshots)
    start = time.monotonic()
    if not (root / "original").exists():
        repo.mkdir(mode=0o700)
        git(repo, "init", "-q", "-b", "main")
        for i, files in enumerate(snapshots):
            materialize(repo, files)
            if i == stage - 1:
                materialize(repo, visible)
            message = (
                "Yard initial release"
                if not i
                else f"Customer change {i} {TICKETS[feature][i - 1].splitlines()[0]}"
            )
            commit(repo, i, message)
        if arm != "N":
            owner = MemoryService(bind(root / "seed.cfg", root / "seed", repo, project, "dev"))
            owner.db.migrate()
            begin = time.monotonic()
            report = publish(owner, "app", "tests/public", stage)
            elapsed = round((time.monotonic() - begin) * 1000)
            index = {
                k: report[k]
                for k in (
                    "files",
                    "created",
                    "parse_omissions",
                    "symbol_omissions",
                    "facts_sha256",
                    "history_sha256",
                    "commits",
                    "skipped_changes",
                    "memory_revision",
                )
            }
            index.update(pin=owner.store.head(), ms=elapsed)
            write(root / "index.json", index)
        repo.rename(root / "original")
        write(
            root / "initial.json",
            dict(tree=tree_hash(snapshots[-1] | visible), project=project),
        )
    if json.loads((root / "initial.json").read_bytes()) != dict(
        tree=tree_hash(snapshots[-1] | visible), project=project
    ):
        raise ValueError("Seed does not match the intervention")
    shutil.copytree(root / "original", repo)
    owner = None
    index = None
    if arm != "N":
        index = json.loads((root / "index.json").read_bytes())
        shutil.copytree(root / "seed", folder / "store")
        owner = MemoryService(bind(folder / "binding", folder / "store", repo, project, "dev"))
        owner.db.migrate()
        if owner.store.head() != index["pin"] or owner.read().code.dirty:
            raise ValueError("Unexpected seed")
    return repo, visible, owner, index, round((time.monotonic() - start) * 1000)


def profile(folder, repo, slot, project, credentials, test):
    arm = slot["arm"]
    mode = "assist" if arm == "B" else "off"
    for part in ("trace", "proof", "home"):
        (folder / part).mkdir(mode=0o700)
    env = dict(
        HOME=str(folder / "home"),
        TMPDIR=str(folder / "home"),
        DSH_HOME=str(folder / "runtime"),
        PATH="/usr/local/bin:/usr/bin:/bin",
        LANG="C.UTF-8",
        OTEL_SDK_DISABLED="true",
        DO_NOT_TRACK="1",
        PYTHONDONTWRITEBYTECODE="1",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL="/dev/null",
    )
    box = os.environ.get("CAIRN_BWRAP", "/usr/bin/bwrap")
    cmd = [
        "node",
        PLUGIN / "install.mjs",
        "--cairn",
        Path(sys.executable).with_name("cairn"),
        "--preset",
        "flash",
        "--assessment",
        mode,
    ]
    synthetic = credentials is None or credentials == folder / "synthetic.yaml"
    if credentials == folder / "synthetic.yaml":
        with credentials.open("x") as handle:
            handle.write(f"version: 1\nrefs:\n  DEEPSEEK_API_KEY: {FAKE}\n")
        credentials.chmod(0o600)
    if credentials is None:
        env["DEEPSEEK_API_KEY"] = FAKE
        cmd.append("--env-only")
    tools = list(TOOLS)
    if arm != "N":
        env.update(
            CAIRN_CONFIG=str(folder / "binding"),
            CAIRN_DSN=os.environ["CAIRN_DSN"],
            CAIRN_BWRAP=box,
        )
        cmd.extend(
            [
                "--trace-dir",
                folder / "trace",
                "--minimum",
                write(folder / "minimum.json", smoke(test)),
            ]
        )
        tools.append("cairn_read")
    if arm == "B":
        cmd.extend(
            [
                "--verification-policy",
                write(folder / "policy.json", policy(project)),
                "--evidence-dir",
                folder / "proof",
                "--max-changes",
                "32",
            ]
        )
        tools.append("cairn_verify")
    subprocess.run(cmd, cwd=repo, env=env, capture_output=True, check=True, timeout=20)
    home = folder / "runtime/profiles/cairn"
    patch = home / "cordis.patch.yml"
    rows = json.loads(patch.read_bytes())
    settings = next(r["config"] for r in rows if r.get("id") == "llm-deepseek")
    settings.update(thinking="disabled", reasoningEffort="off", maxTokens=2048)
    if credentials is not None:
        # Only the official dsh credential service reads this owner-supplied file.
        next(r for r in rows if r.get("id") == "credentials")["config"] = dict(
            path=str(credentials), watch=False
        )
    plugin = home / "node_modules/cairn-dsh"
    if arm == "N":
        # Remove the project plugin before starting the host. No Cairn tools,
        # configuration, store, DSN or recall hook are present in this process.
        (entry,) = rows[-1]["insert"]
        entry.update(
            id="yard-meter", name="yard-meter", config=dict(preset="flash", assessment="off")
        )
        plugin.rename(folder / "unloaded")
        plugin = home / "node_modules/yard-meter"
        plugin.mkdir(mode=0o700)
        meta = dict(name="yard-meter", version="1.0.0", type="module", private=True)
    else:
        meta = json.loads((plugin / "package.json").read_bytes())
    patch.write_text(encode(rows))
    meta.update(exports="./adapter.mjs")
    (plugin / "package.json").write_text(encode(meta))
    shutil.copyfile(HERE / "adapter.mjs", plugin / "adapter.mjs")
    return env, dict(
        mode=mode,
        synthetic=synthetic,
        arm=arm,
        stage=slot["stage"],
        tools=tools,
        test=sha(test),
        repo=str(repo),
        bwrap=box,
        python=sys.executable,
        checker=str(HERE / "minimum.py"),
        events=str(folder / "events.jsonl"),
        meter=str(folder / "meter.jsonl"),
        prompt=prompt(slot["feature"], slot["stage"]),
    )


def collect(repo, visible, initial, stage):
    files = {}
    for path in repo.rglob("*"):
        name = path.relative_to(repo).as_posix()
        if name.startswith(".git/") or name == ".cairn/project.yaml":
            continue
        if path.is_symlink():
            raise RuntimeError("Symlink outside release policy")
        if path.is_dir():
            continue
        if not path.is_file() or path.stat().st_mode & 0o111 or path.stat().st_size > 32768:
            raise RuntimeError("File outside release policy")
        files[name] = path.read_bytes()
    for key, value in visible.items():
        if files.pop(key, None) != value:
            raise RuntimeError("Changed the protected fixtures")
    if not scope(initial, files, stage):
        raise RuntimeError("Changed a protected path")
    return files


def prepare(root, folder, slot, snapshots, project, dsh, credentials=None):
    if not re.fullmatch(r"yard[a-z0-9-]+", project):
        raise ValueError("Synthetic projects only")
    package = json.loads((dsh.resolve().parents[1] / "package.json").read_bytes())
    if not dsh.is_absolute() or (package["name"], package["version"]) != (
        "@deepseek-ai/dsh",
        HOST_VERSION,
    ):
        raise ValueError("Unapproved host")
    folder.mkdir(mode=0o700)
    repo, visible, owner, index, setup_ms = setup(root, folder, slot, snapshots, project)
    prior = snapshots[-1]
    if collect(repo, visible, prior, slot["stage"]) != prior:
        raise RuntimeError("Unexpected material")
    env, spec = profile(folder, repo, slot, project, credentials, visible[PUBLIC])
    spec.update(paths=sorted(prior | visible))
    return repo, visible, owner, index, setup_ms, env, spec


def launch(prepared, folder, dsh, prior, lease, *, port=None, frozen=None):
    repo, visible, owner, index, setup_ms, env, spec = prepared
    permit = json.loads(lease.read_bytes())
    mode = "official" if port is None else "loopback"
    if (
        not permit["open"]
        or permit["transport"] != mode
        or (port is None and (not frozen or "DEEPSEEK_API_KEY" in env or spec["synthetic"]))
        or (port is not None and (frozen or not spec["synthetic"]))
    ):
        raise PermissionError("Transport not authorized")
    spec.update(
        slot=permit["slot"],
        contract=permit["contract"],
        lease=str(lease),
        transport=mode,
        port=port,
        frozen=frozen,
    )
    env.update(YARD_SPEC=str(write(folder / "launch.json", spec)))
    cmd = [
        "node",
        "--import=" + (HERE / "meter.mjs").as_uri(),
        dsh,
        "--profile",
        "cairn",
        "--permission-mode",
        "workspace-write",
        "--approval-policy",
        "never",
        "-",
    ]
    start = time.monotonic()
    timed_out = False
    process = subprocess.Popen(
        cmd,
        cwd=repo,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        out, err = process.communicate(spec["prompt"].encode(), timeout=SECONDS)
    except BaseException as exc:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
        out, err = process.communicate(timeout=5)
        if not isinstance(exc, subprocess.TimeoutExpired):
            raise
        timed_out = True
    elapsed = round((time.monotonic() - start) * 1000)
    events = read_events(folder / "events.jsonl")
    meter = read_events(folder / "meter.jsonl")
    if port and (process.returncode or not out.strip()):
        print("Loopback error", err[-1500:].decode(errors="replace"), events[-1:], flush=True)
    traces = [r for p in (folder / "trace").glob("cairn-*.jsonl") for r in read_events(p)]
    assessed = [
        r for p in (folder / "trace").glob("assessment-*.jsonl") for r in read_events(p)
    ]
    reviews = [r for p in (folder / "proof").glob("review-*.jsonl") for r in read_events(p)]
    recall = next((r for r in traces if r["event"] == "recall"), {})
    if owner is not None:
        if owner.store.head() != index["pin"] or (
            recall
            and (
                recall.get("revision") != index["pin"] or recall.get("ranking") != "LOCAL_BM25"
            )
        ):
            raise RuntimeError("Unexpected memory")
    if (spec["arm"] == "N" and traces) or (spec["arm"] != "B" and (assessed or reviews)):
        raise RuntimeError("Intervention mismatch")
    seed = repo.parent / "original"
    if git(repo, "rev-parse", "HEAD") != git(seed, "rev-parse", "HEAD") or (
        owner is not None
        and (repo / ".cairn/project.yaml").read_bytes()
        != (seed / ".cairn/project.yaml").read_bytes()
    ):
        raise RuntimeError("Changed history or project")
    after = collect(repo, visible, prior, spec["stage"])
    repo.rename(folder / "result")
    return after, dict(
        code=process.returncode,
        timeout=timed_out,
        output=bool(out.strip()),
        answer_sha256=sha(out),
        elapsed_ms=elapsed,
        setup_ms=setup_ms,
        events=events,
        meter=meter,
        index=index,
        recall=bool(recall),
        exposure={
            "items": len(recall.get("items", [])),
            "partial": recall.get("partial", False),
            "degraded": recall.get("degraded", False),
            "cited": sum(len(r.get("cited", [])) for r in traces if r["event"] == "assistant"),
            "bridge_ms": sum(r["elapsed_ms"] for r in assessed if r["event"] == "bridge"),
            "verdicts": [r.get("disposition") for r in reviews if r["event"] == "delivery"],
        },
        assessments=len(assessed),
        reviews=len(reviews),
    )
