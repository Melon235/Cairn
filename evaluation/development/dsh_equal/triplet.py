"""Blinded capacity and timed queries via the dsh plugin. No judge, PRs, models or answers."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from cairn.binding import load
from cairn.index_view import index_view
from cairn.safety import canonical
from cairn.service import MemoryService

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "dsh_retrieval"))
from measure import CLI, elapsed, env_for, inputs, registry  # noqa: E402

MODES = ("lexical", "vector", "atlas-required")
MAX_ENTRIES = 6
GPU_IDLE = 30
WIDTH = 4
SIZE = 3 * WIDTH


def order(slot, block):
    """Latin rotations across blocks. Reverse the cycle in the middle project."""
    modes = MODES if slot != 1 else MODES[::-1]
    shift = (slot + block) % len(modes)
    return modes[shift:] + modes[:shift]


@contextmanager
def running(mode):
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        path = Path(folder) / mode
        args = [
            CLI,
            "dsh-reader",
            "--retrieval",
            mode,
            "--socket",
            path,
            "--idle-seconds",
            "420",
        ]
        if mode != "lexical":
            args.extend(["--gpu-idle-seconds", str(GPU_IDLE)])
        # Reuse only the original small env allowlist. A vector server also
        # needs the local Atlas variables, never an LLM credential.
        env = env_for("lexical" if mode == "lexical" else "atlas-required")
        start = time.perf_counter()
        with subprocess.Popen(
            args,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ) as child:
            try:
                while not path.is_socket() or path.stat().st_mode & 0o777 != 0o600:
                    if child.poll() is not None or elapsed(start) > 30000:
                        raise RuntimeError("Reader unavailable")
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


def common_limits(capacities):
    assert len(capacities) == SIZE
    result = {}
    for task, counts in capacities.items():
        assert set(counts) == set(MODES)
        assert all(type(n) is int and 0 <= n <= MAX_ENTRIES for n in counts.values())
        result[task] = min(counts.values())
    return result


def measure(case, mode, path, limit, identity, allowed):
    command = ["node", HERE / "measure.mjs", CLI, mode, path, str(limit)]
    start = time.perf_counter()
    run = subprocess.run(
        command, env=env_for(None), capture_output=True, input=canonical(case), timeout=250
    )
    wall = elapsed(start)
    if run.returncode:
        raise RuntimeError(f"Plugin failed for {case['id']} {mode}, rc={run.returncode}")
    row = json.loads(run.stdout)
    assert all(row[k] == identity[k] for k in ("head", "revision", "snapshot"))
    assert all(row[k] == case[k] for k in ("id", "task_hash"))
    for file in row["files"]:
        record = allowed[file["path"]]
        assert record.record_version == file["version"] and record.memory_id == file["id"]
    assert row["counters"]["requested"] == mode and not row["counters"]["reasons"]
    return dict(mode=mode, wall_ms=wall, **row)


def run(folder, output, slot):
    header, cases = inputs(folder)
    assert len(cases) == SIZE and len({c["id"] for c in cases}) == SIZE
    service = MemoryService(load(Path(os.environ["CAIRN_CONFIG"])))
    assert service.bound.repo == Path.cwd() == folder / "base"
    state = service.read()
    assert state.code.head_commit == header["base"] and not state.code.dirty
    view = index_view(service.bound, state)
    allowed = {r.title: r for r in registry(view).values()}
    identity = dict(
        project=header["project"],
        slot=slot,
        head=header["base"],
        revision=state.revision,
        snapshot=state.code.fingerprint,
        fingerprint=view.fingerprint,
        catalog=sorted(allowed),
        width=WIDTH,
        queries_sha256=header["queries_sha256"],
        gpu_idle_seconds=GPU_IDLE,
        memory_bytes=3800,
        prompt_limit=4096,
        max_entries=MAX_ENTRIES,
    )
    output.mkdir(parents=True, mode=0o700, exist_ok=False)
    (output / "identity.json").write_bytes(canonical(identity))
    capacity = {case["id"]: {} for case in cases}
    with (output / "timing.jsonl").open("xb") as log:

        def take(case, mode, server, phase, block, position, cap, ordinal):
            socket, startup = server
            row = measure(case, mode, socket, cap, identity, allowed)
            row.update(phase=phase, position=position, block=block)
            assert row["counters"]["reader"]["ordinal"] == ordinal
            if ordinal == 1:
                row["startup_ms"] = startup
            log.write(canonical(row) + b"\n")
            log.flush()
            print(phase, row["id"], mode, row["wall_ms"], "ms", flush=True)
            return len(row["files"])

        # Use only counts in the sizing pass. Every arm is then run again
        # with exactly the same, locked per-task cap. No previews enter scoring.
        for pos, mode in enumerate(order(slot, 0)):
            with running(mode) as server:
                for ordinal, case in enumerate(cases, 1):
                    count = take(case, mode, server, "size", -1, pos, MAX_ENTRIES, ordinal)
                    capacity[case["id"]][mode] = count
        limits = common_limits(capacity)
        with (output / "limits.json").open("xb") as file:
            file.write(canonical(limits))
        for block in range(SIZE // WIDTH):
            chunk = cases[block * WIDTH : (block + 1) * WIDTH]
            for pos, mode in enumerate(order(slot, block)):
                # Only one reader at a time can own the shared local GPU lease.
                with running(mode) as server:
                    ordinal = 0
                    for phase in ("primary", "repeat"):
                        for case in chunk:
                            ordinal += 1
                            take(
                                case,
                                mode,
                                server,
                                phase,
                                block,
                                pos,
                                limits[case["id"]],
                                ordinal,
                            )
    latest = service.read()
    assert (
        latest.revision == state.revision and latest.code.fingerprint == state.code.fingerprint
    )
    (output / "complete").write_bytes(canonical({"rows": SIZE * len(MODES) * 3}))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable verification")
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--slot", type=int, choices=range(3), required=True)
    args = parser.parse_args()
    run(args.inputs.resolve(), args.output, args.slot)
