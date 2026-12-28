"""A distinct mount, process and network namespace for each installation and build."""

import configparser
import io
import re
import select
import subprocess
import sys
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path

from . import libraries
from .core import HERE, decode, exact, file, need, put, raw, sha

INPUT = Path("/library")
TOOLS = Path("/builders")
RUNTIME = Path(sys.base_prefix)
UV = Path("/workspace/.cairn-p1/home/.cache/cairn-codex/uv-0.12.8/bin/uv")


def assemble(target, blobs):
    target.mkdir(mode=0o700)
    for filename, content in blobs.items():
        path = target / filename
        need(path.resolve() == path and path.is_relative_to(target))
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        put(path, content)
    return target


def toolkit(include_tests=False):
    required = libraries.TOOLS | (libraries.TEST_TOOLS if include_tests else {})
    result = {name: file(TOOLS / name) for name in required}
    exact({k: sha(data) for k, data in result.items()}, required)
    return result


def command(role, args, mounts):
    expected = {
        "upstream": {"/tests", "/wheels"},
        "build": {"/source", "/out", "/wheels"},
        "invoke": {"/wheels", "/app", "/data"},
    }
    need(set(mounts) == expected[role], "MOUNTS")
    cmd = [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--new-session",
        "--die-with-parent",
        "--cap-drop",
        "ALL",
    ]
    for path in ("/usr", "/etc/passwd", "/etc/group"):
        cmd.extend(["--ro-bind", path, path])
    cmd.extend(
        [
            "--symlink",
            "usr/bin",
            "/bin",
            "--symlink",
            "usr/lib",
            "/lib",
            "--symlink",
            "usr/lib64",
            "/lib64",
            "--tmpfs",
            "/usr/local/bin",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--size",
            "536870912",
            "--tmpfs",
            "/tmp",
            "--ro-bind",
            RUNTIME,
            "/runtime",
            "--ro-bind",
            UV,
            "/uv",
            "--ro-bind",
            HERE / "guest.py",
            "/job.py",
        ]
    )
    for dest, path in mounts.items():
        need(
            path.resolve(strict=True) == path and path.is_dir() and path.is_relative_to("/tmp")
        )
        cmd.extend(["--bind" if dest in ("/out", "/data") else "--ro-bind", path, dest])
    return [
        *cmd,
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
        "--",
        "/runtime/bin/python3.11",
        "-ISB",
        "/job.py",
        role,
        *args,
    ]


def single(role, args, mounts):
    result = subprocess.run(
        command(role, args, mounts),
        env={},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=360,
    )
    if result.returncode:
        print(
            "STAGE",
            role,
            result.returncode,
            [n.decode() for n in re.findall(rb'File "/job.py", line (\d+)', result.stderr)],
            flush=True,
        )
        for code in re.findall(rb"^OP [a-z0-9_-]{1,20} [-0-9]+ [A-Z_]+$", result.stderr, re.M):
            print(code.decode(), flush=True)
    need(result.returncode == 0 and len(result.stdout) < 1024, "BUILD_CHILD")
    return decode(result.stdout)


def upstream():
    results = {}
    for pkg in libraries.LIBRARIES:
        wheel, tests, count = libraries.contents(INPUT, pkg)
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            root = Path(tmp)
            result = single(
                "upstream",
                libraries.UPSTREAM[pkg],
                {
                    "/tests": assemble(root / "tests", tests),
                    "/wheels": assemble(root / "env", toolkit(True) | wheel),
                },
            )
        stats = result["stats"]
        print("UPSTREAM", pkg, count, result["exit"], stats, flush=True)
        need(
            result["exit"] == 0 and set(stats) == {"passed"} and stats["passed"] > 0, "UPSTREAM"
        )
        results[pkg] = {"passed": stats["passed"], "modules": count}
    return results


def check_wheel(blob, name, version, body):
    metadata = f"cairn_lab_{name}-{version}.dist-info"
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        members = libraries.record(z, metadata)
        need(
            members
            == {name + ".py"}
            | {
                metadata + "/" + f
                for f in ("METADATA", "RECORD", "WHEEL", "top_level.txt", "entry_points.txt")
            },
            "MEMBERS",
        )
        need(z.read(name + ".py") == body, "PACKAGE_CODE")
        conf = configparser.ConfigParser(interpolation=None)
        conf.optionxform = str
        conf.read_string(z.read(metadata + "/entry_points.txt").decode())
        need(
            conf.sections() == ["console_scripts"]
            and dict(conf["console_scripts"]) == {name: name + ":main"},
            "ENTRY",
        )
    return sha(blob)


def build(root, name, version, manifest, source):
    root.mkdir(mode=0o700)
    out = assemble(root / "out", {})
    files = {"pyproject.toml": manifest, name + ".py": source}
    exact(
        single(
            "build",
            [],
            {
                "/source": assemble(root / "src", files),
                "/wheels": assemble(root / "wheels", toolkit()),
                "/out": out,
            },
        ),
        {"built": True},
    )
    (wheel,) = out.iterdir()
    need(wheel.name == f"cairn_lab_{name}-{version}-py3-none-any.whl", "FILENAME")
    digest = check_wheel(file(wheel), name, version, source)
    return out, digest


def read(pipe, timeout=20):
    need(select.select([pipe], [], [], timeout)[0], "NO_RESPONSE")
    row = pipe.readline(65536)
    need(row and row.endswith(b"\n"), "NO_REPLY")
    return decode(row)


@contextmanager
def installed(root, dependency, app, step, wheel, source):
    wheels = libraries.contents(INPUT, dependency)[0] if dependency else {}
    folder = assemble(Path(tempfile.mkdtemp(dir=root)) / f"dependencies-{step}", wheels)
    state = root / "state"
    state.mkdir(mode=0o700, exist_ok=True)
    mounts = {"/wheels": folder, "/app": wheel, "/data": state}
    cmd = command("invoke", [app, f"1.{step}.0"], mounts)
    with subprocess.Popen(
        cmd, env={}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ) as child:
        try:
            exact(read(child.stdout, 90), {"installed": sha(source)})

            def call(lane, request):
                child.stdin.write(raw({"lane": lane, "request": request}) + b"\n")
                child.stdin.flush()
                result = read(child.stdout)
                need(
                    set(result) == {"exit", "output", "unchanged"}
                    and type(result["exit"]) is int
                    and type(result["unchanged"]) is bool
                )
                return result["exit"], decode(result["output"].encode()), result["unchanged"]

            yield call
            child.stdin.close()
            need(child.wait(timeout=20) == 0 and not child.stdout.read(1), "INSTALL_EXIT")
        finally:
            if child.poll() is None:
                child.kill()
