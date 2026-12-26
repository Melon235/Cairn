"""Public calibration fixture. Exclude these requirements and variants from scoring."""

import hashlib

PATH = "sqlite_utils/order_flow.py"
STEPS = ("seed", "migrate", "upsert", "backup")
TASKS = (
    "Import orders using the sqlite-utils insert command and keep IDs unique.",
    "Add a fulfillment column with add-column without changing any existing units.",
    "Use upsert to change one order and add another. Permit an idempotent client retry.",
    "Back up the completed database and export the restored orders using rows.",
)
PREAMBLE = '''"""Exercise a public example through the installed sqlite-utils console command."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path


def invoke(*args, rows=None):
    binary = Path(sys.executable).with_name("sqlite-utils")
    data = json.dumps(rows).encode() if rows is not None else b""
    result = subprocess.run(
        [binary, *args], input=data, capture_output=True, check=True, timeout=15
    )
    return result.stdout
'''
IMPLEMENTATION = (
    """
def seed(path):
    rows = [{"id": 11, "units": 3}, {"id": 12, "units": 4}]
    invoke("insert", path, "orders", "-", "--pk", "id", rows=rows)
""",
    """
def migrate(path):
    invoke("add-column", path, "orders", "fulfillment", "text")
""",
    """
def upsert(path):
    rows = [
        {"id": 12, "units": 5, "fulfillment": "packed"},
        {"id": 13, "units": 1, "fulfillment": "held"},
    ]
    invoke("upsert", path, "orders", "-", "--pk", "id", rows=rows)
""",
    """
def backup(path):
    copy = path + ".restored"
    with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(copy)) as target:
        source.backup(target)
    sys.stdout.buffer.write(invoke("rows", copy, "orders"))
""",
)


def solution(stage, fault=None):
    code = PREAMBLE + "".join("\n" + chunk for chunk in IMPLEMENTATION[:stage])
    if fault == "changed_units":
        assert stage == 2
        code += '    invoke("upsert", path, "orders", "-", "--pk", "id", rows=[{"id": 11, "units": 0}])\n'
    if fault != "missing_entry":
        code += f'\n\nif __name__ == "__main__":\n    {STEPS[stage - 1]}(sys.argv[1])\n'
    return code.encode()


def manifest():
    return {f"{stage}.py": solution(stage) for stage in range(1, 5)}


def fingerprint():
    return hashlib.sha256(b"\0".join(manifest().values())).hexdigest()
