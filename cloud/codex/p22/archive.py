"""Read-only phase audit. Overlay committed P2.2 code in a temporary mount namespace."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from cloud.codex.p21.core import ROOT, directory, exact, need

from . import reap

BASE = Path("/workspace/cairn-progress")
HOST = Path("/workspace/.cairn-p1")
PREFIXES = ("cloud/codex/p22/", "src/cairn_continuity/")
SECOND = "62f38b25c7c8ab4096563b25e1a64f1d367daf2d"
CONFIRM = "e749429dc6c36de46e2885c3df36bad3bb31cd2a"
TABLE = {
    "a": (
        "44d53426f9e17a57eee2ea3d9afa5d3398a7ecaf",
        "lab.sh",
        "audit",
        ["A/collected", "../P21/A/seal/reader", "../P21/A/seal/tasks"],
    ),
    "b": (
        "cc2d0618d8b01607bb86527d9449bc50c9874532",
        "lab.sh",
        "session-audit",
        ["B/collected"],
    ),
    "c": (
        "e1c24364b4dd6505420ecafdc25569ea14848c28",
        "lab.sh",
        "factor-audit",
        ["C/collected"],
    ),
    "d": (
        "b841e131a416cba118d6aa46249116dc637ce641",
        "release.sh",
        "audit",
        ["C/collected", "D/graded"],
    ),
    "e": (
        "871dabf451af9acea2efe9c18b94f4a0d697d377",
        "upstream.sh",
        "audit",
        [
            "E/observed",
            "E/graded",
            "P/inputs",
            "P/archives",
            "../P20/C/wheels",
            "../P20/C/reader-wheel",
        ],
    ),
    "fa": (
        CONFIRM,
        "lab.sh",
        "confirm-audit",
        ["F/A/collected", "../P21/A/seal/reader", "../P21/A/seal/tasks"],
    ),
    "fb": (CONFIRM, "lab.sh", "confirm-session-audit", ["F/B/collected"]),
    "fc": (CONFIRM, "lab.sh", "confirm-factor-audit", ["F/C/collected"]),
    "fd": (CONFIRM, "release.sh", "confirm-audit", ["F/C/collected", "F/D/graded"]),
    "ia": (
        SECOND,
        "lab.sh",
        "current-audit",
        ["I/A/collected", "../P21/A/seal/reader", "../P21/A/seal/tasks"],
    ),
    "ib": (SECOND, "lab.sh", "current-session-audit", ["I/B/collected"]),
    "ic": (SECOND, "lab.sh", "current-factor-audit", ["I/C/collected"]),
    "id": (SECOND, "release.sh", "current-audit", ["I/C/collected", "I/D/graded"]),
    "ih": (SECOND, "lab.sh", "current-journey-audit", ["I/H/collected"]),
    "ig": (
        SECOND,
        "paired.sh",
        "current-audit",
        [
            "I/G/observed",
            "I/G/graded",
            "G/inputs",
            "G/archives",
            "../P20/C/wheels",
            "../P20/C/reader-wheel",
        ],
    ),
    "g": (
        "6687db65805948a74c7f3cba98aaeb999012af58",
        "paired.sh",
        "audit",
        [
            "G/observed",
            "G/graded",
            "G/inputs",
            "G/archives",
            "../P20/C/wheels",
            "../P20/C/reader-wheel",
        ],
    ),
    "h": (
        "dacf81f97f48c5afb5752d654f2cd5fe906bffd7",
        "lab.sh",
        "journey-audit",
        ["H/collected"],
    ),
    "t": (
        "7d345e96cdb2e6eb799a1143d0bf85bd176db3c1",
        "recheck.sh",
        "audit",
        [
            "T/observed",
            "T/graded",
            "P/inputs",
            "P/archives",
            "../P20/C/wheels",
            "../P20/C/reader-wheel",
        ],
    ),
}


def git(*args):
    proc = subprocess.run(
        ["/usr/local/bin/git", "--no-replace-objects", "--no-pager", *args],
        cwd=ROOT,
        env={
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_NO_LAZY_FETCH": "1",
        },
        capture_output=True,
        check=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    return proc.stdout


def overlays(temp, rev):
    exact(git("cat-file", "-t", rev).strip().decode(), "commit")
    git("merge-base", "--is-ancestor", rev, "HEAD")
    if rev == SECOND:
        from cloud.codex.p21.core import decode, sha

        from . import candidate

        manifest = git("cat-file", "blob", rev + ":cloud/codex/p22/candidate.json")
        exact(sha(manifest), candidate.REGISTERED)
        pins = decode(manifest)
        exact(sorted(pins), sorted(candidate.FILES))
        for key, path in candidate.FILES.items():
            exact(
                sha(git("cat-file", "blob", rev + ":" + path.relative_to(ROOT).as_posix())),
                pins[key],
            )
    seen = []
    for row in git("ls-tree", "-zr", rev, "--", *PREFIXES).split(b"\0")[:-1]:
        fields, name = row.split(b"\t", 1)
        mode, kind, oid = fields.decode().split()
        name = name.decode()
        need(mode == "100644" and kind == "blob" and name.startswith(PREFIXES))
        target = temp / name
        need(target.resolve() == target and target.is_relative_to(temp))
        body = git("cat-file", "blob", oid)
        need(len(body) < 262144)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with target.open("xb") as f:
            f.write(body)
        seen.append(name)
    need(all(any(name.startswith(key) for name in seen) for key in PREFIXES))


def historical(stage):
    rev, entry, mode, folders = TABLE[stage]
    paths = []
    for name in folders:
        p = Path(os.path.normpath(BASE / "P22" / name))
        need(p.is_relative_to(BASE) and p.resolve(strict=True) == p)
        directory(p)
        paths.append(p)
    if entry == "release.sh":
        builders = Path("/workspace/cairn-p17-input/dotenv")
        directory(builders)
        paths.append(builders)
    if entry in {"upstream.sh", "recheck.sh", "paired.sh"}:
        shared = BASE / "P20/C/verified.parquet"
        need(shared.is_file() and shared.resolve(strict=True) == shared)
        paths.append(shared)
    bwrap = Path("/usr/bin/bwrap")
    need(bwrap.read_bytes() == (HOST / "bwrap").read_bytes())
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        temp = Path(tmp)
        overlays(temp, rev)
        args = [
            str(bwrap),
            "--unshare-all",
            "--unshare-user",
            "--new-session",
            "--die-with-parent",
            "--cap-drop",
            "ALL",
            "--clearenv",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--tmpfs",
            "/tmp",
            "--symlink",
            "usr/lib",
            "/lib",
            "--symlink",
            "usr/lib64",
            "/lib64",
            "--symlink",
            "usr/bin",
            "/bin",
        ]
        for p in [
            "/usr",
            "/etc/passwd",
            "/etc/group",
            "/etc/hosts",
            "/etc/nsswitch.conf",
            "/opt/codex/runtimes/codex-primary-runtime/dependencies",
            HOST / "bwrap",
            HOST / "home/.cache",
            HOST / "home/.local/share/uv/python",
            ROOT,
            *paths,
        ]:
            args += ["--ro-bind", str(p), str(p)]
        for prefix in PREFIXES:
            args += ["--ro-bind", str(temp / prefix), str(ROOT / prefix)]
        args += [
            "--chdir",
            str(ROOT),
            "--remount-ro",
            "/",
            "--setenv",
            "PATH",
            "/usr/local/bin:/usr/bin:/bin",
            "--",
            "/usr/bin/bash",
            str(ROOT / PREFIXES[0] / entry),
            mode,
        ]
        return reap.run(args, {})


if __name__ == "__main__":
    os.umask(0o077)
    (stage,) = sys.argv[1:]
    need(stage in TABLE and "GITHUB_ACTIONS" not in os.environ)
    raise SystemExit(historical(stage))
