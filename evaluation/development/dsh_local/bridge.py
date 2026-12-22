#!/usr/bin/python3 -IB
"""Single-turn local reader for the offline dsh diagnostic. Never forwards arbitrary CLI args."""

import json
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

MAX = 131072


def client():
    # This file is copied into the private temporary dsh home next to the Unix socket.
    data = sys.stdin.buffer.read(MAX + 1)
    if len(data) > MAX:
        return 1
    request = json.dumps([sys.argv[1:], json.loads(data)], ensure_ascii=False).encode()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(210)
        sock.connect(str(Path(__file__).with_name("reader.sock")))
        sock.sendall(request + b"\n")
        reply = sock.makefile("rb").readline(MAX + 1)
    if not reply or len(reply) > MAX:
        return 1
    sys.stdout.buffer.write(reply)
    return 0


class Reader:
    def __init__(self, repo, executable, mode, task, head, revision):
        if mode not in {"original", "lexical", "atlas-required"}:
            raise ValueError("Unknown retrieval policy")
        self.mode = mode
        self.repo = repo
        self.executable = executable
        self.expected = dict(task=task, max_bytes=3800, details=True)
        self.args = ["dsh-recall"]
        if mode != "original":
            self.args += ["--host-json", "--retrieval", mode]
            self.expected["check_root"] = "tests"
        self.head, self.revision = head, revision
        self.memory = None
        self.delivered = False
        self.details = 0

    def _invoke(self, args, data):
        keys = ["PATH", "HOME", "LANG", "CAIRN_CONFIG", "CAIRN_DSN"]
        if self.mode == "atlas-required" and args == self.args:
            keys += [
                "CAIRN_ATLAS_ROOT",
                "CAIRN_ATLAS_PYTHON",
                "CAIRN_ATLAS_DSN",
                "CAIRN_MILVUS_URI",
                "CAIRN_MILVUS_COLLECTION",
                "HF_HOME",
                "CUDA_VISIBLE_DEVICES",
            ]
        clean = {k: os.environ[k] for k in keys if k in os.environ}
        clean.update(PYTHONDONTWRITEBYTECODE="1", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        out = subprocess.run(
            [self.executable, *args],
            cwd=self.repo,
            env=clean,
            capture_output=True,
            input=json.dumps(data).encode(),
            timeout=205,
            check=False,
        )
        if out.returncode:
            raise RuntimeError(f"{self.mode} local reader failed (rc={out.returncode})")
        return json.loads(out.stdout)

    def handle(self, args, data):
        if args == self.args and not self.memory and data == self.expected:
            result = self._invoke(self.args, self.expected)
            info = result if self.mode == "original" else result["memory"]
            if (info["project"], info["head"], info["revision"]) != (
                "django",
                self.head,
                self.revision,
            ):
                raise ValueError("Wrong project, head or projection")
            if self.mode == "atlas-required" and info.get("indexed") != self.revision:
                raise ValueError("Stale Atlas snapshot")
            self.memory = info
            self.envelope = result
            return result
        if self.delivered and self.memory and args == ["dsh-read"] and self.details < 8:
            if type(data.get("offset")) is not int or data["offset"] < 0:
                raise ValueError("Invalid fragment offset")
            # Detail calls are restricted to this exact first turn. Cairn then rechecks
            # the working tree, projection, scope, reference versions and publication.
            for key in ("wiki", "evidence", "more"):
                for item in self.memory.get(key, []):
                    allowed = dict(
                        revision=self.revision,
                        snapshot=self.memory["snapshot"],
                        id=item.get("id", item.get("page_id")),
                        version=item.get("version", item.get("page_version")),
                        offset=data.get("offset"),
                    )
                    if "section_id" in item:
                        allowed["section_id"] = item["section_id"]
                    if allowed == data:
                        reply = self._invoke(["dsh-read"], data)
                        if (
                            reply["authority"] is not False
                            or reply["version"] != data["version"]
                        ):
                            raise ValueError("Wrong detail response")
                        self.details += 1
                        return reply
        raise ValueError("Unexpected reader request")


class Local(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            self.connection.settimeout(10)
            line = self.rfile.readline(MAX + 1)
            if len(line) > MAX:
                raise ValueError("Reader request exceeds local limit")
            ans = self.server.reader.handle(*json.loads(line))
            self.wfile.write(
                json.dumps(ans, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
            )
        except Exception as exc:
            self.server.failure = exc


@contextmanager
def bind_reader(home, reader):
    if home.stat().st_mode & 0o077:
        raise ValueError("Private temporary location required")
    path = home / "reader"
    shutil.copyfile(__file__, path)
    path.chmod(0o700)
    with socketserver.UnixStreamServer(str(home / "reader.sock"), Local) as server:
        server.reader = reader
        server.failure = None
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield path
        finally:
            server.shutdown()
            thread.join()
            if server.failure:
                raise server.failure


if __name__ == "__main__":
    raise SystemExit(client())
