"""Rebuild every accepted Git prefix using a bare repository and a private index.

The client makes real work trees and captures their commits. Here no
submitted content is checked out, imported or run. Names and bytes come from
the sealed seeds, registered tickets and the independently read receipts.
"""

import re
import subprocess
import tempfile
from pathlib import Path

from . import packet
from .core import exact, need, raw, sha


class Archive:
    def __init__(self, work):
        self.work = work
        self.env = dict(
            PATH="/usr/bin:/bin",
            HOME=str(work),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL="/dev/null",
            GIT_TERMINAL_PROMPT="0",
            GIT_NO_REPLACE_OBJECTS="1",
            LC_ALL="C",
        )
        for role in ("AUTHOR", "COMMITTER"):
            self.env[f"GIT_{role}_NAME"] = "P21"
            self.env[f"GIT_{role}_EMAIL"] = "offline@example.invalid"
        self.git("init", "-q", "--bare", "--object-format=sha1", "--template=", ".")
        self.count = 0
        self.head = None

    def git(self, *args, stdin=b""):
        # Do not inherit the caller's repositories, object databases or helpers.
        return (
            subprocess.run(
                ["git", *args],
                input=stdin,
                cwd=self.work,
                env=self.env,
                check=True,
                capture_output=True,
                timeout=20,
            )
            .stdout.strip()
            .decode("ascii")
        )

    def commit(self, changed, message):
        index = bytearray()
        for name, text in sorted(changed.items()):
            need(
                re.fullmatch(
                    r"(?:app/(?:examples/)?[a-z][a-z0-9_]*\.py|app/pyproject\.toml|check/(?:test_entry\.py|ticket\.json|example\.json)|\.cairn/project\.yaml)",
                    name,
                ),
                "INDEX_PATH",
            )
            obj = self.git("hash-object", "-w", "--stdin", stdin=text.encode())
            index.extend(f"100644 {obj}\t{name}\0".encode("ascii"))
        self.git("update-index", "-z", "--index-info", stdin=bytes(index))
        tree = self.git("write-tree")
        date = f"@{1700000000 + self.count} +0000"
        self.env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
        parent = ["-p", self.head] if self.head else []
        self.head = self.git(
            "commit-tree", tree, *parent, stdin=(message + "\n").encode("ascii")
        )
        self.count += 1
        return self.head

    def step(self, cell, source, record):
        line, k, arm = cell["line"], cell["step"], cell["arm"]
        ticket = source.ticket(line, k)
        path = "app/" + ticket["app"] + ".py"
        update = {
            packet.MANIFEST: ticket["build"],
            packet.CHECK: ticket["check"],
            "check/ticket.json": raw(
                dict(contract=ticket["contract"], example=ticket["visible_example"])
            ).decode()
            + "\n",
        }
        if k == 1:
            exact(self.count, 0)
            self.commit(source.initial(line), "Initial state")
            if arm != "N":
                project = f"run{line}{arm.lower()}"
                update[".cairn/project.yaml"] = (
                    raw(dict(project_id=project, policy_version=1)).decode() + "\n"
                )
        exact(self.count, 2 * k - 1, "ANCESTRY")
        previous = self.git("rev-parse", f"{self.head}:{path}")
        exact(
            previous,
            self.git("hash-object", "--stdin", stdin=self.blob(previous, ticket["before"])),
        )
        exact(self.commit(update, f"Requirements {k}"), record["base"], "BASE_COMMIT")
        exact(
            self.commit(record["script"], f"Delivery {k}"), record["commit"], "DELIVERY_COMMIT"
        )
        exact(self.git("rev-list", "--count", self.head), str(2 * k + 1), "ANCESTRY")

    def blob(self, name, expected):
        data = subprocess.run(
            ["git", "cat-file", "blob", name],
            stdin=subprocess.DEVNULL,
            cwd=self.work,
            env=self.env,
            check=True,
            capture_output=True,
            timeout=20,
        ).stdout
        exact(sha(data), expected, "PREVIOUS_APP")
        return data


def verify(source, cells, deliveries):
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        archives = {}
        for cell, record in zip(cells, deliveries, strict=True):
            key = cell["line"], cell["arm"]
            if key not in archives:
                where = Path(tmp) / str(len(archives))
                where.mkdir(mode=0o700)
                archives[key] = Archive(where)
            archives[key].step(cell, source, record)
        count = 0
        for store in archives.values():
            store.git("fsck", "--strict", "--no-reflogs", store.head)
            count += store.count
        exact(count, 2 * len(cells) + len(archives))
        return count
