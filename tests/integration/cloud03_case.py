"""Exercise the original Yard fixtures through the Cloud IPC preflight, synthetic only."""

import json
import os
import socket
import tempfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15 import gate, session
from cloud.codex.p15.identity import ROOT
from evaluation.development.flash.construction.trial import base, host, ledger, tickets

from . import dsh_yard_host_case as yard


@pytest.fixture
def receipts(monkeypatch):
    assert not ROOT.exists()
    assert not {"DEEPSEEK_API_KEY", "OPENAI_API_KEY", "HTTPS_PROXY"} & os.environ.keys()
    assert not any(
        Path(p).exists() for p in ("/run/docker.sock", "/run/cairn-report", "/run/cairn-pg")
    )
    assert all(name == "lo" for _, name in socket.if_nameindex())
    signing = Ed25519PrivateKey.generate()  # Disposable test identity, never serialized.
    seen = []

    def launch(state, folder, dsh, before, lease_path, *, port):
        lease = json.loads(lease_path.read_bytes())
        assert lease["transport"] == "loopback"
        slot = ledger.SCHEDULE[lease["position"] - 1]
        prompt = tickets.prompt(slot["feature"], slot["stage"])
        assert state[-1]["prompt"] == prompt
        assert state[-1]["synthetic"] and "DEEPSEEK_API_KEY" not in state[-2]
        assert "NODE_OPTIONS" not in state[-2]
        relay = gate.Gate(
            folder / "relay",
            signing,
            lease,
            slot,
            prompt,
            lease["contract"],
            gate.Loopback(port),
        )
        with tempfile.TemporaryDirectory(dir="/tmp") as folder_name:
            path = Path(folder_name) / "ipc"
            state[-1].update(channel=str(path), grant=base.digest(relay.grant))
            with gate.channel(relay, path):
                after, raw = session.launch(state, folder, dsh, before, lease_path, port=port)
        bill = relay.reconcile(raw)
        seen.append(bill)
        print("Checked relay", lease["attempt"], bill["requests"], bill["lost"], flush=True)
        return after, raw

    monkeypatch.setattr(host, "launch", launch)
    return seen


def test_recovery(tmp_path, receipts):
    yard.test_unanswered_then_wrong_answer_advances(tmp_path)
    assert [r["lost"] for r in receipts] == [True, False]
    assert receipts[0]["cost_nusd"] == ledger.CAP
    assert [r["requests"] for r in receipts] == [1, 2]


def test_all_twelve(tmp_path, monkeypatch, receipts):
    yard.test_serial_quantity_rehearsal(tmp_path, monkeypatch)
    assert len(receipts) == 12 and all(r["requests"] == 5 and not r["lost"] for r in receipts)
    assert sum(r["cost_nusd"] for r in receipts) == 12 * 184500
