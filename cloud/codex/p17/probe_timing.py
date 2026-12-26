"""Profile the local interface startup. Diagnostic only, never accepts a delivery."""

import compileall
import json
import os
import py_compile
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from cairn import probes
from cloud.codex.p15 import identity
from cloud.codex.p15b.common import ROOT
from evaluation.development.flash.construction.trial.ledger import require

# Prepend an elapsed clock only to the diagnostic client. The child uses the original worker.
# A timeout can leave a partial result, so only these independent numeric markers are reported.
CLIENT = """
import os,time
channel = os.dup(1)
def mark(label):
    os.write(channel, (label+" "+str(time.monotonic_ns())+"\\n").encode())
source = open("/worker.py").read()
for needle, prefix in [
    ("    from mcp import Client,", "    mark('bootstrap')"),
    ("    args = StdioServerParameters(", "    mark('client_import')"),
    ("        for _ in range(16):", "        mark('server_handshake')"),
    ("            for tool in page.tools:", "            mark('list_tools')"),
]:
    assert source.count(needle) == 1
    source = source.replace(needle, prefix+"\\n"+needle)
exec(compile(source,"/worker.py","exec"))
"""


def run(args, job, seconds):
    begin = time.monotonic_ns()
    end = time.monotonic() + seconds
    timed_out = False
    with subprocess.Popen(
        args,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={},
        cwd="/tmp",
        start_new_session=True,
    ) as child:
        try:
            out, _ = child.communicate(
                json.dumps(job).encode(), timeout=max(0, end - time.monotonic())
            )
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            out, _ = child.communicate(timeout=2)
    elapsed = (time.monotonic_ns() - begin) / 1e6
    previous = begin
    measurements = {}
    for line in out.splitlines():
        tag, _, stamp = line.partition(b" ")
        if (
            tag in {b"bootstrap", b"client_import", b"server_handshake", b"list_tools"}
            and stamp.isdigit()
        ):
            current = int(stamp)
            measurements[tag.decode()] = round((current - previous) / 1e6, 1)
            previous = current
    if not child.returncode:
        require(
            probes.BATCH.validate_json(out.splitlines()[-1]).adapter == job["adapter"],
            "Adapter",
        )
    return dict(
        adapter=job["adapter"],
        ms=round(elapsed, 1),
        complete=not timed_out and child.returncode == 0 and elapsed <= seconds * 1000,
        phases=measurements,
    )


def probe(cmd):
    # Import diagnostics are complementary to the unmodified host acceptance command.
    start = time.monotonic()
    result = run([*cmd[:-1], "-c", CLIENT], dict(adapter="mcp_inventory"), 3)
    print("DIAGNOSTIC", json.dumps(result), flush=True)
    task = dict(
        adapter="request_fixture",
        cases={k: probes.fixture(k) for k in ("modules-127", "modules-128", "modules-129")},
    )
    left = 3 - (time.monotonic() - start)
    if left > 0 and result["complete"]:
        print("DIAGNOSTIC", json.dumps(run(cmd, task, left)), flush=True)


def pair(cmd, storage=False):
    with tempfile.TemporaryDirectory(dir="/tmp") as root:
        original = [*cmd]
        path = Path(root) / "dependencies"
        require(not any(p.is_symlink() for p in probes.PACKAGES.rglob("*")), "Dependency link")
        if storage:
            # Compare byte-identical installed packages with their copy on private tmpfs.
            shutil.copytree(probes.PACKAGES, path)
            label = "tmpfs"
        else:
            # Match filesystems and installed source contents. Vary only bytecode availability.
            base = Path(root) / "baseline"
            shutil.copytree(probes.PACKAGES, base)
            original[original.index(str(probes.PACKAGES))] = str(base)
            shutil.copytree(base, path, ignore=shutil.ignore_patterns("__pycache__"))
            require(
                compileall.compile_dir(
                    str(path),
                    quiet=2,
                    force=True,
                    invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH,
                ),
                "Compilation failed",
            )
            label = "compiled"
        cmd[cmd.index(str(probes.PACKAGES))] = str(path)
        for index in range(5):
            for name, command in [("original", original), (label, cmd)][
                :: 1 if index % 2 == 0 else -1
            ]:
                print("PROFILE", index, name, flush=True)
                probe(command)


def main():
    require(
        __debug__
        and not identity.ROOT.exists()
        and not Path("/run/docker.sock").exists()
        and {n for _, n in socket.if_nameindex()} == {"lo"},
        "Offline only",
    )
    root = Path("/tmp")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        files = probes.sources(ROOT, ("src/cairn",))
        for name, body in files.items():
            path = Path(tmp) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        cmd = probes._command(probes.sandbox(ROOT), Path(tmp))
        if sys.argv[1:] in (["pair"], ["storage"]):
            pair(cmd, storage=sys.argv[1] == "storage")
        else:
            require(len(sys.argv) == 1, "Bad arguments")
            probe(cmd)


if __name__ == "__main__":
    main()
