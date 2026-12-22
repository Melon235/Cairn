"""Opt-in E14. Paired process-start to first Messages request, without any live endpoints."""

import json
import statistics

from .dsh_flash_case import assessment_flags, local_messages, run_flash, static_policy
from .dsh_support import workspace
from .dsh_transport import settings


def test_flash_first_step(tmp_path, repo, service):
    workspace(service, repo)
    before = service.store.head()
    pairs = []
    for i in range(-10, 100):
        times = {}
        for mode in ["off", "assist"] if i % 2 else ["assist", "off"]:
            home = tmp_path / f"{mode}-{i}"
            home.mkdir(mode=0o700)
            dsh, env = settings(home, tmp_path / "cfg")
            flags = [] if mode == "off" else assessment_flags(home, static_policy(), mode)
            durations = []
            task = f"Review refund case {i} without modifying the code.".encode()
            with local_messages(home, env, lambda msg: ([], "DONE"), timings=durations) as wire:
                result = run_flash(home, repo, env, dsh, flags, task)
            assert result.returncode == 0 and result.stdout.strip() == b"DONE", result.stderr[
                -450:
            ]
            assert len(wire) == len(durations) == 1
            assert ("cairn_verify" in {t["name"] for t in wire[0]["tools"]}) == (
                mode == "assist"
            )
            assert mode == "off" or b"Cairn verification CHECKED" in result.stderr
            times[mode] = round(durations[0], 3)
        diff = round(times["assist"] - times["off"], 3)
        if i >= 0:
            pairs.append(diff)
        print(json.dumps(dict(pair=i, **times, added_ms=diff)), flush=True)
    assert service.store.head() == before
    median = statistics.median(pairs)
    p95 = sorted(pairs)[94]
    print(json.dumps(dict(pairs=len(pairs), warmups=10, median=median, p95=p95)))
    assert len(pairs) == 100 and median <= 500 and p95 <= 1200
