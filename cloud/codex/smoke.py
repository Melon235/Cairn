"""Exercise the disposable DB from the controller and deny it to a nested worker."""

import os
import socket
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import psycopg

from cairn.probes import sandbox, sandbox_prefix

WORKER = """
import os, socket, sys
from pathlib import Path
assert os.stat('/proc/self/ns/net').st_ino != int(sys.argv[1])
assert all(name == 'lo' for _, name in socket.if_nameindex())
assert not {'CAIRN_DSN', 'DEEPSEEK_API_KEY', 'OPENAI_API_KEY', 'POSTGRES_PASSWORD'} & os.environ.keys()
for path in ('/run/docker.sock', '/var/run/docker.sock', '/run/cairn-pg', '/run/cairn-report',
             '/home', '/workspace', '/root'):
    assert not Path(path).exists()
assert os.statvfs('/').f_flag & os.ST_RDONLY
with socket.socket() as client:
    client.settimeout(1)
    assert client.connect_ex(('127.0.0.1', int(sys.argv[2]))) != 0
"""


def main():
    if not __debug__:
        raise SystemExit("Assertions required")
    assert not {"DEEPSEEK_API_KEY", "OPENAI_API_KEY", "POSTGRES_PASSWORD"} & os.environ.keys()
    if sys.argv[1:] == ["--cloud"]:
        assert all(name == "lo" for _, name in socket.if_nameindex())
        for name in ("docker.sock", "cairn-pg", "cairn-report"):
            assert not (Path("/run") / name).exists()
    dsn = os.environ["CAIRN_DSN"]
    url = urlsplit(dsn)
    assert url.hostname == "127.0.0.1" and url.port and url.path == "/cairn_flash"
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        assert conn.execute("SELECT current_database(), 1").fetchone() == ("cairn_flash", 1)
        assert conn.info.server_version == 170008
    print("PostgreSQL 17.8 loopback query OK", flush=True)
    subprocess.run(
        [
            *sandbox_prefix(sandbox(Path.cwd())),
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
            "--remount-ro",
            "/",
            "/runtime/bin/python3.11",
            "-ISB",
            "-c",
            WORKER,
            str(os.stat("/proc/self/ns/net").st_ino),
            str(url.port),
        ],
        env={},
        check=True,
        timeout=10,
    )
    print(
        "Isolated worker OK: separate network, no DB, Docker, logs or secrets, read-only root"
    )


if __name__ == "__main__":
    main()
