"""Exercise only installed commands. Emit enumerated results, never application I/O."""

import hashlib
import http.client
import importlib
import importlib.metadata
import json
import os
import select
import sqlite3
import subprocess
import sys
from contextlib import closing, contextmanager
from pathlib import Path


class Difference(Exception):
    pass


def check(label, actual, wanted):
    if type(actual) is not type(wanted) or actual != wanted:
        raise Difference(label)


def rows(query, path="store.db"):
    with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
        return db.execute(query).fetchall()


class Client:
    def __init__(self, name):
        self.exe = Path(sys.executable).with_name(name)
        self.calls = 0
        self.entries = set()

    def command(self, *args):
        self.calls += 1
        return [self.exe, *map(str, args)]

    def cli(self, *args, code=0, label="EXIT"):
        self.entries.add(args[0])
        result = subprocess.run(
            self.command(*args),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15,
        )
        if (
            args[0] == self.expected
            and result.returncode == 2
            and not result.stdout
            and f"No such command '{args[0]}'.".encode() in result.stderr
        ):
            raise Difference("ABSENT")
        # A crash, startup failure, timeout or corrupt output never earns negative credit.
        if result.returncode not in {0, 1, 2} or b"Traceback" in result.stderr:
            raise RuntimeError("Broken executable")
        check(label, result.returncode, code)
        if code == 0:
            assert not result.stderr
        assert all(
            marker not in result.stdout + result.stderr
            for marker in [b"AMBER_SAMPLE", b"BRONZE_SAMPLE"]
        )
        return result.stdout

    @contextmanager
    def server(self):
        # Each opening starts a separate installed console process on isolated loopback.
        with subprocess.Popen(
            self.command("store.db"),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as child:
            try:
                assert select.select([child.stdout], [], [], 10)[0]
                line = child.stdout.readline(12)
                assert line.strip().isdigit()
                self.port = int(line)
                assert self.http("GET", "/health", initial=True)[1] == {"ok": True}
                yield self.http
                assert child.poll() is None
            finally:
                child.terminate()
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                    raise

    def http(
        self, method, path, data=None, headers=None, *, code=200, label="HTTP", initial=False
    ):
        request_headers = dict(headers or {})
        body = None
        if data is not None:
            body = json.dumps(data, ensure_ascii=False).encode()
            request_headers["Content-Type"] = "application/json"
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)) as conn:
            conn.request(method, path, body, headers=request_headers)
            res = conn.getresponse()
            raw = res.read(65537)
            assert len(raw) <= 65536 and res.status < 500
            if not initial:
                self.calls += 1
                entry = f"{method} {path.split('?')[0]}"
                missing = entry not in self.entries and entry == self.expected
                self.entries.add(entry)
                if missing and res.status in {404, 405} and code not in {404, 405}:
                    raise Difference("ABSENT")
            check(label, res.status, code)
            payload = json.loads(raw) if 200 <= res.status < 300 and raw else None
            return res.headers, payload


def judge(app, n, mode):
    # Test modules mounted on their own. No reference, mutants or source directory here.
    sys.path.insert(0, "/")
    from user_test import CASES

    assert __debug__ and not Path("/source").exists()
    application = importlib.import_module(app)
    path = Path(application.__file__).resolve()
    assert path.is_relative_to(sys.prefix)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == os.environ["MODULE_SHA256"]
    entries = json.loads(Path("/case.json").read_bytes())["entries"]
    assert len(entries) == n
    name = app.replace("_", "-")
    assert importlib.metadata.version("cairn-p18-" + name) == os.environ["DELIVERY_VERSION"]
    client = Client(name)
    assert client.exe.is_file()
    folder = Path("/tmp") / ("new" if mode == "fresh" else "data")
    if mode != "upgrade":
        folder.mkdir()
    os.chdir(folder)
    steps = {"prior": range(1, n), "upgrade": [n], "fresh": range(1, n + 1)}[mode]
    for step in steps:
        begin = client.calls
        client.entries.clear()
        client.expected = entries[step - 1]
        try:
            CASES[app](client, step)
        except Difference as exc:
            if step != n or mode == "prior" or client.expected not in client.entries:
                raise RuntimeError("Earlier milestone regressed") from None
            return {"result": exc.args[0], "calls": client.calls}
        assert client.calls > begin and client.expected in client.entries
    return {"result": "PASS", "calls": client.calls}


if __name__ == "__main__":
    os.umask(0o077)
    try:
        report = judge(sys.argv[1], int(sys.argv[2]), sys.argv[3])
    except Exception as exc:
        # This channel is restricted to test control information.
        import traceback

        frames = [
            line
            for frame, line in traceback.walk_tb(exc.__traceback__)
            if frame.f_code.co_filename in {"/judge.py", "/user_test.py"}
        ]
        print(json.dumps(dict(result="BROKEN", fault=type(exc).__name__, frames=frames)))
    else:
        print(json.dumps(report))
