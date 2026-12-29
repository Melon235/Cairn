"""Source-level public check, separate from the optional installed check."""

import tempfile
from pathlib import Path

from cloud.codex.p21 import boxes, packet
from cloud.codex.p21.core import digest, exact, need

from . import common, distribution, orders, series

# Restricted source launcher. Each draft gets a fresh interpreter, test runner,
# source copy and data directory. No shell or general command tool is granted.
BOOT = """import os
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
entry = here / "bin" / {command!r}
entry.parent.mkdir()
launcher = ("#!" + sys.executable + " -IB\\n"
            "import sys\\n"
            "sys.path.insert(0, " + repr(str(here / 'app')) + ")\\n"
            "from {module} import main\\n"
            "raise SystemExit(main())\\n")
entry.write_text(launcher)
entry.chmod(0o700)
os.environ["PATH"] = str(entry.parent) + os.pathsep + os.environ["PATH"]
"""


def sources(files, brief, command):
    exact(files[packet.CHECK], orders.CHECK)
    path = series.step(brief)
    module = path[4:-3].replace("/", ".")
    exact(distribution.describe(files)[2][command], module + ":main")
    need(packet.SPECIMEN in files)
    exact({k: files[k] for k in brief["meta"]}, brief["meta"])
    blobs = {k: v.encode() for k, v in files.items()}
    blobs["conftest.py"] = BOOT.format(command=command, module=module).encode()
    return blobs


def run(files, brief, command):
    blobs = sources(files, brief, command)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        result = boxes.single(
            "upstream",
            [packet.CHECK],
            {
                "/tests": boxes.assemble(root / "inputs", blobs),
                "/wheels": boxes.assemble(root / "wheels", boxes.toolkit(include_tests=True)),
            },
        )
    passed = result["exit"] == 0
    exact(
        result,
        dict(exit=0 if passed else 1, stats={"passed" if passed else "failed": 1}),
        "SOURCE_TEST",
    )
    return dict(tree=digest(common.hashes(files)), outcome=digest(result), passed=passed)


def verify(job, delivery, command):
    files = series.inputs(job["seed"], job["brief"], job["history"])
    values = []
    for draft in delivery["drafts"]:
        files.update(draft["delta"])
        values.append(run(files, job["brief"], command))
    exact(values[-1]["tree"], delivery["result"]["end"])
    return dict(ordered=digest(delivery), tests=values)
