"""Exercise the complete P1.7 test module on the replicated implementation."""

from contextlib import contextmanager
from pathlib import Path

import pytest

from cloud.codex.p15b.common import ROOT

from .broker import running
from .recovery import Replicated


@contextmanager
def replicated():
    with running() as instance:
        yield instance.client


@pytest.fixture(autouse=True)
def implementation(request, monkeypatch):
    # Supply just the implementation interfaces. Keep every fixture and assertion,
    # including the inherited P1.6 loss, quota, receipt and no-resend controls.
    module = request.module
    assert Path(module.__file__).resolve() == ROOT / "tests/integration/p17_limits.py"
    monkeypatch.setattr(module, "witness", replicated)
    monkeypatch.setattr(module, "Fenced", Replicated)
