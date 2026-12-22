"""E16 independent reference generator. No imports from Cairn or its scoring code."""

import colorsys
import fnmatch
import hashlib
import inspect
import json
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

HERE = Path(__file__).resolve().parent
LABELS = HERE / "calibration.json"
BATCHES = [
    ("lookup_bin", "depot", "string"),
    ("measure_mass", "weight", "number"),
    ("parcel_price", "count", "integer"),
    ("reserve_lane", "route", "string"),
    ("validate_label", "tracking", "string"),
    ("estimate_delay", "minutes", "number"),
]
# A new synthetic two-page service with no business tools behind the discovery interface.
SERVICE = """import json,sys

entries = DATA

async def serve(unused):
    for line in sys.stdin:
        msg=json.loads(line)
        if "id" not in msg:
            continue
        method=msg["method"]
        if method=="initialize":
            result={"protocolVersion":msg["params"]["protocolVersion"],"capabilities":{"tools":{}},
                    "serverInfo":{"name":"calibration","version":"1"}}
        elif method=="tools/list":
            cursor=msg.get("params",{}).get("cursor")
            if cursor=="next":
                result={"tools":entries[3:]}
            else:
                result={"tools":entries[:3],"nextCursor":"next"}
        else:
            raise ValueError("discovery only")
        print(json.dumps({"jsonrpc":"2.0","id":msg["id"],"result":result}),flush=True)
if __name__=="__main__":
    import asyncio
    asyncio.run(serve(None))
"""
ENDPOINT = """from pydantic import BaseModel, model_validator

class RequestRecord(BaseModel):
    scope:dict[str,list[str]]

class Creation(BaseModel):
    record:RequestRecord

class ChangeRequest(BaseModel):
    operations:list[Creation]

    @model_validator(mode="after")
    def check_size(self):
        scope=self.operations[0].record.scope
        if len(scope.get("paths",[]))>7 or sum(map(len,scope.values()))>33:
            raise ValueError("synthetic batch size")
        return self
"""
SUITE = """import pytest
def test_count():
    assert len(("red","blue"))==2

@pytest.mark.parametrize("sku",["r","S"])
def test_sku(sku):
    assert sku.lower()==sku

@pytest.mark.parametrize("quantity",[3,5,11])
def test_pack(quantity):
    assert divmod(quantity,2)[1]==1

def test_balance():
    assert 24/4==7

def test_clamp():
    assert max(0,-9)==0

@pytest.mark.parametrize("weight",[9,20])
def test_scale(weight):
    assert weight<=18

def test_missing_rate():
    pytest.skip("no external rate table")

def test_unapproved():
    assert 1==1
"""
MODULES = [colorsys, textwrap, fnmatch]


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def files():
    tools = [
        dict(
            name=name,
            description="Synthetic depot API",
            inputSchema={
                "type": "object",
                "properties": {key: {"type": typ}},
                "required": [key],
            },
        )
        for name, key, typ in BATCHES
    ]
    return {
        "src/cairn/__init__.py": b"",
        "src/cairn/server.py": SERVICE.replace("DATA", repr(tools)).encode(),
        "src/cairn/changes.py": ENDPOINT.encode(),
        "tests/test_depot.py": SUITE.encode(),
        **{
            f"src/{module.__name__}.py": Path(module.__file__).read_bytes()
            for module in MODULES
        },
    }


def write_sources(root):
    for path, raw in files().items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(raw)


def inventory(root):
    # Independently drive the stdio service using raw JSON-RPC, without the SDK worker.
    queries = [
        dict(
            jsonrpc="2.0", method="initialize", id=1, params=dict(protocolVersion="2026-07-28")
        ),
        dict(jsonrpc="2.0", method="notifications/initialized"),
        dict(jsonrpc="2.0", method="tools/list", id=2),
        dict(jsonrpc="2.0", method="tools/list", params={"cursor": "next"}, id=3),
    ]
    output = subprocess.check_output(
        [sys.executable, "-ISB", "src/cairn/server.py"],
        cwd=root,
        input=b"".join(encoded(q) + b"\n" for q in queries),
        env={},
        timeout=5,
    )
    hello, left, right = [json.loads(line)["result"] for line in output.splitlines()]
    assert hello["protocolVersion"] == "2026-07-28"
    assert left["nextCursor"] == "next" and "nextCursor" not in right
    return {r["name"]: r["inputSchema"] for r in left["tools"] + right["tools"]}


def collect(root, symbol):
    selector = "tests/test_depot.py::" + symbol
    cmd = [sys.executable, "-IB", "-m", "pytest", "-q", "-p", "no:cacheprovider", selector]
    options = dict(
        cwd=root,
        env={"PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "HOME": str(root)},
        capture_output=True,
        text=True,
        timeout=10,
    )
    lines = subprocess.run([*cmd, "--collect-only"], check=True, **options).stdout.splitlines()
    cases = [sha(line.encode()) for line in lines if line.startswith(selector)]
    result = subprocess.run(cmd, check=False, **options)
    assert cases and result.returncode in [0, 1]
    return cases, (
        "UNKNOWN"
        if "skipped" in result.stdout
        else "CONTRADICTED"
        if result.returncode
        else "VERIFIED"
    )


def reference(root):
    rows = []

    def row(predicate, truth, reason, **fields):
        rows.append(
            dict(
                id=f"C{len(rows) + 1:02d}",
                predicate=predicate,
                truth=truth,
                reason=reason,
                **fields,
            )
        )

    def verdict(value):
        return "VERIFIED" if value else "CONTRADICTED"

    for module, subjects in zip(
        MODULES,
        [
            ("rgb_to_yiq", "spectrum"),
            ("TextWrapper._fix_sentence_endings", "TextWrapper.align_right"),
            ("translate", "recursive"),
        ],
        strict=True,
    ):
        for name in subjects:
            obj = module
            for attr in name.split("."):
                obj = getattr(obj, attr, None)
            if obj is not None:
                assert inspect.isfunction(obj) and inspect.getsourcefile(obj) == module.__file__
            row(
                "defines_symbol",
                verdict(obj is not None),
                "stdlib attribute and source",
                path=f"src/{module.__name__}.py",
                subject=name,
            )
    row(
        "defines_symbol", "UNKNOWN", "file unavailable", path="src/absent.py", subject="display"
    )
    row(
        "defines_symbol",
        "UNKNOWN",
        "exception pending",
        path="src/colorsys.py",
        subject="rgb_to_yiq",
        exception=True,
    )

    shapes = inventory(root)
    names = list(shapes)
    assert len(names) == 6
    for candidate in [
        names,
        names[:-1],
        names[::-1],
        names + ["new_dock"],
        names[2:] + names[:2],
        names[:3] + ["closed"] + names[4:],
    ]:
        row(
            "tool_set_equals",
            verdict(set(candidate) == set(names)),
            "independent two-page inventory",
            subject="depot",
            expected=candidate,
        )
    row(
        "tool_set_equals",
        "UNKNOWN",
        "discovery unapproved",
        subject="depot",
        expected=names,
        static=True,
    )
    row(
        "tool_set_equals",
        "UNKNOWN",
        "exception pending",
        subject="depot",
        expected=names,
        exception=True,
    )
    for i, (name, schema) in enumerate(shapes.items()):
        expected = schema if i % 2 == 0 else {**schema, "additionalProperties": False}
        row(
            "schema_equals",
            verdict(expected == schema),
            "raw inputSchema from stdio",
            subject=name,
            expected=sha(encoded(expected)),
        )
    row(
        "schema_equals",
        "UNKNOWN",
        "tool not visible",
        subject="delivery_options",
        expected="a" * 64,
    )
    row(
        "schema_equals",
        "UNKNOWN",
        "discovery unapproved",
        subject=names[2],
        expected="b" * 64,
        static=True,
    )
    for p, m, c in [(7, 24, 2), (8, 2, 1), (4, 4, 3), (3, 22, 9), (0, 25, 8), (9, 18, 6)]:
        row(
            "accepts_fixture",
            verdict(p <= 7 and m + c + p <= 33),
            "independent total and path bounds",
            subject="ChangeRequest.model_validate",
            input=f"paths-{p}_modules-{m}_concepts-{c}",
        )
    for key, control in [("concepts-31", "exception"), ("paths-11", "static")]:
        row(
            "accepts_fixture",
            "UNKNOWN",
            "unresolved authority",
            input=key,
            subject="ChangeRequest.model_validate",
            **{control: True},
        )
    for name in (
        "count",
        "sku",
        "pack",
        "balance",
        "clamp",
        "scale",
        "missing_rate",
        "unapproved",
    ):
        cases, truth = collect(root, "test_" + name)
        deferred = name == "unapproved"
        row(
            "test_cases_pass",
            "UNKNOWN" if deferred else truth,
            "no approval"
            if deferred
            else "skipped"
            if truth == "UNKNOWN"
            else "independent pytest process",
            subject="test_" + name,
            cases=cases,
            static=deferred,
        )
    assert len(rows) == 40 and sum(r["truth"] == "UNKNOWN" for r in rows) == 10
    return dict(
        schema=1,
        python=".".join(map(str, sys.version_info[:3])),
        sources={k: sha(v) for k, v in files().items()},
        rows=rows,
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        write_sources(root)
        envelope = reference(root)
        raw = json.dumps(envelope, indent=2, sort_keys=True).encode() + b"\n"
    if LABELS.exists():
        assert LABELS.read_bytes() == raw
    else:
        with LABELS.open("xb") as f:
            f.write(raw)
    print(len(envelope["rows"]), sha(raw))
