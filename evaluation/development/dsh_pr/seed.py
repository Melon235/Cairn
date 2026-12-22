"""Keep runtime connections outside the host profile, source checkout, and coding sandbox."""

import json
import os
import sys
import time
import traceback
from pathlib import Path

from psycopg import connect, sql

from cairn.binding import bind, load
from cairn.dsh_history import publish
from cairn.service import MemoryService

os.umask(0o077)
w = Path(os.environ["W"])
args = sys.argv[1:]
try:
    base = json.loads((w / "pg.json").read_bytes())["pg"]
    assert base.startswith("postgresql://postgres:") and "@127.0.0.1:" in base
    for q in args:
        assert q.isdigit()
        here = w / "cases" / q
        info = json.loads((here / "origin.json").read_bytes())
        name = "dsh_source_" + q
        config = here / "private/config.json"
        with connect(base + "postgres", autocommit=True) as cn:
            if not cn.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchall():
                cn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        if not config.exists():
            bind(config, here / "store", here / "base", "django", "dev")
        service = MemoryService(load(config), dsn=base + name)
        service.db.migrate()
        start = time.monotonic()
        print("Building", q, info["start"], flush=True)
        result = publish(service, "django", "tests", 1800)
        assert info["start"] == result["head"] and result["commits"] == 1800
        if not (here / "build.json").exists():
            (here / "build.json").write_text(
                json.dumps(result, sort_keys=True, indent=2) + "\n"
            )
        print(
            q,
            "created",
            result["created"],
            "total",
            result["files"],
            "batches",
            len(result["receipts"]),
            round(time.monotonic() - start, 1),
            flush=True,
        )
        repeat = publish(service, "django", "tests", 1800)
        assert (
            repeat["created"] == 0
            and not repeat["receipts"]
            and all(
                result[k] == repeat[k]
                for k in ("facts_sha256", "memory_revision", "files", "commits")
            )
        )
        records = service.read()
        verify = dict(
            head=result["head"],
            memory_revision=records.revision,
            facts_sha256=result["facts_sha256"],
            reimported=repeat["created"],
            records=len(records.view.applicable(records.code)),
            proposals=len(records.view.proposals),
        )
        assert (
            verify["records"] == result["files"]
            and verify["proposals"] == 0
            and records.revision == result["memory_revision"]
        )
        (here / "reimport.json").write_text(json.dumps(verify, sort_keys=True, indent=2) + "\n")
        print(q, "verified", verify, flush=True)
except Exception as e:
    print(
        type(e).__name__,
        getattr(e, "code", ""),
        [(Path(f.filename).name, f.lineno) for f in traceback.extract_tb(e.__traceback__)][
            -12:
        ],
    )
    sys.exit(1)
