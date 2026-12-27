"""Prepare separate upstream build and test roots. Never import an upstream project here."""

import json
import re
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

from cloud.codex.p20.selection import LABEL, PATCH, digest, require

from .acquire import BASE, HERE, LOCK, RUNTIME, checksum
from .packet import encode, relative, save

PRIOR = HERE.parents[1] / "p17/tasks/guest.py"
ROOT_FILES = frozenset(
    {
        "AUTHORS",
        "INSTALL",
        "LICENSE",
        "LICENSE.python",
        "MANIFEST.in",
        "README.rst",
        "setup.py",
        "setup.cfg",
        "pyproject.toml",
    }
)
EVENTS = {"PASS", "FAIL", "ERROR", "SKIP", "MISSING", "DUPLICATE", "UNEXPECTED", "DEPENDENCY"}
PHASES = {"SOURCE", "PATCH", "LABELS", "BUILD", "WHEEL", "TEST", "ISOLATION", "TIMED_OUT"}


def label(value):
    matched = LABEL.fullmatch(value)
    require(matched, "Unsupported upstream label")
    method, suite = matched.groups()
    return suite if suite.endswith("." + method) else f"{suite}.{method}"


def labels(case):
    names = [label(v) for v in case["failed"] + case["controls"]]
    require(
        case["failed"] and case["controls"] and len(set(names)) == len(names),
        "Repeated or missing test identity",
    )
    return names


def unpack(source, root):
    base = source["base"]
    path = BASE / "archives" / (base + ".tar.gz")
    require(checksum(path) == json.loads(LOCK.read_bytes())[base], "Archive drift")
    prefix = "django-" + base + "/"
    total = count = 0
    with tarfile.open(path, "r:gz") as archive:
        for item in archive:
            if item.isdir():
                continue
            require(item.name.startswith(prefix), "Unknown source root")
            name = item.name.removeprefix(prefix)
            if name not in ROOT_FILES and not name.startswith(("django/", "tests/")):
                continue
            if item.issym() or item.islnk():
                continue  # Never follow archive links.
            dest = root / relative(name)
            count += 1
            total += item.size
            require(
                item.isfile()
                and 0 <= item.size <= 8 * 1024 * 1024
                and count < 50000
                and total <= 192 * 1024 * 1024,
                "Oversized or unsafe source tree",
            )
            dest.parent.mkdir(exist_ok=True, parents=True)
            with dest.open("xb") as output:
                output.write(archive.extractfile(item).read())
    require((root / "tests/runtests.py").is_file(), "Missing upstream runner")


def snapshot(root):
    files = {}
    for p in root.rglob("*"):
        require(not p.is_symlink(), "Unexpected link")
        if not p.is_dir():
            name = relative(p.relative_to(root).as_posix()).as_posix()
            files[name] = checksum(p)
    return files


def apply(root, text, *, target=None):
    names = PATCH.findall(text)
    require(names and len(names) == len(set(names)), "Invalid patch inventory")
    for item in names:
        relative(item)
        require(
            item.startswith("tests/")
            if target is None
            else item == target and item.startswith("django/") and item.endswith(".py"),
            "Unexpected change",
        )
    before = snapshot(root)
    require(not target or target in before, "No base implementation")
    job = subprocess.run(
        [
            "/usr/local/bin/git",
            "--no-pager",
            "--no-optional-locks",
            "apply",
            "--no-index",
            "--whitespace=nowarn",
            "-",
        ],
        cwd=root,
        input=text.encode(),
        capture_output=True,
        timeout=45,
        env={
            "PATH": "/usr/bin:/bin",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CEILING_DIRECTORIES": str(root.parent),
        },
    )
    require(job.returncode == 0, "Patch failed")
    after = snapshot(root)
    changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
    require(changed == set(names) and changed <= after.keys(), "Mismatched change set")
    return after


def wheel(out, files):
    (path,) = out.iterdir()
    require(
        re.fullmatch(r"(?i)django-[a-z0-9.+]+-py3-none-any\.whl", path.name)
        and path.stat().st_size < 32 * 1024 * 1024,
        "Unexpected wheel",
    )
    result = checksum(path)
    code = {p for p in files if p.startswith("django/") and p.endswith(".py")}
    with zipfile.ZipFile(path) as package:
        names = package.namelist()
        require(len(names) == len(set(names)) < 25000, "Repeated or excessive wheel members")
        require({n for n in names if n.endswith(".py")} == code, "Incomplete build")
        size = 0
        metadata = path.name.removesuffix("-py3-none-any.whl") + ".dist-info/"
        for entry in package.infolist():
            name = entry.filename
            relative(name)
            size += entry.file_size
            require(
                stat.S_IFMT(entry.external_attr >> 16) in (0, stat.S_IFREG)
                and name.startswith(("django/", metadata))
                and entry.file_size <= 8 * 1024 * 1024
                and size < 192 * 1024 * 1024,
                "Unsafe wheel",
            )
            if name.startswith("django/"):
                require(digest(package.read(entry)) == files.get(name), "Build drift")
    return result


def launch(mode, mounts):
    require(mode in {"build", "test"}, "Invalid worker")
    args = [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--die-with-parent",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--symlink",
        "usr/bin",
        "/bin",
        "--tmpfs",
        "/usr/local/bin",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--size",
        "805306368",
        "--tmpfs",
        "/tmp",
    ]
    for path in ("/etc/passwd", "/etc/group", "/etc/hosts", "/etc/nsswitch.conf"):
        args += ["--ro-bind", path, path]
    connections = {
        "/runtime": Path(sys.executable).resolve().parents[1],
        "/uv": RUNTIME,
        "/wheels": BASE / "wheels",
        "/job.py": HERE / "guest.py",
        "/prior.py": PRIOR,
        **mounts,
    }
    for dst, src in connections.items():
        args += ["--bind" if dst == "/out" else "--ro-bind", src, dst]
    args += [
        "--remount-ro",
        "/",
        "--chdir",
        "/tmp",
        "--clearenv",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "TZ",
        "UTC",
        "--",
        "/runtime/bin/python3.11",
        "-ISB",
        "/job.py",
        mode,
    ]
    proc = subprocess.run(
        args, env={}, stdin=subprocess.DEVNULL, capture_output=True, timeout=480
    )
    if proc.returncode or len(proc.stdout) > 4096:
        # Do not export worker text, exception messages, case names or package logs.
        where = [int(v) for v in re.findall(rb'File "/job.py", line (\d+)', proc.stderr)]
        print("WORKER_STOP", mode, proc.returncode, where, flush=True)
        raise RuntimeError("Worker stopped")
    return json.loads(proc.stdout)


def exercise(root, case, fixed):
    try:
        unpack(case, root / "source")
    except Exception:
        return dict(phase="SOURCE")
    return evaluate(root, case, fixed)


def evaluate(root, case, fixed):
    stage = "PATCH"
    tree = root / "source"
    try:
        apply(tree, case["checks"])
        tests = root / "tests"
        (tree / "tests").rename(tests)
        test_sha = digest(encode(snapshot(tests)))
        files = (
            apply(tree, case["solution"], target=case["target"]) if fixed else snapshot(tree)
        )
        target = case["target"]
        stage = "LABELS"
        selected = labels(case)
        test_input = root / "input.json"
        save(test_input, encode(dict(labels=selected, target=target, sha=files[target])))
        stage = "BUILD"
        out = root / "dist"
        out.mkdir()
        require(
            launch("build", {"/source": tree, "/out": out}) == {"built": True}, "Build failed"
        )
        stage = "WHEEL"
        artifact = wheel(out, files)
        stage = "TEST"
        result = launch(
            "test",
            {
                "/artifact": out,
                "/tests": tests,
                "/spec": test_input,
                "/runner.py": HERE / "runner.py",
            },
        )
        validate(result, len(selected))
        return dict(phase="RAN", tests=test_sha, wheel=artifact, **result)
    except subprocess.TimeoutExpired:
        return dict(phase="TIMED_OUT")
    except Exception as exc:
        # Only trusted line numbers and a coarse exception category, never its message.
        tb = exc.__traceback__
        numbers = []
        while tb:
            if tb.tb_frame.f_code.co_filename == __file__:
                numbers.append(tb.tb_lineno)
            tb = tb.tb_next
        print("STOP", stage, numbers, flush=True)
        return dict(phase=stage)


def validate(result, count):
    require(
        set(result) == {"events", "exit", "extra"}
        and type(result["events"]) is list
        and len(result["events"]) == count
        and all(isinstance(event, str) and event in EVENTS for event in result["events"])
        and type(result["exit"]) is int
        and result["exit"] in (0, 1)
        and type(result["extra"]) is int
        and 0 <= result["extra"] <= 999,
        "Invalid test observations",
    )
