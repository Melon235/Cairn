"""Create a cold profile against a fresh copy of a fixed, synthetic store and code tree."""

import json
import os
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

from .tasks import ARMS, HERE, MAX_OUTPUT, SESSION_SECONDS, encode, sha

PLUGIN = HERE.parents[3] / "integrations/dsh"
FAKE = "synthetic-loopback-only"


def write(path, value):
    with path.open("x") as f:
        f.write(encode(value))
    path.chmod(0o600)
    return path


def seed(root, task):
    repo = root / "work"
    repo.mkdir(mode=0o700)
    for path, source in task.files().items():
        dest = repo / path
        dest.parent.mkdir(exist_ok=True)
        dest.write_text(source)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "app", "tests")
    git(repo, "commit", "-qm", "Publish synthetic interfaces")
    owner = MemoryService(bind(root / "seed.cfg", root / "seed", repo, task.project, "dev"))
    owner.db.migrate()
    publish(owner, "app", "tests", 1)
    pin = owner.store.head()
    repo.rename(root / "original")
    return pin


def prepare(root, task, arm, pin, dsh, *, credentials=None):
    """Copy the seed back to the same absolute root as required by the workspace binding."""
    folder = root / arm
    folder.mkdir(mode=0o700)
    repo = root / "work"
    shutil.copytree(root / "original", repo)
    shutil.copytree(root / "seed", folder / "store")
    cfg = folder / "binding"
    owner = MemoryService(bind(cfg, folder / "store", repo, task.project, "dev"))
    owner.db.migrate()
    if owner.store.head() != pin or owner.read().code.dirty:
        raise RuntimeError("Wrong memory or working copy")
    for d in ["trace", "home", "proof"]:
        (folder / d).mkdir(mode=0o700)
    bwrap = os.environ.get("CAIRN_BWRAP", "/usr/bin/bwrap")
    env = dict(
        HOME=str(folder / "home"),
        TMPDIR=str(folder / "home"),
        DSH_HOME=str(folder / "runtime"),
        PATH="/usr/local/bin:/usr/bin:/bin",
        LANG="C.UTF-8",
        CAIRN_CONFIG=str(cfg),
        CAIRN_DSN=os.environ["CAIRN_DSN"],
        OTEL_SDK_DISABLED="true",
        DO_NOT_TRACK="1",
        PYTHONDONTWRITEBYTECODE="1",
        CAIRN_BWRAP=bwrap,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL="/dev/null",
    )
    executable = Path(sys.executable).with_name("cairn")
    cmd = [
        "node",
        PLUGIN / "install.mjs",
        "--cairn",
        executable,
        "--preset",
        "flash",
        "--assessment",
        ARMS[arm],
        "--trace-dir",
        folder / "trace",
    ]
    if credentials is None:
        cmd.append("--env-only")
        env["DEEPSEEK_API_KEY"] = FAKE
    if arm == "A":
        cmd.extend(
            [
                "--verification-policy",
                write(folder / "policy.json", task.policy()),
                "--evidence-dir",
                folder / "proof",
            ]
        )
    minimum = task.minimum()
    if minimum:
        cmd.extend(["--minimum", write(folder / "minimum.json", minimum)])
    package = json.loads((dsh.resolve().parents[1] / "package.json").read_bytes())
    if not dsh.is_absolute() or (package["name"], package["version"]) != (
        "@deepseek-ai/dsh",
        "0.2.2-rc.1",
    ):
        raise RuntimeError("Unexpected host")
    subprocess.run(cmd, cwd=repo, env=env, capture_output=True, check=True, timeout=15)
    profile = folder / "runtime/profiles/cairn"
    patch = profile / "cordis.patch.yml"
    rows = json.loads(patch.read_bytes())
    connection = next(r["config"] for r in rows if r.get("id") == "llm-deepseek")
    connection.update(thinking="disabled", reasoningEffort="off", maxTokens=MAX_OUTPUT)
    if credentials is not None:
        # Only dsh resolves the existing credential. Do not copy, print or parse its content.
        next(r for r in rows if r.get("id") == "credentials")["config"] = dict(
            path=str(credentials), watch=False
        )
    patch.write_text(encode(rows))
    plugin = profile / "node_modules/cairn-dsh"
    meta = plugin / "package.json"
    module = json.loads(meta.read_bytes())
    module.update(exports="./adapter.mjs")
    shutil.copyfile(HERE / "adapter.mjs", plugin / "adapter.mjs")
    meta.write_text(encode(module))
    tools = ["read", "cairn_read"]
    if arm == "A":
        tools.append("cairn_verify")
    if minimum:
        tools.append("run_checks")
    if task.case.fix:
        tools.append("edit")
    spec = dict(
        mode=ARMS[arm],
        synthetic=credentials is None or credentials == root / "synthetic.yaml",
        entry=task.case.path,
        repo=str(repo),
        taskStart=task.prompt().splitlines()[0],
        events=str(folder / "events.jsonl"),
        minimum=minimum[0] if minimum else None,
        initial=task.case.source(),
        python=sys.executable,
        bwrap=bwrap,
        tools=tools,
        checker=str(HERE / "check_minimum.py"),
    )
    return owner, folder, env, spec


def read_events(path):
    return (
        [json.loads(line) for line in path.read_bytes().splitlines()] if path.exists() else []
    )


def launch(owner, folder, env, spec, dsh, task, *, port=None, lease=None):
    """Only one instance per profile; a live launch requires a separate durable reservation."""
    if lease is None and port is not None and spec["synthetic"]:
        spec.update(transport="script", port=port)
    elif (
        lease is not None
        and port is None
        and not spec["synthetic"]
        and "DEEPSEEK_API_KEY" not in env
    ):
        spec.update(transport="official", slot=lease.stem, lease=str(lease))
    else:
        raise RuntimeError("No admissible transport")
    env.update(CAIRN_SYNTHETIC_SPEC=str(write(folder / "launch.json", spec)))
    cmd = [
        "node",
        "--import=" + (HERE / "transport.mjs").as_uri(),
        dsh,
        "--profile",
        "cairn",
        "--permission-mode",
        "workspace-write",
        "--approval-policy",
        "never",
        "-",
    ]
    cwd = owner.bound.repo
    pin = owner.store.head()
    start = time.monotonic()
    timed_out = False
    child = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        start_new_session=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        out, err = child.communicate(task.prompt().encode(), timeout=SESSION_SECONDS)
    except BaseException as exc:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGKILL)
        out, err = child.communicate(timeout=5)
        if not isinstance(exc, subprocess.TimeoutExpired):
            raise
        timed_out = True
    elapsed = round((time.monotonic() - start) * 1000)
    events = read_events(folder / "events.jsonl")
    traces = [r for p in (folder / "trace").glob("cairn-*.jsonl") for r in read_events(p)]
    evidence = [r for p in (folder / "proof").glob("review-*.jsonl") for r in read_events(p)]
    if lease is None and (child.returncode or not out.strip()):
        print("Offline only", err[-1350:].decode(errors="replace"), events[-1:] or "no events")
    if owner.store.head() != pin:
        raise RuntimeError("Unexpected change to memory")
    files = {
        str(f.relative_to(cwd)): f.read_bytes()
        for f in cwd.rglob("*")
        if ".git" not in f.relative_to(cwd).parts and f.is_file()
    }
    original = {k: v.encode() for k, v in task.files().items()}
    original[".cairn/project.yaml"] = (
        folder.parent / "original/.cairn/project.yaml"
    ).read_bytes()
    allowed = {task.case.path} if task.case.fix else set()
    if (
        files.keys() != original.keys()
        or any(files[k] != v for k, v in original.items() if k not in allowed)
        or any(f.is_symlink() for f in cwd.rglob("*"))
        or git(cwd, "rev-parse", "HEAD") != git(folder.parent / "original", "rev-parse", "HEAD")
    ):
        raise RuntimeError("Unexpected change outside approved scope")
    body = files[task.case.path]
    recall = next((r for r in traces if r["event"] == "recall"), {})
    if recall and (recall.get("revision") != pin or recall.get("ranking") != "LOCAL_BM25"):
        raise RuntimeError("Unapproved memory view")
    cwd.rename(folder / "result")
    return dict(
        answer=out.decode(errors="replace").strip(),
        code=child.returncode,
        timeout=timed_out,
        elapsed=elapsed,
        events=events,
        evidence=evidence,
        source=body,
        recalled=bool(recall),
        overflow=b"MANDATORY_CONTEXT_OVERFLOW" in err,
        memory=sha(pin),
        head=recall.get("head"),
    )
