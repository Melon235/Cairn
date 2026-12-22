"""Paired client timing. Never read a judge, credential file, previous result, or prompt."""

import argparse
import os
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from cairn.binding import load
from cairn.index_view import index_view
from cairn.safety import canonical
from cairn.service import MemoryService

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dsh_retrieval"))
from measure import CLI, MODES, elapsed, env_for, inputs, measure, registry  # noqa: E402


@contextmanager
def running(folder, mode, args):
    path = folder / mode
    command = [
        CLI,
        "dsh-reader",
        "--retrieval",
        mode,
        "--socket",
        path,
        "--idle-seconds",
        "420",
    ]
    if mode == "atlas-required" and args.keep_models:
        command.append("--keep-models")
    if mode == "atlas-required" and args.gpu_idle_seconds:
        command.extend(["--gpu-idle-seconds", str(args.gpu_idle_seconds)])
    start = time.perf_counter()
    with subprocess.Popen(
        command,
        env=env_for(mode),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as child:
        try:
            while not path.is_socket() or path.stat().st_mode & 0o777 != 0o600:
                if child.poll() is not None or elapsed(start) > 30000:
                    raise RuntimeError("Reader failed to become ready")
                time.sleep(0.01)
            yield path, elapsed(start)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                    raise
    assert child.returncode == 0 and not path.exists()


def run(args):
    header, cases = inputs(args.inputs)
    service = MemoryService(load(Path(os.environ["CAIRN_CONFIG"])))
    assert service.bound.repo == Path.cwd()
    state = service.read()
    base = header["base"]
    assert state.code.head_commit == base and not state.code.dirty
    view = index_view(service.bound, state)
    allowed = {record.title for record in registry(view).values()}
    width = 8 if header["project"] == "fixture" else 5
    assert len(cases) in (width, 2 * width) and 2 * width <= 16
    args.output.mkdir(parents=True, mode=0o700, exist_ok=False)
    identity = dict(
        project=header["project"],
        head=base,
        revision=state.revision,
        snapshot=state.code.fingerprint,
        fingerprint=view.fingerprint,
        catalog=sorted(allowed),
        keep_models=args.keep_models,
        gpu_idle_seconds=args.gpu_idle_seconds,
        width=width,
        queries_sha256=header["queries_sha256"],
    )
    (args.output / "identity.json").write_bytes(canonical(identity))
    expected = {}
    with (args.output / "timing.jsonl").open("xb") as log:

        def collect(case, mode, phase, pos, server=None, block=None):
            path, startup = server or (None, None)
            row = measure(case, mode, path, base, state.revision, allowed)
            row.update(phase=phase, position=pos, block=block)
            if server and mode == "atlas-required":
                counts = row["counters"]
                assert counts["reader"].get("gpu_idle_seconds", 0) == args.gpu_idle_seconds
                assert counts["timings"].get("gpu_resident", False) == bool(
                    args.gpu_idle_seconds
                )
            if startup is not None and row["counters"]["reader"]["ordinal"] == 1:
                row["startup_ms"] = startup
            key = (case["id"], mode)
            row["stable"] = expected.setdefault(key, row["view_sha256"]) == row["view_sha256"]
            log.write(canonical(row) + b"\n")
            log.flush()
            print(phase, row["id"], mode, row["wall_ms"], "ms", flush=True)

        # One direct calibration per project, never a third effectiveness arm.
        for pos, mode in enumerate(MODES):
            collect(cases[0], mode, "direct", pos)
        for block, offset in enumerate(range(0, len(cases), width)):
            with tempfile.TemporaryDirectory(dir="/tmp") as folder, ExitStack() as stack:
                servers = {
                    m: stack.enter_context(running(Path(folder), m, args)) for m in MODES
                }
                for run, phase in enumerate(("primary", "repeat")):
                    for idx, case in enumerate(cases[offset : offset + width], offset):
                        order = MODES[::-1] if (idx + run) % 2 else MODES
                        for pos, mode in enumerate(order):
                            collect(case, mode, phase, pos, servers[mode], block)
    latest = service.read()
    assert (
        latest.revision == state.revision and latest.code.fingerprint == state.code.fingerprint
    )
    (args.output / "complete").write_bytes(canonical({"rows": 2 + 4 * len(cases)}))


def main():
    if not __debug__:
        raise RuntimeError("Enable verification")
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    flags = parser.add_mutually_exclusive_group()
    flags.add_argument("--keep-models", action="store_true")
    flags.add_argument("--gpu-idle-seconds", type=int, default=0)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
