"""Host-only fixed probe adapters for reviewed Python projects on Linux."""

import os
import re
import signal
import subprocess
import sys
import sysconfig
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, Literal

from pydantic import TypeAdapter

from .checks import TestLocator
from .claim_fixtures import fixture
from .claims import (
    MAX_IPC,
    Batch,
    ClaimCheckPlan,
    Group,
    PlanInput,
    PolicyManifest,
    ProbeAttempt,
    inside,
)
from .errors import require
from .git import git
from .safety import MAX_FILE, canonical, digest, relative, safe_path, scan, sha

WORKER = Path(__file__).with_name("_probe_worker.py").resolve()
RUNTIME = Path(sys.base_prefix).resolve()
PACKAGES = Path(sysconfig.get_path("purelib")).resolve()
MAX_WORKSPACE = 8 * 1024 * 1024
BATCH: TypeAdapter[Batch] = TypeAdapter(Batch)
PROTOCOL = "2026-07-28"


def sandbox(repo: Path) -> Path:
    executable = Path(os.environ.get("CAIRN_BWRAP", "/usr/bin/bwrap"))
    require(
        executable.is_absolute()
        and safe_path(executable) == executable
        and not executable.is_relative_to(repo)
        and executable.is_file()
        and executable.stat().st_uid in {os.getuid(), 0}
        and not executable.stat().st_mode & 0o022
        and os.access(executable, os.X_OK)
    )
    for parent in executable.parents:
        mode = parent.stat().st_mode
        require(not (mode & 0o022) or mode & 0o1000)
    return executable


def _small_hash(path: Path) -> str:
    require(path.is_file() and path.stat().st_size <= 64 * 1024 * 1024)
    return sha(path.read_bytes())


def runtime_identity(repo: Path, policy: PolicyManifest) -> str:
    versions = {
        path.parent.name: _small_hash(path)
        for path in sorted(PACKAGES.glob("*.dist-info/RECORD"))
    }
    environment = {
        name: _small_hash(safe_path(repo / name))
        for name in ("uv.lock", "pyproject.toml", "requirements.txt", "pytest.ini")
        if (repo / name).exists()
    }
    return digest(
        [
            "isolated-python-v1",
            sys.version,
            str(RUNTIME),
            str(PACKAGES),
            PROTOCOL,
            _small_hash(Path(sys.executable)),
            _small_hash(WORKER),
            versions,
            environment,
            _small_hash(sandbox(repo)) if policy.execution_mode == "isolated" else None,
        ]
    )


def sources(repo: Path, roots: tuple[str, ...]) -> dict[str, bytes]:
    return collect_python(repo, roots, 512, MAX_WORKSPACE)


def collect_python(
    repo: Path, roots: tuple[str, ...], max_files: int, max_bytes: int
) -> dict[str, bytes]:
    # Never mount the working directory, .git, user home, config or a writable venv.
    entries = git(
        repo, "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", *roots
    )
    files: dict[str, bytes] = {}
    total = 0
    for raw in entries.split(b"\0"):
        if not raw.endswith(b".py"):
            continue
        name = relative(raw.decode())
        require(inside(name, roots) and not any(p.startswith(".") for p in Path(name).parts))
        path = safe_path(repo / name)
        if not path.exists():  # deleted in the current worktree
            continue
        require(path.is_file() and path.stat().st_size <= MAX_FILE)
        with path.open("rb") as f:
            data = f.read(MAX_FILE + 1)
        total += len(data)
        require(total <= max_bytes and len(files) < max_files)
        scan(data)
        files[name] = data
    require(files)
    return files


def selectors(
    group: Group, request: PlanInput, policy: PolicyManifest
) -> dict[TestLocator, set[str]]:
    targets = {t.key: t for t in request.minimum}
    selected: dict[TestLocator, set[str]] = {}
    seen: set[str] = set()
    require(set(group.minimum_keys) <= targets.keys())
    for key in group.minimum_keys:
        target = targets[key]
        loc = target.test
        require(
            loc.runner == "pytest"
            and inside(loc.path, policy.test_roots)
            and loc.path.endswith(".py")
            and not loc.path.startswith(("-", "@"))
            and re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", loc.symbol)
            and target.expected_cases
        )
        cases = set(target.expected_cases)
        if loc in selected:
            require(cases == selected[loc])
        else:
            require(not cases & seen)
            selected[loc] = cases
            seen.update(cases)
    require(0 < len(seen) <= 512)
    return selected


def prepare(
    group: Group, request: PlanInput, policy: PolicyManifest, files: dict[str, bytes]
) -> dict[str, Any]:
    job: dict[str, Any] = {"adapter": group.adapter}
    if group.adapter == "pytest_minimum":
        locations = selectors(group, request, policy)
        for loc in locations:
            require(loc.path in files and sha(files[loc.path]) == loc.content_sha256)
        job["selectors"] = [
            loc.path + "::" + loc.symbol.replace(".", "::") for loc in locations
        ]
    else:
        require("src/cairn/__init__.py" in files)
        if group.adapter == "request_fixture":
            require("src/cairn/changes.py" in files)
            job["cases"] = {key: fixture(key) for key in group.fixture_ids}
        else:
            require("src/cairn/server.py" in files)
    require(len(canonical(job)) <= MAX_IPC)
    return job


def sandbox_prefix(box: Path) -> list[str]:
    require(sys.platform == "linux" and sys.version_info[:2] == (3, 11))
    binary = Path(sys.executable).resolve()
    lib = RUNTIME / "lib"
    return [
        str(box),
        "--unshare-all",
        "--unshare-user",
        "--new-session",
        "--die-with-parent",
        "--cap-drop",
        "ALL",
        "--disable-userns",
        "--clearenv",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD",
        "1",
        "--setenv",
        "CAIRN_ATLAS_WORKER_REUSE",
        "0",
        "--ro-bind",
        "/usr/lib",
        "/usr/lib",
        "--symlink",
        "usr/lib",
        "/lib",
        "--ro-bind-try",
        "/usr/lib64",
        "/usr/lib64",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--ro-bind",
        str(binary),
        "/runtime/bin/python3.11",
        "--ro-bind",
        str(lib),
        "/runtime/lib",
    ]


def _command(box: Path, workspace: Path) -> list[str]:
    args = [
        *sandbox_prefix(box),
        "--ro-bind",
        str(PACKAGES),
        "/packages",
        "--ro-bind",
        str(WORKER),
        "/worker.py",
        "--ro-bind",
        str(workspace),
        "/workspace",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--size",
        "67108864",
        "--tmpfs",
        "/tmp",
        "--chdir",
        "/workspace",
    ]
    if (PACKAGES / "cairn").is_dir():
        args += ["--tmpfs", "/packages/cairn", "--remount-ro", "/packages/cairn"]
    return [*args, "--remount-ro", "/", "/runtime/bin/python3.11", "-ISB", "/worker.py"]


def isolated(
    box: Path,
    files: dict[str, bytes],
    job: dict[str, Any],
    deadline: float,
) -> Batch | None:
    """Launch one fixed worker. No project-selected binary, argument list or inherited environment."""
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="cairn-copy-") as tree:
        root = Path(tree)
        for name, data in files.items():
            target = root / relative(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        args = _command(box, root)
        if time.monotonic() >= deadline:
            raise TimeoutError
        with tempfile.TemporaryFile(dir="/tmp") as output:
            child = subprocess.Popen(
                args,
                stdin=subprocess.PIPE,
                stdout=output,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                cwd="/tmp",
                env={},
                close_fds=True,
            )
            try:
                child.communicate(canonical(job), timeout=max(0, deadline - time.monotonic()))
            except BaseException as exc:
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=2)
                if isinstance(exc, subprocess.TimeoutExpired):
                    raise TimeoutError from None
                raise
            if child.returncode:
                return None
            output.seek(0)
            raw = output.read(MAX_IPC + 1)
            if len(raw) > MAX_IPC:
                return None
            scan(raw)
            result = BATCH.validate_json(raw)
            require(result.adapter == job["adapter"])
            return result


def execute_approved(
    repo: Path,
    policy: PolicyManifest,
    request: PlanInput,
    plan: ClaimCheckPlan,
    group_id: str,
    attempt_id: str,
    ordinal: int,
    remaining_ms: int,
) -> ProbeAttempt:
    require(
        group_id in plan.groups and policy.execution_mode == "isolated" and 1 <= ordinal <= 2
    )
    group = next(g for g in policy.probe_groups if g.id == group_id)
    limit = 30000 if group.adapter == "pytest_minimum" else 3000
    require(0 < remaining_ms <= limit)
    start = time.monotonic()
    roots = policy.roots + (policy.test_roots if group.adapter == "pytest_minimum" else ())
    files = sources(repo, roots)
    job = prepare(group, request, policy, files)
    input_id = digest([job, {key: sha(value) for key, value in files.items()}])
    outcome: Literal["OBSERVED", "TIMEOUT", "INCOMPLETE"] = "INCOMPLETE"
    result = None
    try:
        result = isolated(sandbox(repo), files, job, start + remaining_ms / 1000)
        if result is not None:
            outcome = "OBSERVED"
    except TimeoutError:
        outcome = "TIMEOUT"
    elapsed = int((time.monotonic() - start) * 1000 + 0.999)
    require(sources(repo, roots) == files, "REVISION_CONFLICT")
    return ProbeAttempt(
        plan_id=plan.plan_id,
        pin_id=plan.pin.pin_id,
        group_id=group.id,
        attempt_id=attempt_id,
        ordinal=ordinal,
        outcome=outcome,
        result=result,
        input_digest=input_id,
        runtime_digest=plan.pin.runtime_digest,
        elapsed_ms=elapsed,
    )
