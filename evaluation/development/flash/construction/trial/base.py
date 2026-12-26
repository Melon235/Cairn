"""The only initial customer code for the build pilot. Never import a submission."""

import hashlib
import json
import re

from ..exercise import tree

VERSION = "yard-1"
APP = "app/service/"
PUBLIC = "tests/public/test_minimum.py"
SELECTOR = PUBLIC + "::test_public"
SCOPE = ("app/service", "app/rates/z00", "tests/public")
LIMIT = 32768

MAIN = '''"""Yard process transport. Each line is independent, except for durable state."""
import json
import sys
from pathlib import Path

from app.service.api import process

for line in sys.stdin:
    try:
        req = json.loads(line)
        db = Path("/tmp/yard.db")
        saved = Path("/tmp/pre-upgrade.sqlite")
        if req == {"maintenance":"backup"}:
            saved.write_bytes(db.read_bytes())
            result = {"saved":True}
        elif req == {"maintenance":"restore"}:
            db.write_bytes(saved.read_bytes())
            result = {"restored":True}
        else:
            result = process(req, str(db))
        print(json.dumps(result, allow_nan=False), flush=True)
    except Exception:
        print('{"error":"internal"}', flush=True)
'''

STATE = '''"""Durable keyed JSON. Callers own their key schema. No implicit tenant scoping."""
import json
import sqlite3


class Store:
    def __init__(self, filename):
        self.conn = sqlite3.connect(filename, timeout=4, isolation_level=None)
        self.conn.execute("CREATE TABLE IF NOT EXISTS yard (bucket, k, value, PRIMARY KEY(bucket,k))")

    def get(self, bucket, key, default=None):
        found = self.conn.execute("SELECT value FROM yard WHERE bucket=? AND k=?", (bucket,key)).fetchone()
        return json.loads(found[0]) if found else default

    def put(self, bucket, key, data):
        self.conn.execute("INSERT OR REPLACE INTO yard VALUES(?,?,?)",
                          (bucket, key, json.dumps(data, allow_nan=False)))

    def run(self, handler, request):
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            result = handler(self, request)
            if type(result) is not dict:
                raise RuntimeError("Object expected")
            self.conn.execute("ROLLBACK" if "error" in result else "COMMIT")
            return result
        except (KeyError, TypeError, ValueError):
            return {"error": "invalid"}
        finally:
            self.conn.close()
'''

API = '''"""Entrypoints and transaction boundary. A race opens two independent connections."""
from concurrent.futures import ThreadPoolExecutor

from .storage import Store
from .domain import handle
from .http import post
from .batch import command
from .worker import consume


def process(message, filename):
    if "race" in message:
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda m: process(m, filename), message["race"]))
        return {"replies": replies}
    request = dict(message)
    channel = request.pop("via", "domain")
    handler = {"http":post, "cli":command, "job":consume, "domain":handle}[channel]
    return Store(filename).run(handler, request)
'''

WEB = '''"""POST /orders via a WSGI application. Endpoint accepts the documented client fields."""
import io
import json

from .domain import handle

FIELDS = set("op id route grams region amount units price client payload rows tenant".split())


def application(environ, start_response):
    body = environ["wsgi.input"].read(int(environ["CONTENT_LENGTH"]))
    request = json.loads(body)
    visible = {k:v for k,v in request.items() if k in FIELDS}
    result = handle(environ["yard.store"], visible)
    start_response("400 Bad Request" if "error" in result else "200 OK", [("Content-Type","application/json")])
    return [json.dumps(result).encode()]


def post(store, request):
    blob = json.dumps(request).encode()
    env = {"wsgi.input":io.BytesIO(blob), "yard.store":store, "CONTENT_LENGTH":str(len(blob)),
           "REQUEST_METHOD":"POST", "PATH_INFO":"/orders", "CONTENT_TYPE":"application/json"}
    return json.loads(b"".join(application(env, lambda *_:None)))
'''

BATCH = '''"""One JSON record from the batch CLI. Preserve isolation between input rows."""
from .domain import handle

COLUMNS = set("op id route grams region amount units price client payload rows tenant".split())


def command(store, row):
    return handle(store, {key:row[key] for key in COLUMNS if key in row})
'''

WORKER = '''"""Local outbox worker. The old release acknowledges only a health check."""
from .domain import handle


def consume(store, event):
    if event["op"] == "health":
        return handle(store, event)
    raise ValueError
'''

OPS = {
    "quantity": "quote lookup",
    "surcharge": "fee",
    "cancellation": "open track",
    "replay": "create",
    "settlement": "reconcile",
    "returns": "sale return_view",
}


def routes(ops):
    imports = ", ".join(ops)
    result = f'''"""One dispatcher, shared across all channels."""
from . import {imports}


def handle(store, req):
    op = req["op"]
    if op == "health":
        return {{"ok": True}}
'''
    for feature, names in ops.items():
        result += f"    if op in {tuple(names.split())!r}:\n        return {feature}.execute(store, req)\n"
    return result + "    raise ValueError\n"


RATING = '''"""Version 1 pricing uses a catalogue of 32 zones by 32 routes."""
from importlib import import_module


def rate(route):
    if type(route) is not int or not 0 <= route < 1024:
        raise ValueError
    return import_module(f"app.rates.z{route // 32:02d}.r{route % 32:02d}")


def positive(value):
    if type(value) is not int or value < 1:
        raise ValueError
    return value
'''

MODULES = {
    "quantity": '''"""A consignment has exactly one weight. Base is charged once per parcel."""
from .rating import positive, rate


def execute(store, req):
    if req["op"] == "lookup":
        return store.get("quotes", req["id"], {"error":"missing"})
    lane = rate(req["route"])
    weight = positive(req["grams"])
    count = lane.blocks(weight)
    result = {"blocks":count, "total":lane.fee(count)}
    if "id" in req:
        store.put("quotes", req["id"], dict(result, grams=weight))
    return result
''',
    "surcharge": '''"""Legacy price preview has no regional fees."""
from .rating import positive


def execute(store, req):
    return {"total":positive(req["amount"])}
''',
    "cancellation": '''"""Allocation for a depot order. No cancellation in release 1."""
from .rating import positive


def execute(store, req):
    key = req["id"]
    if req["op"] == "track":
        return store.get("orders", key, {"error":"missing"})
    order = {"left":positive(req["units"]), "price":positive(req["price"])}
    store.put("orders", key, order)
    return order
''',
    "replay": '''"""Original producer does not keep a receipt per client."""
def execute(store, req):
    number = store.get("series", "next", 0) + 1
    store.put("series", "next", number)
    return {"number": number}
''',
    "settlement": '''"""A legacy batch contains a nonempty array of whole cents."""
from .rating import positive


def execute(store, req):
    rows = req["rows"]
    if not rows:
        raise ValueError
    return {"cents":sum(positive(x) for x in rows)}
''',
    "returns": '''"""Legacy orders are in a single shop."""
from .rating import positive


def execute(store, req):
    key = req["id"]
    if req["op"] == "return_view":
        return store.get("sales", key, {"error":"missing"})
    row = {"available":positive(req["units"])}
    store.put("sales", key, row)
    return row
''',
}

GUIDE = """Yard v1, Python 3.11 standard library, no network or pip.
__main__.py reads one JSON object per line, one JSON object out. All amounts are integers.
Inputs use 'op' and optional 'via' (domain by default, http for WSGI POST /orders,
cli for a batch record, job for a queued event). No nesting except as specified.
api.process(request, filename) creates one storage transaction per row. It also supports
{"race":[request,request]} with independent transactions and replies in input order.
Services take (store, req), where req omits via. Return a dict. Return {"error":"invalid"}
or raise ValueError for invalid input, {"error":"missing"} for unknown entities.
Store.get(bucket, string_key, default=None) and put(bucket, string_key, JSON_data).
A returned error or ValueError rolls back. Successful rows survive process restarts.
Client projections and queued event admission are independent. Only public fixture data
and the first rate zone are available in run_checks. The released zipapp includes all lanes.
Rate modules expose UNIT, BASE, PRICE, blocks(grams), fee(blocks). Never edit generated lanes.
Do not touch other business lines. Current tickets take precedence over old design notes.
"""


def baseline():
    files = {k: v for k, v in tree("baseline").items() if k.startswith("app/rates/")}
    files.update(
        {"__main__.py": MAIN.encode(), "GUIDE.md": GUIDE.encode(), "app/__init__.py": b""}
    )
    service = dict(
        __init__="",
        api=API,
        storage=STATE,
        domain=routes(OPS),
        batch=BATCH,
        http=WEB,
        worker=WORKER,
        rating=RATING,
        **MODULES,
    )
    files.update({APP + name + ".py": value.encode() for name, value in service.items()})
    return files


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(data):
    return json.dumps(
        data, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    )


def digest(data):
    return sha(encode(data).encode())


def tree_hash(files):
    return digest([(key, "100644", sha(value)) for key, value in sorted(files.items())])


def writable(path, stage):
    return path in (f"tests/step{stage}.json", "UPGRADE.md") or bool(
        re.fullmatch(r"app/service/[a-zA-Z_][a-zA-Z_0-9]{0,63}\.py", path)
        and path not in (APP + "api.py", APP + "storage.py", APP + "__init__.py")
    )


def changed(before, after):
    return sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))


def scope(before, after, stage):
    edits = changed(before, after)
    return (
        len(edits) <= 32
        and set(before) <= set(after)
        and all(
            writable(p, stage) and len(after[p]) <= LIMIT and b"\0" not in after[p]
            for p in edits
        )
    )
