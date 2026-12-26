"""Choose CPU affinity using fresh SDK imports only. Never measure or retry a probe."""

import os
import socket
import statistics
import subprocess
import sys
import time
from pathlib import Path

from cloud.codex.p15 import identity
from evaluation.development.flash.construction.trial.ledger import require


def select(samples):
    require(
        samples and all(len(values) == 3 for values in samples.values()), "Incomplete profile"
    )
    return min(samples, key=lambda cpu: (statistics.median(samples[cpu]), cpu))


def choose():
    require(
        __debug__
        and not identity.ROOT.exists()
        and not Path("/run/docker.sock").exists()
        and {n for _, n in socket.if_nameindex()} == {"lo"},
        "Disconnected only",
    )
    cpus = sorted(os.sched_getaffinity(0))
    require(cpus, "No available CPU")
    samples = {i: [] for i in cpus}
    for order in (cpus, cpus[::-1], cpus):
        for cpu in order:
            start = time.monotonic_ns()
            subprocess.run(
                [
                    "/usr/bin/taskset",
                    "-c",
                    str(cpu),
                    sys.executable,
                    "-IBc",
                    "from mcp import Client",
                ],
                env={},
                cwd="/tmp",
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=True,
            )
            samples[cpu].append(round((time.monotonic_ns() - start) / 1e6, 1))
    for cpu, times in samples.items():
        print("SDK_IMPORT_MS", cpu, *times, file=sys.stderr, flush=True)
    return select(samples)


if __name__ == "__main__":
    print(choose())
