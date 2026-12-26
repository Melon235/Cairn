"""Manual Codex Cloud checks for offline P1 work. Never grant paid admission."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FREEZE = "10d091cf6463681338e140c9bcbff6092cb7df2e7b95968df3aa401548a20f7c"
SYSTEM_PATH = "/usr/local/bin:/usr/bin:/bin"


def command(*args):
    return subprocess.check_output(
        args, text=True, stderr=subprocess.DEVNULL, cwd=ROOT, timeout=30
    ).strip()


def history():
    from evaluation.development.flash.behavior import REVISIONS

    for rev in REVISIONS:
        command("git", "cat-file", "-e", f"{rev}^{{commit}}")
        entries = command("git", "ls-tree", "-r", rev, "--", "src/cairn").splitlines()
        blobs = [entry.split()[2] for entry in entries if entry.endswith(".py")]
        metadata = subprocess.check_output(
            ["git", "cat-file", "--batch-check=%(objecttype)"],
            input="\n".join(blobs) + "\n",
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=30,
        )
        if not blobs or metadata.splitlines() != ["blob"] * len(blobs):
            raise ValueError("missing historical Python blobs")


def isolation():
    from cairn.probes import sandbox, sandbox_prefix

    box = sandbox(ROOT)
    command(
        *sandbox_prefix(box),
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--remount-ro",
        "/",
        "/runtime/bin/python3.11",
        "-ISB",
        "-c",
        "import json",
    )


def docker():
    target = command("docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    if not target.startswith("unix:///") or not os.getenv("DOCKER_HOST", target).startswith(
        "unix:///"
    ):
        raise ValueError("local Docker required")
    command("docker", "image", "inspect", "--format", "{{.Id}}", "postgres:17.8-alpine")


def node():
    host = shutil.which("node", path=SYSTEM_PATH)
    if not host:
        raise ValueError("missing host node")
    version = command(host, "-v")
    major, minor, *_ = version[1:].split(".")
    if version != command("node", "-v") or (int(major), int(minor)) < (24, 9):
        raise ValueError("different or unsupported host node")
    print("Node", version, "Python", sys.version.split()[0])


def materials():
    from evaluation.development.flash.construction.trial import protocol

    frozen = json.loads(protocol.PROTOCOL.read_bytes())
    if protocol.digest(frozen) != FREEZE or protocol.sources() != frozen["sources"]:
        raise ValueError("freeze changed")
    print("Frozen sources", len(frozen["sources"]), "scheduled positions", len(frozen["plan"]))


def runtime():
    from cairn.probes import sandbox
    from evaluation.development.flash.construction.trial import protocol

    dsh = Path(os.environ["CAIRN_DSH_TEST_BIN"])
    if (
        not dsh.is_absolute()
        or not os.access(dsh, os.X_OK)
        or dsh.resolve().is_relative_to(ROOT)
    ):
        raise ValueError("external executable required")
    expected = json.loads(protocol.PROTOCOL.read_bytes())["environment"]
    actual = protocol.runtime(dsh, sandbox(ROOT))
    changed = sorted(k for k in expected if actual.get(k) != expected[k])
    print("Runtime differences from original freeze", ", ".join(changed) or "none")
    if {"dsh", "modules"}.intersection(changed):
        raise ValueError("dsh fingerprint mismatch")


def main(mode):
    sys.path.insert(0, str(ROOT))
    print("Cairn commit", command("git", "rev-parse", "HEAD"))
    checks = [
        (materials, "P1.5 source hashes", mode == "doctor"),
        (history, "both historical Git commits", mode in {"doctor", "offline"}),
        (node, "same Node >=24.9 on shell and minimal host PATH", True),
        (runtime, "pinned dsh modules and runtime fingerprint", True),
        (isolation, "Bubblewrap namespaces and isolated Python", True),
        (docker, "local Docker socket and postgres:17.8-alpine", True),
    ]
    failures = 0
    for check, name, required in checks:
        try:
            check()
        except Exception as exc:
            # Report all missing capabilities without exposing commands, paths or secret values.
            print("BLOCKED" if required else "NOTE", name, type(exc).__name__)
            failures += int(required)
        else:
            print("OK", name)
    print("Offline preflight only. No paid admission.")
    return int(failures > 0)


if __name__ == "__main__":
    raise SystemExit(main("doctor" if len(sys.argv) == 1 else sys.argv[1]))
