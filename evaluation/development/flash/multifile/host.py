"""Create a cold profile against a fresh copy of a fixed, synthetic store and code tree."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time

from cairn.binding import bind
from cairn.git import git
from cairn.service import MemoryService

from ..pilot.host import FAKE, read_events, write
from ..pilot.tasks import MAX_OUTPUT, SESSION_SECONDS, encode, sha
from ..versions import materialize
from .checker import fileset
from .tasks import HERE, VERSIONS


def versions(root):
    builds = {}
    for commit in sorted(set(VERSIONS.values())):
        path = root / commit[:8]
        path.mkdir(mode=0o700)
        builds[commit] = materialize(path, commit)
    return builds


def prepare(root, task, arm, pin, dsh, builds, *, credentials=None, retry=False):
    """No profiles, results or working copies flow between arms."""
    plugin_source, executable = builds[VERSIONS[arm]]
    mode = "off" if arm == "G" else "assist"
    folder = root / (arm + ("-retry" if retry else ""))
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
    cmd = [
        "node",
        plugin_source / "install.mjs",
        "--cairn",
        executable,
        "--preset",
        "flash",
        "--assessment",
        mode,
        "--trace-dir",
        folder / "trace",
    ]
    if credentials is None:
        cmd.append("--env-only")
        env["DEEPSEEK_API_KEY"] = FAKE
    if arm != "G":
        cmd.extend(
            [
                "--verification-policy",
                write(folder / "policy.json", task.policy(arm)),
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
    tools = ["read", "cairn_read", "run_checks"]
    if arm != "G":
        tools.append("cairn_verify")
    if task.case.fix:
        tools.append("edit")
    spec = dict(
        mode=mode,
        synthetic=credentials is None or credentials == root / "synthetic.yaml",
        files=task.case.files(),
        editable=task.case.helpers if task.case.fix else (),
        repo=str(repo),
        taskStart=task.prompt().splitlines()[0],
        events=str(folder / "events.jsonl"),
        minimum=minimum[0],
        python=sys.executable,
        bwrap=bwrap,
        tools=tools,
        checker=str(HERE / "checker.py"),
    )
    return owner, folder, env, spec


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
    allowed = set(spec["editable"])
    if (
        files.keys() != original.keys()
        or any(files[k] != v for k, v in original.items() if k not in allowed)
        or any(f.is_symlink() for f in cwd.rglob("*"))
        or git(cwd, "rev-parse", "HEAD") != git(folder.parent / "original", "rev-parse", "HEAD")
    ):
        raise RuntimeError("Unexpected change outside approved scope")
    changes = {p: files[p].decode() for p in sorted(allowed) if files[p] != original[p]}
    fileset(task.case.files(), changes, allowed)
    calls = [r for p in (folder / "trace").glob("assessment-*.jsonl") for r in read_events(p)]
    drafts = [r["value"] for r in events if r["type"] == "draft"]
    if any(r["type"] == "request" and r["kind"] != "main" for r in events):
        raise RuntimeError("Unscheduled compaction")
    if len(drafts) > 1:
        raise RuntimeError("Multiple terminal answers")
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
        changes=changes,
        draft=drafts[-1] if drafts else "",
        calls=calls,
        recalled=bool(recall),
        overflow=b"MANDATORY_CONTEXT_OVERFLOW" in err,
        memory=sha(pin),
        head=recall.get("head"),
    )
