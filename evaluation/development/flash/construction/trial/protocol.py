"""Public statement of the pre-registered contract. No provider access."""

import json
import os
import subprocess
import sys
from pathlib import Path

from ...multifile.protocol import hosts
from ...pilot.billing import LIMIT, MODELS
from ..study import FEATURES
from . import cases
from .base import VERSION, baseline, digest, sha, tree_hash
from .host import HERE, SECONDS
from .judge import build
from .ledger import CAP, RETRIES, SCHEDULE, STARTS
from .tickets import prompt

ROOT = HERE.parents[4]
PROTOCOL = HERE / "protocol.json"
SEALED = HERE / "results"

# Analysis code may be improved after the freeze. Test generation, behavior,
# transport, grading and booking cannot be silently substituted.
PARTS = (
    "__init__.py",
    "base.py",
    "cases.py",
    "host.py",
    "judge.py",
    "ledger.py",
    "reference.py",
    "tickets.py",
    "faults.py",
    "minimum.py",
    "adapter.mjs",
    "meter.mjs",
    "protocol.py",
    "runner.py",
    "PLAN.md",
    "../study.py",
    "../exercise.py",
    "../../pilot/host.py",
    "../../pilot/billing.py",
    "../../pilot/tasks.py",
    "../../pilot/check_minimum.py",
    "../../pilot/transport.mjs",
    "../../multifile/metered.mjs",
    "../../multifile/request_run.py",
    "../../multifile/protocol.py",
    "../../multifile/transport.mjs",
    "../../multifile/run.py",
)


def sources():
    items = [(HERE / name).resolve() for name in PARTS]
    items.extend((ROOT / "src/cairn").glob("*.py"))
    items.extend((ROOT / "integrations/dsh").glob("*.mjs"))
    items.extend(
        [ROOT / "uv.lock", ROOT / "pyproject.toml", ROOT / "integrations/dsh/package.json"]
    )
    return {str(p.relative_to(ROOT)): sha(p.read_bytes()) for p in sorted(items)}


def definition(feature, stage):
    return dict(
        prompt=sha(prompt(feature, stage).encode()),
        test=sha(cases.visible_test(feature, stage)),
        public=digest(cases.public(feature, stage)),
        hidden=digest(list(cases.HIDDEN[feature](stage))),
        regression=digest(list(cases.legacy(feature, stage))),
        upgrade=digest(cases.migration(feature, stage)),
        witness=sha(cases.test_bytes(feature, stage)),
    )


def contract(protocol, slot):
    return digest([digest(protocol), slot["feature"], slot["stage"]])


def runtime(dsh, box):
    root = dsh.resolve().parents[2]
    code = {
        str(path.relative_to(root)): sha(path.read_bytes())
        for path in root.glob("dsh*/lib/**/*.js")
    }
    code.update(
        {
            str(path.relative_to(root)): sha(path.read_bytes())
            for path in root.glob("dsh*/cordis.patch.yml")
        }
    )
    return dict(
        dsh=hosts(dsh),
        modules=digest(code),
        node=subprocess.check_output(["node", "-v"], text=True).strip(),
        python=sys.version,
        interpreter=sha(Path(sys.executable).read_bytes()),
        sandbox=sha(box.read_bytes()),
    )


def protocol(dsh, box):
    files = baseline()
    return dict(
        version=VERSION,
        sources=sources(),
        environment=runtime(dsh, box),
        baseline=dict(
            tree=tree_hash(files),
            archive=sha(build(files)),
            files=len(files),
            python_files=sum(p.endswith(".py") for p in files),
            lines=sum(len(b.splitlines()) for p, b in files.items() if p.endswith(".py")),
            bytes=sum(map(len, files.values())),
        ),
        provider="deepseek-official",
        model="deepseek-flash",
        responses=sorted(MODELS),
        thinking="disabled",
        interventions=dict(N="native", G="lexical-off", B="lexical-assist"),
        pricing=dict(
            verified_utc="2026-12-26",
            source="https://api-docs.deepseek.com/quick_start/pricing/",
            peak_nusd=dict(miss=300, hit=6, output=1200),
            offpeak_divisor=2,
        ),
        limits=dict(
            planned=len(SCHEDULE),
            max_sessions=STARTS,
            retries=RETRIES,
            per_position=1,
            first_only=True,
            per_request_reserve_nusd=CAP,
            total_nusd=LIMIT,
            requests=24,
            per_reply=2048,
            output=24576,
            checks=2,
            payload_bytes=131072,
            wall_seconds=SECONDS,
            changes=32,
        ),
        tickets={
            f"{feature}-{stage}": definition(feature, stage)
            for feature in FEATURES
            for stage in range(1, 5)
        },
        plan=list(SCHEDULE),
    )


def verify(dsh, box):
    frozen = json.loads(PROTOCOL.read_bytes())
    if protocol(dsh, box) != frozen:
        raise ValueError("Frozen trial materials or runtime changed")
    return frozen


if __name__ == "__main__":
    frozen = protocol(Path(os.environ["CAIRN_DSH_TEST_BIN"]), Path(os.environ["CAIRN_BWRAP"]))
    with PROTOCOL.open("x") as dest:
        json.dump(frozen, dest, sort_keys=True, indent=2)
        dest.write("\n")
    print("Frozen", digest(frozen))
