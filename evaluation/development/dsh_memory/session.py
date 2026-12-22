"""Read-only host integration and paired self-check instrumentation."""

import importlib.util
import json
import posixpath
import re
import subprocess
import sys
from collections import Counter

from common import PLUGIN, ROOT, RUNNER, J, W, derived, guard, task
from runtime import command as original_command
from runtime import read, sha, stamp, tree, write


def load_module(name):
    path = RUNNER / (name + ".py")
    assert not path.is_symlink() and path.read_bytes() == derived()[path.name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def command(repo, channel, assisted, name):
    args = original_command(repo, channel, assisted, name)
    mounts = [(RUNNER / "events.py", "/lab/events.py")]
    if assisted:
        mounts.extend(
            (J / file, "/plugin/" + file)
            for file in PLUGIN
            if file not in {"index.mjs", "package.json", "install.mjs", "report.mjs"}
        )
    for file, dest in mounts:
        assert file.is_file() and not file.is_symlink()
        args[args.index("--network") : args.index("--network")] = ["-v", f"{file}:{dest}:ro"]
    return args


def reader(q, command, payload):
    assert q in ("22025", "22040") and command in ("dsh-recall", "dsh-read", "dsh-identify")
    home = W / "cases" / q
    pg = read(W / "pg.json")["pg"]
    assert pg.startswith("postgresql://postgres:") and "@127.0.0.1:" in pg
    env = {
        "HOME": str(W / "empty"),
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "CAIRN_CONFIG": str(home / "private/config.json"),
        "CAIRN_DSN": pg + "dsh_source_" + q,
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    proc = subprocess.run(
        [ROOT / ".venv/bin/python", "-I", "-B", "-m", "cairn.cli", command],
        cwd=home / "base",
        env=env,
        input=json.dumps(payload).encode(),
        capture_output=True,
        timeout=59,
    )
    if proc.returncode:
        raise RuntimeError("local reader failed")
    result = json.loads(proc.stdout)
    if command == "dsh-recall":
        assert (
            result["project"] == "django"
            and result["head"] == read(home / "origin.json")["start"]
        )
        assert result["revision"] == read(home / "material.json")["revision"]
        # Match the native opt-in dotted test labels before checking the provider envelope.
        result = json.loads(
            subprocess.check_output(
                [
                    "node",
                    "--input-type=module",
                    "-e",
                    """import { addLabels } from "./verification.mjs";
             import {readFileSync} from "node:fs";
             console.log(JSON.stringify(addLabels(JSON.parse(readFileSync(0,"utf8")))));""",
                ],
                input=proc.stdout,
                cwd=J,
                env=env,
                timeout=8,
            )
        )
    return result


def recall_request(prompt):
    return dict(task=prompt, max_bytes=3800, details=True)


def address(memory):
    return {
        (
            r.get("id", r.get("page_id")),
            r.get("version", r.get("page_version")),
            r.get("section_id"),
        )
        for key in ("evidence", "wiki", "more")
        for r in memory.get(key, [])
    }


def digest_trees(repo):
    def digest(sub):
        paths = tree(repo / sub)
        return stamp({k: v for k, v in paths.items() if k.endswith(".py")})

    return digest("django"), digest("tests")


def content_size(text):
    if isinstance(text, str):
        return len(text.encode())
    if isinstance(text, list):
        return sum(
            len(b.get("text", "").encode())
            for b in text
            if isinstance(b, dict) and b.get("type") == "text"
        )
    return 0


class Wire:
    """Track tool display carriage in both arms. No tool arguments or call IDs on disk."""

    def __init__(self, memory):
        self.paths = {}
        self.events = {}
        self.metrics = []
        for pos, entry in enumerate(memory["evidence"], 1):
            for i, path in enumerate(entry.get("sources", []), 1):
                self.paths.setdefault(path, {})[f"E{pos}"] = i

    def add(self, payload):
        n = len(self.metrics) + 1
        sizes = Counter()
        for message in payload["messages"]:
            if not isinstance(message["content"], list):
                continue
            for block in message["content"]:
                if not isinstance(block, dict):
                    continue
                kind = block.get("type")
                if kind == "text":
                    text = block.get("text", "")
                    if text.startswith("Cairn project recall."):
                        sizes["memory"] += content_size(text)
                    continue
                if kind == "tool_use" and block["id"] not in self.events:
                    op = block["name"]
                    group = {
                        "read": "read",
                        "grep": "search",
                        "glob": "search",
                        "bash": "shell",
                        "edit": "write",
                        "write": "write",
                        "apply_patch": "write",
                        "str_replace_editor": "write",
                        "cairn_read": "detail",
                    }.get(op, "other")
                    args = block.get("input") or {}
                    if op == "str_replace_editor" and args.get("command") == "view":
                        group = "read"
                    linked = {}
                    if group in ("read", "write"):
                        location = args.get("file_path", args.get("path"))
                        if isinstance(location, str):
                            file = posixpath.normpath(posixpath.join("/work", location))
                            if file.startswith("/work/"):
                                linked = self.paths.get(file[6:], {})
                    self.events[block["id"]] = dict(
                        operation=len(self.events) + 1,
                        category=group,
                        issued_after=n - 1,
                        refs=list(linked),
                        source_index=linked,
                        results=0,
                        bytes=0,
                    )
                if kind == "tool_result":
                    row = self.events.get(block.get("tool_use_id"))
                    amount = content_size(block.get("content"))
                    sizes[row["category"] if row else "unknown"] += amount
                    if row and row.get("last") != n:
                        row.setdefault("error", bool(block.get("is_error")))
                        row.setdefault("first", n)
                        row["last"] = n
                        row["bytes"] += amount
                        row["results"] += 1
        self.metrics.append(dict(sizes))

    def summary(self):
        return dict(requests=self.metrics, displays=list(self.events.values()))


def node_metadata(path, lookup=False):
    return json.loads(
        subprocess.check_output(
            ["node", J / "report.mjs", path, *(["--lookup"] if lookup else [])],
            env={"HOME": str(W / "empty"), "PATH": "/usr/bin:/bin"},
            timeout=15,
        )
    )


def make_session():
    guard()
    host = load_module("host")
    host.command = command

    class Trial(host.Session):
        def __init__(self, folder, q, arm, meter=None):
            super().__init__(folder, q, arm == "B", task(q), meter)
            self.initial = digest_trees(self.repo)
            self.frozen = read(W / "cases" / q / "expected.json")
            self.observer = Wire(self.frozen)
            self.details = []
            self.trace_received = False

        def local(self, route, payload, data):
            if route == "/recall":
                import time

                assert self.assisted and not self.memory and not self.wire
                assert payload == recall_request(self.task) and self.fingerprint() == self.start
                started = time.monotonic()
                self.memory = reader(self.q, "dsh-recall", payload)
                self.recall_time = round(time.monotonic() - started, 3)
                assert self.memory == self.frozen and self.memory["head"] == self.info["start"]
                write(self.folder / "recall.json", self.memory)
                return host.compact(self.memory).encode()
            if route == "/detail":
                assert self.assisted and self.memory and self.wire
                key = payload.get("id"), payload.get("version"), payload.get("section_id")
                if (
                    key not in address(self.memory)
                    or payload.get("scope", {})
                    or payload.get("snapshot") != self.memory["snapshot"]
                    or payload.get("revision") != self.memory["revision"]
                    or stamp(tree(self.repo))
                    != read(W / "cases" / self.q / "input.json")["tree"]
                ):
                    self.details.append(dict(after=len(self.wire), state="rejected"))
                    return b"{}"
                result = reader(self.q, "dsh-read", payload)
                assert result["authority"] is False and result["version"] == key[1]
                raw = host.compact(result).encode()
                self.details.append(
                    dict(
                        after=len(self.wire),
                        state="returned",
                        bytes=len(raw),
                        offset=result["offset"],
                        next=result["next"],
                        total=result["total"],
                        version=key[1],
                        sha256=sha(raw),
                    )
                )
                return raw
            if route == "/trace":
                assert self.assisted and self.memory and not self.trace_received
                assert isinstance(payload, list) and len(payload) <= 50000
                assert all(
                    r.get("event") in {"recall", "request", "tool", "assistant", "end"}
                    for r in payload
                )
                path = self.folder / "trace.jsonl"
                with path.open("x") as f:
                    for row in payload:
                        f.write(host.compact(row) + "\n")
                self.trace_received = True
                return b"{}"
            if route == "/start":
                raw = super().local(route, payload, data)
                current = self.checks[int(raw) - 1]
                current["code"], current["tests"] = digest_trees(self.repo)
                return raw
            if route == "/end":
                current = self.checks[int(payload["id"]) - 1]
                assert "status" not in current
                current["code_end"], current["tests_end"] = digest_trees(self.repo)
                events = payload["events"]
                assert isinstance(events, dict) and len(events) < 60000
                assert all(
                    re.fullmatch(r"pass|skip|expected|unexpected|(?:fail|error):\w+", v)
                    for v in events.values()
                )
                current["events"] = {
                    k if re.fullmatch(r"[\w.<>-]{1,512}", k) else "other-" + sha(k.encode()): v
                    for k, v in events.items()
                }
                return super().local(route, payload, data)
            raise PermissionError

        def forward(self, handler, payload, data):
            if payload.get("thinking", {}).get("type") != "enabled":
                raise PermissionError
            self.observer.add(payload)
            super().forward(handler, payload, data)

        def execute(self, timeout):
            result = super().execute(timeout)
            result["code_start"], result["tests_start"] = self.initial
            result["code_end"], result["tests_end"] = digest_trees(self.repo)
            write(self.folder / "session.json", result)
            write(self.folder / "checks.json", self.checks)
            write(self.folder / "observations.json", self.observer.summary())
            write(self.folder / "detail.json", self.details)
            if self.trace_received:
                path = self.folder / "trace.jsonl"
                write(self.folder / "report.json", node_metadata(path))
                lookup = node_metadata(path, True)
                write(self.folder / "catalog.json", reader(self.q, "dsh-identify", lookup))
            return result

    return Trial, host


if __name__ == "__main__":
    if sys.argv[1:] != ["--self-test"]:
        sys.exit("Use --self-test")
    sample = {"evidence": [{"sources": ["pkg/src.py"]}]}
    w = Wire(sample)
    messages = [
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "a",
                    "name": "read",
                    "input": {"file_path": "pkg/src.py"},
                }
            ],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "a", "content": "demo"}],
        },
    ]
    w.add(dict(messages=[]))
    w.add(dict(messages=messages))
    w.add(dict(messages=messages))
    assert list(w.events.values())[0]["refs"] == ["E1"]
    assert list(w.events.values())[0]["bytes"] == 8
    assert "pkg/src.py" not in json.dumps(w.summary())
    assert "demo" not in json.dumps(w.summary())
    print("Symmetric result attribution and argument minimization OK")
