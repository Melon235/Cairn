"""One disposable database and one networkless installation per historical issue."""

import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from cloud.codex.p15b import isolate
from cloud.codex.p15b.common import PATH, ROOT, send
from cloud.codex.p17 import suite
from cloud.codex.p20.selection import digest, require

from .packet import check, dump, encode, inventory, save

READER = "eb2ab95fc2659440eef3972953fec402ff36f5a0"
READ_PATHS = (
    "src/cairn",
    "integrations/dsh",
    "uv.lock",
    "pyproject.toml",
    "cloud/codex/p20/selection.py",
)
RESULTS = Path("/results")
STATES = {
    "OK",
    "QUESTION",
    "INDEX",
    "GUIDED",
    "HANDOFF",
    "CLIENT",
    "SNAPSHOT",
    "BLOCKED",
    "WORKER",
}


def pinned():
    def git(*args):
        return subprocess.check_output(
            ["git", "--no-optional-locks", "--no-replace-objects", *args],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            env={"PATH": PATH, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"},
        )

    require(
        not git(
            "diff", "--no-ext-diff", "--no-textconv", "--name-only", READER, "--", *READ_PATHS
        ),
        "Reader changed",
    )
    require(
        not git("ls-files", "--others", "--exclude-standard", "--", *READ_PATHS),
        "Unknown reader source",
    )
    return digest(
        encode(
            {
                p: digest((ROOT / p).read_bytes())
                for p in (
                    "tests/integration/p20_blind.py",
                    "cloud/codex/p20/blind/run.py",
                    "cloud/codex/p20/blind/packet.py",
                    "cloud/codex/p20/suite.py",
                    "cloud/codex/p20/check.sh",
                )
            }
        )
    )


def review(data, record, tree):
    require(
        data.get("input") == digest(encode(record)) and data["status"] in STATES,
        "Mismatched observation",
    )
    require(
        set(data) <= {"input", "status", "arrivals", "guided", "handoff", "route"},
        "Unexpected fields",
    )
    require(type(data["arrivals"]) is int and 0 <= data["arrivals"] <= 2, "Invalid arrivals")
    live = {digest(name.encode()) for name in tree}
    for method in ("guided", "handoff"):
        if method not in data:
            require(data["status"] != "OK", "Incomplete success")
            continue
        item = data[method]
        require(
            set(item) == {"view", "size", "candidates"}
            and re.fullmatch("[a-f0-9]{64}", item["view"])
            and type(item["size"]) is int
            and 0 < item["size"] <= 3672,
            "Invalid projection",
        )
        entries = item["candidates"]
        require(
            len(entries) <= 8
            and len({k for k, n in entries}) == len(entries)
            and all(k in live and type(n) is int and n > 0 for k, n in entries)
            and sum(n for k, n in entries) < item["size"],
            "Invalid file observation",
        )
    if "route" in data:
        require(
            data["route"] in {"ABSENT", "AMBIGUOUS", "MATCH", "DIRECT", "SYMBOL"}, "Wrong route"
        )
    if data["status"] == "OK":
        require(
            "route" in data and data["arrivals"] == 1 + bool(data["handoff"]["candidates"]),
            "Client mismatch",
        )


def observe(subject, *, group="blind"):
    require(group in {"blind", "follow"}, "Unknown trial")
    with tempfile.TemporaryDirectory() as tmp:
        ipc = Path(tmp)
        with isolate.database(ipc) as connection:
            cmd = isolate.sandbox("worker", ipc)
            i = cmd.index("--remount-ro")
            for src, dest in (
                (str(subject), "/case"),
                (str(suite.CACHE), "/uv"),
                ("/ops", "/ops"),
            ):
                cmd[i:i] = ["--ro-bind", src, dest]
            with subprocess.Popen(
                [*cmd[:-1], "cloud.codex.p20.suite", "installed", group],
                env={"PATH": PATH},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            ) as child:
                send(connection, child.stdin)
                try:
                    raw, _ = child.communicate(timeout=480)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                    return None
    rows = [
        line.removeprefix(b"OBSERVATION ")
        for line in raw.splitlines()
        if line.startswith(b"OBSERVATION ")
    ]
    if child.returncode or len(rows) != 1 or len(rows[0]) > 8192:
        if child.returncode:
            print("WORKER_STOP", child.returncode, flush=True)
        return None
    return json.loads(rows[0])


def blind(harness):
    packets = Path("/blind")
    require(
        {p.name for p in packets.iterdir()} == {f"{n:02}" for n in range(1, 25)},
        "Unexpected packets",
    )
    prior = "0" * 64
    for n in range(1, 25):
        src = packets / f"{n:02}"
        record, tree = check(src)
        require(record["ordinal"] == n, "Wrong issue")
        dst = RESULTS / f"{n:02}.json"
        header = dict(reader=READER, harness=harness, previous=prior, ordinal=n)
        if dst.exists():
            require(
                dst.is_file()
                and dst.resolve() == dst
                and dst.stat().st_nlink == 1
                and dst.stat().st_mode & 0o377 == 0,
                "Unsealed result",
            )
            stored = json.loads(dst.read_bytes())
            data = stored["data"]
            require(stored == dict(header, data=data), "Stale or rolled-back result")
        else:
            require(
                not (RESULTS / "complete").exists()
                and not any((RESULTS / f"{j:02}.json").exists() for j in range(n + 1, 25)),
                "Missing results",
            )
            data = observe(src)
            if data is None:
                data = {"status": "WORKER", "input": digest(encode(record)), "arrivals": 0}
            review(data, record, tree)
            require(harness == pinned(), "Harness drift")
            save(dst, encode(dict(header, data=data)))
        review(data, record, tree)
        prior = digest(dst.read_bytes())
        print("SEALED", n, data["status"], flush=True)
    terminal = RESULTS / "complete"
    if not terminal.exists():
        save(terminal, prior.encode())
    require(terminal.read_bytes() == prior.encode(), "Terminal mismatch")
    print("COMPLETE", prior, flush=True)


def smoke():
    for task in ("哪里读取发票", "Find django/core/account.py"):
        with tempfile.TemporaryDirectory() as tmp:
            subject = Path(tmp) / "packet"
            tree = {
                "django/core/account.py": b"def read_invoice(): pass\n",
                "django/core/other.py": b"def export_orders(): pass\n",
            }
            item = dict(ordinal=1, group="core", task=task, tree=inventory(tree))
            dump(subject, item, tree)
            data = observe(subject)
            require(data is not None, "Smoke worker stopped")
            review(data, item, tree)
            print("SMOKE", data["status"], data.get("route"), data["arrivals"], flush=True)
            require(data["status"] == "OK" and data["arrivals"] == 2, "Smoke incomplete")


if __name__ == "__main__":
    os.umask(0o077)
    require(
        __debug__
        and len(sys.argv) == 2
        and not {"CAIRN_DSN", "GITHUB_ACTIONS", "DEEPSEEK_API_KEY", "OPENAI_API_KEY"}
        & os.environ.keys(),
        "Wrong host",
    )
    identity = pinned()
    if sys.argv[1] == "blind-smoke":
        smoke()
    else:
        require(sys.argv[1] == "blind", "Unknown mode")
        folder = os.open(RESULTS, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
            blind(identity)
        finally:
            os.close(folder)
    print("CLEAN")
