"""Framed private IPC, no provider settings or persisted bodies."""

import json
import os
import sys
from pathlib import Path

from cloud.codex.p15 import identity
from cloud.codex.p15.gate import no_duplicates
from evaluation.development.flash.construction.trial.base import encode
from evaluation.development.flash.construction.trial.ledger import require

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
PATH = "/usr/local/bin:/usr/bin:/bin"
MAX_FRAME = 32 * 1024 * 1024


def clean():
    return dict(
        PATH=PATH,
        LANG="C.UTF-8",
        HOME=os.environ["HOME"],
        **{
            k: os.environ[k]
            for k in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY")
            if k in os.environ
        },
    )


def send(data, output=None):
    raw = encode(data).encode() + b"\n"
    require(len(raw) <= MAX_FRAME, "Frame too large")
    stream = output or sys.stdout.buffer
    stream.write(raw)
    stream.flush()


def receive(source=None):
    body = (source or sys.stdin.buffer).readline(MAX_FRAME + 1)
    require(0 < len(body) <= MAX_FRAME and body.endswith(b"\n"), "IPC closed")
    return json.loads(body, object_pairs_hook=no_duplicates)


def save(p, data):
    identity.exclusive(p, encode(data).encode())


def read(p):
    identity.check(p)
    return json.loads(p.read_bytes(), object_pairs_hook=no_duplicates)
