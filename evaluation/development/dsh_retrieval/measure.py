"""Paired client timing. Never read a judge, credential file, previous result, or prompt."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

from cairn import atlas
from cairn.binding import load
from cairn.index_view import index_view
from cairn.safety import canonical
from cairn.service import MemoryService

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from diagnose import inputs, registry  # noqa: E402

CLI = Path(sys.executable).with_name("cairn")
MODES = ("lexical", "atlas-required")


def env_for(mode):
    keys = ["PATH", "HOME", "LANG"]
    if mode:
        keys.extend(["CAIRN_CONFIG", "CAIRN_DSN"])
    if mode == "atlas-required":
        keys.extend([*atlas.VARIABLES, "HF_HOME", "CUDA_VISIBLE_DEVICES"])
    return {k: os.environ[k] for k in keys if k in os.environ} | {
        "PYTHONDONTWRITEBYTECODE": "1",
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
    }


def elapsed(start):
    return round((time.perf_counter() - start) * 1000, 3)


@contextmanager
def running(folder, mode, keep):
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
    if mode == "atlas-required" and keep:
        command.append("--keep-models")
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


def measure(case, mode, socket, base, revision, allowed):
    argv = ["node", HERE / "measure.mjs", CLI, mode]
    if socket:
        argv.append(socket)
    start = time.perf_counter()
    run = subprocess.run(
        argv,
        env=env_for(None if socket else mode),
        capture_output=True,
        input=canonical(case),
        timeout=250,
    )
    wall = elapsed(start)
    if run.returncode:
        raise RuntimeError(f"Measurement failed for {case['id']} {mode}, rc={run.returncode}")
    row = json.loads(run.stdout)
    assert row["head"] == base and row["revision"] == revision
    assert row["id"] == case["id"] and row["task_hash"] == case["task_hash"]
    assert set(row["visible"]) <= allowed and row["json_bytes"] <= 3800
    stats = row["counters"]
    assert stats["requested"] == mode and not stats["reasons"]
    assert stats["task_bytes"] == len(case["task"].encode())
    assert ("reader" in stats) == bool(socket)
    if mode == "atlas-required":
        assert stats["dense_hits"] and stats["scored"] and stats["current"]
        assert row["ranking"] == "ATLAS_BGE+LOCAL_BM25" and stats["ordering"] == "RERANKER"
    else:
        assert row["ranking"] == "LOCAL_BM25" and stats["ordering"] == "NONE"
    return dict(mode=mode, wall_ms=wall, **row)


def run(args):
    header, cases = inputs(args.inputs)
    service = MemoryService(load(Path(os.environ["CAIRN_CONFIG"])))
    assert service.bound.repo == Path.cwd()
    state = service.read()
    base = header["base"]
    assert state.code.head_commit == base and not state.code.dirty
    view = index_view(service.bound, state)
    allowed = {record.title for record in registry(view).values()}
    assert 2 * len(cases) <= 16
    args.output.mkdir(parents=True, mode=0o700, exist_ok=False)
    identity = dict(
        project=header["project"],
        head=base,
        revision=state.revision,
        snapshot=state.code.fingerprint,
        fingerprint=view.fingerprint,
        catalog=sorted(allowed),
        keep_models=args.keep_models,
        queries_sha256=header["queries_sha256"],
    )
    (args.output / "identity.json").write_bytes(canonical(identity))
    expected = {}
    with (args.output / "timing.jsonl").open("xb") as log:

        def collect(case, mode, phase, pos, server=None):
            path, startup = server or (None, None)
            row = measure(case, mode, path, base, state.revision, allowed)
            row.update(phase=phase, position=pos)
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
        with tempfile.TemporaryDirectory(dir="/tmp") as folder, ExitStack() as stack:
            servers = {
                m: stack.enter_context(running(Path(folder), m, args.keep_models))
                for m in MODES
            }
            for run, phase in enumerate(("primary", "repeat")):
                for idx, case in enumerate(cases):
                    order = MODES[::-1] if (idx + run) % 2 else MODES
                    for pos, mode in enumerate(order):
                        collect(case, mode, phase, pos, servers[mode])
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
    parser.add_argument("--keep-models", action="store_true")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
