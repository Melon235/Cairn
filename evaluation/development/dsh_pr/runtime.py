"""Shared isolation and provenance checks for the Django replay."""

import hashlib
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

G = Path(__file__).resolve().parent
ROOT = G.parents[2]
W = Path(os.environ["W"]).resolve()
R = Path(os.environ["R"]).resolve()
J = ROOT / "integrations/dsh"


def read(path):
    return json.loads(path.read_bytes())


def write(path, data):
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def sha(body):
    return hashlib.sha256(body).hexdigest()


def git(repo, *args, stdin=None):
    return subprocess.check_output(
        [
            "git",
            "-C",
            repo,
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "protocol.allow=never",
            *args,
        ],
        input=stdin,
        env={
            "HOME": str(W / "empty"),
            "PATH": "/usr/bin:/bin",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_OPTIONAL_LOCKS": "0",
        },
    )


def source(q):
    root = W / "cases" / str(int(q))
    a = root / "base"
    o = read(root / "origin.json")
    assert git(a, "rev-parse", "HEAD").decode().strip() == o["start"]
    assert not git(a, "status", "--porcelain", "-uno")
    assert (
        git(R, "rev-parse", o["merged"] + "~" + str(o["commits"])).decode().strip()
        == o["start"]
    )
    return a, o


def copy_base(q, dest, history=False):
    a, o = source(q)
    ignore = (".cairn",) if history else (".cairn", ".git")
    shutil.copytree(a, dest, symlinks=True, ignore=lambda p, _: ignore if Path(p) == a else ())
    if history:
        objects = git(
            dest, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)"
        ).splitlines()
        assert sha(b"\n".join(sorted(objects))) == o["reachable_sha256"]
        assert not git(dest, "status", "--porcelain")
    return o


def tree(path):
    """Content hashes, including additions/removals. Never follow a submitted symlink."""
    if path.is_symlink() or not path.is_dir():
        raise ValueError("Invalid snapshot root")
    files = {}
    for base, dirs, names in os.walk(path, followlinks=False):
        if Path(base) == path and ".git" in dirs:
            dirs.remove(".git")
        for name in names + [n for n in dirs if (Path(base) / n).is_symlink()]:
            p = Path(base) / name
            key = p.relative_to(path).as_posix()
            mode = p.lstat().st_mode
            if stat.S_ISLNK(mode):
                files[key] = "link:" + os.readlink(p)
            else:
                if not stat.S_ISREG(mode) or p.stat().st_size > 32_000_000:
                    raise ValueError("Unexpected file")
                files[key] = str(mode & 0o111) + ":" + sha(p.read_bytes())
    return files


def stamp(files):
    return sha(json.dumps(files, sort_keys=True).encode())


def docker(repo, mounts=(), writable=False, name=None):
    image = (W / "inspect/image").read_text().strip()
    assert image.startswith("sha256:") and len(image) == 71
    argv = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--pull",
        "never",
        "--network",
        "none",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--read-only",
        "--memory",
        "2200m",
        "--pids-limit",
        "320",
        "--cpus",
        "2",
        "--tmpfs",
        "/tmp:rw,exec,size=650m,mode=1777",
        "-v",
        f"{repo}:/work:" + ("rw" if writable else "ro"),
        "-v",
        f"{W / 'deps'}:/opt/deps:ro",
        "-w",
        "/work",
        "-e",
        "PYTHONPATH=/work:/opt/deps",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        "-e",
        "HOME=/tmp/home",
        "-e",
        "GIT_OPTIONAL_LOCKS=0",
    ]
    if name:
        argv += ["--name", name, "--label", "cairn-session=" + name]
    for host, remote in mounts:
        assert host.exists()
        argv += ["-v", f"{host}:{remote}:ro"]
    return [*argv, image]


def stop(name):
    got = subprocess.run(
        ["docker", "inspect", "--format", '{{index .Config.Labels "cairn-session"}}', name],
        capture_output=True,
    )
    if got.returncode == 0 and got.stdout.decode().strip() == name:
        subprocess.run(
            ["docker", "stop", "-t", "4", name], stdout=subprocess.DEVNULL, timeout=40
        )


def command(repo, channel, assisted, name):
    deps = Path(os.environ["D"]).resolve()
    assert read(deps / "@deepseek-ai/dsh/package.json")["version"] == "0.2.2-rc.1"
    mounts = [
        (channel, "/channel"),
        (repo / ".git", "/work/.git"),
        (Path("/usr/bin/node"), "/usr/local/bin/node"),
        (Path(shutil.which("rg")).resolve(), "/usr/local/bin/rg"),
        (deps, "/opt/node_modules"),
        (G / "container.py", "/lab/check"),
        (G / "container.py", "/lab/cairn"),
        (G / "container.py", "/lab/entry.py"),
    ]
    if assisted:
        mounts += [
            (J / f, "/plugin/" + f) for f in ("index.mjs", "install.mjs", "package.json")
        ]
    return [*docker(repo, mounts, True, name), "python", "-I", "/lab/entry.py"]
