"""Run and remove only this local, disposable experiment database."""

import hashlib
import json
import os
import secrets
import subprocess as sp
import sys
import time
from pathlib import Path

os.umask(0o077)
w = Path(os.environ["W"])
path = w / "pg.json"


def d(*args, env=None):
    return sp.check_output(["docker", *args], env=env, text=True, timeout=80).strip()


tag = "cairn-dsh-" + hashlib.sha256(str(w.resolve()).encode()).hexdigest()[:12]
assert os.environ.get("DOCKER_HOST", "unix://").startswith("unix://") and d(
    "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
).startswith("unix://")
if sys.argv[1] == "up":
    assert not path.exists() and not d("ps", "-a", "--filter", "label=cairn-task=" + tag, "-q")
    pw = secrets.token_hex(28)
    cid = d(
        "run",
        "--pull",
        "never",
        "--name",
        tag,
        "--label",
        "cairn-task=" + tag,
        "--restart",
        "no",
        "--detach",
        "--publish",
        "127.0.0.1::5432",
        "--env",
        "POSTGRES_PASSWORD",
        "--memory",
        "600m",
        "postgres:17.8-alpine",
        env={**os.environ, "POSTGRES_PASSWORD": pw},
    )
    port = d("port", cid, "5432/tcp")
    assert port.startswith("127.0.0.1:")
    path.write_text(
        json.dumps(dict(cid=cid, pg="postgresql://postgres:" + pw + "@" + port + "/"))
    )
    for _ in range(75):
        if (
            sp.run(
                [
                    "docker",
                    "exec",
                    cid,
                    "pg_isready",
                    "-q",
                    "-h",
                    "127.0.0.1",
                    "-U",
                    "postgres",
                ],
                timeout=4,
                stdout=sp.DEVNULL,
                stderr=sp.DEVNULL,
            ).returncode
            == 0
        ):
            print("dedicated database ready")
            break
        time.sleep(1)
    else:
        raise RuntimeError("pg startup timeout")
else:
    assert sys.argv[1] == "down"
    cid = json.loads(path.read_bytes())["cid"]
    assert d("inspect", "-f", '{{index .Config.Labels "cairn-task"}}', cid) == tag
    d("stop", "-t", "20", cid)
    d("rm", "-v", cid)
    assert not d("ps", "-a", "--filter", "label=cairn-task=" + tag, "-q")
    path.unlink()
    print("local test db removed")
