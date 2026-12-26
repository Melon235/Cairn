"""Independent saturation, redaction and launch boundary tests, never a paid client."""

import json
import os
import socket
import threading
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15 import claim, gate, identity, tls
from cloud.codex.p15b import audit, batch, provider, registry
from cloud.codex.p15b.attest import once, status
from cloud.codex.p15b.common import read, save
from cloud.codex.p15b.recount import recount_bundle
from evaluation.development.flash.construction.trial import ledger, tickets
from evaluation.development.flash.construction.trial.base import baseline, digest, tree_hash
from tests.unit.test_yard_trial import sample

from .p15b_case import FIXTURE, endpoint
from .p15b_case import example as example


@pytest.fixture(autouse=True)
def deny_credentials():
    assert (
        not {"DEEPSEEK_API_KEY", "OPENAI_API_KEY", "HTTPS_PROXY", "CAIRN_DSN"}
        & os.environ.keys()
    )
    assert not identity.ROOT.exists()


@pytest.mark.parametrize(
    "currency,value,expected",
    [
        ("USD", "10.00", True),
        ("USD", "9.99", False),
        ("CNY", "66.66", False),
        ("CNY", "66.67", True),
        ("other", "1000", False),
        ("USD", "Infinity", False),
    ],
)
def test_conservative_coverage(currency, value, expected):
    r = dict(is_available=True, balance_infos=[dict(currency=currency, total_balance=value)])
    assert once.enough(r) == expected
    r["is_available"] = False
    assert not once.enough(r)


def test_receipt_binds_identity_and_time(tmp_path, monkeypatch):
    monkeypatch.setattr(identity, "ROOT", tmp_path / "private")
    identity.initialize()
    parent, desc = identity.local()
    monkeypatch.setattr(registry, "authority", lambda: desc["public"])
    path = identity.ROOT / "reports" / once.NAME
    with pytest.raises(FileNotFoundError):
        once.verify()
    record = claim.signed(once.statement(int(time.time()), True, True), parent)
    save(path, record)
    assert once.verify() == digest(record)
    assert status.status(identity.ROOT) == {"state": "UNUSED"}
    record["payload"]["sufficient"] = False
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError):
        once.verify()


def test_full_ledger_and_portable_cost(tmp_path):
    key = Ed25519PrivateKey.generate()
    record = registry.create(key.public_key().public_bytes_raw().hex())
    book = ledger.Journal(tmp_path / "journal", "official")
    marker = "e" * 40
    start = "d" * 40
    activation = claim.signed(provider.activation(start, record, marker), key)
    confirmation = dict(
        commit=marker,
        marker=claim.signed(
            dict(registration=digest(record), parent=start, instance=digest("test")), key
        ),
    )
    tree = tree_hash(baseline())
    entries = []
    for i, slot in enumerate(ledger.SCHEDULE):
        arm = slot["arm"]
        for lost in [True, False] if i < 6 else [False]:
            contract = registry.binding(record, slot)
            lease = read(book.reserve(contract))
            raw = sample(arm, lease["previous_nusd"], lost=lost)
            raw.update(
                prior=tree,
                wall_ms=200,
                exposure=dict(bridge_ms=0),
                index=None if arm == "N" else dict(files=1024, ms=4),
                seed_reused=False,
            )
            raw["events"][0].update(body_sha256=digest(lease))
            patch = grade = None
            if not lost:
                raw["events"][1].update(reply_sha256=digest("reply"))
                patch = {}
                raw["patch"] = digest(patch)
                grade = dict(
                    before=tree,
                    after=tree,
                    minimum="unknown",
                    edits=[],
                    mutation="absent",
                    ci_ms=5,
                    gates=dict(
                        finished=False,
                        scope=True,
                        built=False,
                        public=False,
                        hidden=False,
                        regression=False,
                        mutation=False,
                    ),
                )
            row = book.settle(raw, grade)
            spec = dict(
                arm=arm,
                tools=ledger.tools(arm),
                prompt=tickets.prompt(slot["feature"], slot["stage"]),
            )
            grant = claim.signed(
                dict(
                    lease=digest(lease),
                    route=tls.ENDPOINT,
                    version=gate.VERSION,
                    spec=digest(spec),
                ),
                key,
            )
            proofs = {"grant": grant}
            proofs["1.hold"] = claim.signed(
                dict(
                    grant=digest(grant),
                    step="hold",
                    n=1,
                    body=digest(lease),
                    reserve=ledger.CAP,
                    ceiling=lease["previous_nusd"] + ledger.CAP,
                ),
                key,
            )
            if lost:
                proofs["1.lost"] = claim.signed(
                    dict(grant=digest(grant), n=1, step="lost", upper=ledger.CAP), key
                )
            else:
                event = raw["events"][1]
                proofs["1.settled"] = claim.signed(
                    dict(
                        grant=digest(grant),
                        n=1,
                        step="settled",
                        charge=7800,
                        **{f: event[f] for f in ("reply_sha256", "model", "usage", "why")},
                    ),
                    key,
                )
            signature = claim.signed(
                dict(
                    registration=digest(record),
                    marker=marker,
                    row=digest(row),
                    proofs=digest(proofs),
                    patch=digest(patch),
                ),
                key,
            )
            entries.append(dict(receipt=row, proofs=proofs, patch=patch, signature=signature))
    completion = claim.signed(
        dict(
            registration=digest(record),
            commit=marker,
            state=book.state,
            entries=digest(entries),
        ),
        key,
    )
    bundle = dict(
        registration=digest(record),
        entries=entries,
        activation=activation,
        confirmation=confirmation,
        completed=completion,
    )
    save(tmp_path / "portable.json", bundle)
    summary = recount_bundle(read(tmp_path / "portable.json"), record, False)
    assert summary["accounting"]["upper_nusd"] == 6 * ledger.CAP + 72 * 7800
    assert summary["accounting"]["positions"] == 72 and summary["accounting"]["starts"] == 78
    assert summary["exact_p_B_N"] == 1
    with pytest.raises(ValueError):
        book.reserve("7" * 64)
    entries.pop()
    with pytest.raises(ValueError):
        audit.portable(bundle, record)
    print("72 POSITIONS 78 ATTEMPTS", flush=True)


def test_unbillable_stream_stops_before_retry(tmp_path, monkeypatch, example):
    root, head, record, key = example

    def too_many(handler, number, request):
        assert number == 1
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.end_headers()
        data = [
            dict(
                type="message_start",
                message=dict(model="deepseek-flash", usage=dict(input_tokens=1048577)),
            ),
            dict(
                type="message_delta",
                delta=dict(stop_reason="end_turn"),
                usage=dict(output_tokens=5),
            ),
            dict(type="message_stop"),
        ]
        handler.wfile.write("".join("data: " + json.dumps(x) + "\n\n" for x in data).encode())

    left, right = socket.socketpair()
    closed = []

    def serve():
        with left, left.makefile("rwb") as stream:
            try:
                provider.serve(stream, FIXTURE, head, record)
            except ValueError:
                closed.append(True)

    with endpoint(tmp_path, monkeypatch, too_many) as seen:
        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        with (
            right,
            right.makefile("rwb") as stream,
            pytest.raises(ValueError, match="Ambiguous exchange"),
        ):
            batch.run(stream, root, head, record, key)
        thread.join(10)
        assert closed == [True] and len(seen) == 1
    snapshot = status.status(root)
    assert snapshot["attempts"] == 1 and snapshot["open_ceiling_nusd"] == ledger.CAP
    assert snapshot["open_lease"] and not (root / "batch" / "receipts.json").exists()
    print("BUDGET CLOSED", flush=True)


def test_missing_balance_never_arms(tmp_path, monkeypatch, example):
    import sys

    from cloud.codex.p15b import entry

    root, head, record, _ = example
    monkeypatch.setattr(sys, "argv", ["entry", "--execute", head, digest(record)])
    monkeypatch.setattr(provider, "request", lambda *a: pytest.fail("Unexpected network"))
    monkeypatch.setattr(batch, "run", lambda *a: pytest.fail("Unexpected batch"))
    with pytest.raises(FileNotFoundError):
        entry.main()
    assert claim.remote() == head and not (root / "started").exists()


def test_private_receipt_without_account_repeat(tmp_path, monkeypatch):
    monkeypatch.setattr(identity, "ROOT", tmp_path / "state")
    identity.initialize()
    key, desc = identity.local()
    monkeypatch.setattr(registry, "authority", lambda: desc["public"])
    with endpoint(tmp_path, monkeypatch, lambda *a: pytest.fail("Unexpected POST")) as posts:
        auth, ok = once.check_only(FIXTURE)
        assert auth and ok and posts == []
    statement = once.statement(int(time.time()), auth, ok)
    report = claim.signed(statement, key)
    save(identity.ROOT / "reports" / once.NAME, report)
    monkeypatch.setattr(provider, "request", lambda *a: pytest.fail("Second GET"))
    assert once.verify() == once.verify() == digest(report)
    assert set(statement) == {"purpose", "basis", "checked_utc", "authenticated", "sufficient"}
