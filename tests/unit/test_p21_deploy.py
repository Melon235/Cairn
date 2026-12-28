"""No VM, credential, private corpus or execution service is required here."""

from copy import deepcopy
from dataclasses import asdict

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p20.recovery import audit, state
from cloud.codex.p21 import core, deploy, detached
from cloud.codex.p21 import transfer as t
from evaluation.development.flash.construction.trial import ledger


def sample():
    code = {"dry": True}
    keys = [Ed25519PrivateKey.generate() for _ in range(2)]
    endpoints = [t.hello(role, code, k) for role, k in zip(t.ROLES, keys, strict=True)]
    peers = t.pairing(*endpoints, code)
    chain = []
    offer = t.offer("a" * 64, "b" * 64, "c" * 64)
    ready = t.ready(offer, "d" * 64)
    activation = t.release(offer, ready)
    restored = t.restored(activation, offer["trace"])
    for i, fields in enumerate([offer, ready, activation, restored]):
        chain.append(t.issue(keys[i % 2], peers, chain, t.STEPS[i], fields))
    return dict(
        contract=code,
        pair=peers,
        chain=chain,
        sent=0,
        physical=False,
        refusals=deepcopy(t.REFUSALS),
    )


def test_one_pair_accepts_once(tmp_path):
    package = sample()
    assert t.audit(package, {"dry": True}) == core.digest(package)
    directory = tmp_path / "isolated"
    directory.mkdir(mode=0o700)
    for op in ("apply", "release"):
        t.consume(directory, op, package["chain"][2])
        with pytest.raises(FileExistsError):
            t.consume(directory, op, sample()["chain"][2])


@pytest.mark.parametrize(
    "case",
    [
        "order",
        "cut",
        "excess",
        "peer",
        "signature",
        "reflection",
        "changed_binding",
        "replay",
        "version",
        "challenge",
        "physical",
        "refusals",
        "extra",
        "sent",
        "old_target",
        "receipt",
        "restore",
        "source",
        "image",
        "size",
        "rollback",
        "no_reindex",
        "new_trace",
        "elevate",
    ],
)
def test_tampered(case):
    data = sample()
    chain = data["chain"]
    a, b, c, d = (r["payload"]["evidence"] for r in chain)
    left, right = (data["pair"][k] for k in t.ROLES)
    replacement = "e" * 64
    if case == "order":
        chain[1], chain[2] = chain[2], chain[1]
    elif case == "cut":
        chain.pop()
    elif case == "excess":
        chain.append(chain[-1])
    elif case == "peer":
        left["key"] = replacement
    elif case == "signature":
        chain[2]["signature"] = "0" * 128
    elif case == "reflection":
        left["key"] = right["key"]
    elif case == "changed_binding":
        right["version"] = replacement
    elif case == "replay":
        chain[2] = sample()["chain"][2]
    elif case == "version":
        data["contract"]["dry"] = False
    elif case == "challenge":
        right["nonce"] = replacement
    elif case == "physical":
        data["physical"] = True
    elif case == "refusals":
        data["refusals"]["origin"].pop()
    elif case == "extra":
        data["authorization"] = True
    elif case == "sent":
        data["sent"] = False
    elif case == "old_target":
        b["target"] = a["source"]
    elif case == "receipt":
        a["receipts"] = 1
    elif case == "restore":
        d["target"] = replacement
    elif case == "source":
        c["source"] = replacement
    elif case == "image":
        a["disk"] = replacement
    elif case == "size":
        a["bytes"] += 1
    elif case == "rollback":
        chain[3]["payload"]["previous"] = chain[1]["payload"]["previous"]
    elif case == "no_reindex":
        d["reindexed"] = 0
    elif case == "new_trace":
        d["trace"] = replacement
    elif case == "elevate":
        c["apply_once"] = False
    with pytest.raises((ValueError, InvalidSignature)):
        t.audit(data, {"dry": True})


def prepared(tmp_path):
    desk = detached.Desk(tmp_path, "cuts", "f" * 64)
    run = next(iter(desk.journals))
    cursor = desk.current[run]
    event, record = desk.handle("event", [run, core.digest(asdict(cursor)), "start"])
    row = dict(
        op="start",
        run=run,
        index=1,
        actor="",
        previous=cursor.tip,
        source=desk.source,
        transfer=None,
        event=event,
        record=record,
    )
    return desk, row


@pytest.mark.parametrize(
    "field",
    [
        "op",
        "actor",
        "transfer",
        "previous",
        "source",
        "run",
        "index",
        "event",
        "record",
        "other",
    ],
)
def test_cannot_choose_own_event(tmp_path, field):
    desk, row = prepared(tmp_path)
    with pytest.raises(core.Stop):
        desk.handle("frame", dict(row, **{field: "different"}))
    assert not desk.provider.latest
    with pytest.raises(core.Stop):
        desk.handle("note", [row["run"], row["previous"], "1." + "e" * 64])


def test_single_operation_and_tip(tmp_path):
    desk, row = prepared(tmp_path)
    name, initial = row["run"], row["previous"]
    envelope = desk.handle("frame", row)
    step = "1." + core.digest(envelope)
    for verb, data in (
        ("note", [name, initial, "1." + "e" * 64]),
        ("frame", row),
        ("confirm", [name, step]),
        ("event", [name, core.digest(asdict(state.Cursor())), "claim"]),
        ("observer", {}),
    ):
        with pytest.raises(core.Stop):
            desk.handle(verb, data)
    desk.handle("note", [name, initial, step])
    desk.handle("confirm", [name, step])
    for verb, data in (
        ("note", [name, initial, step]),
        ("confirm", [name, initial]),
        ("event", [name, core.digest(asdict(state.Cursor())), "start"]),
        ("grant", {}),
        ("observer", {}),
    ):
        with pytest.raises(ValueError):
            desk.handle(verb, data)


@pytest.mark.parametrize("mode", list(audit.COUNTS))
def test_pinned_fault_tracks(mode):
    keys = ["a" * 64, "b" * 64]
    paths = {s: deploy.summary(mode, s, keys) for s in audit.SLOTS[mode]}
    arrivals = audit.order(mode, {s: pair[1] for s, pair in paths.items()})
    assert len(set(arrivals)) == len(arrivals) == audit.COUNTS[mode]
    assert sum(pair[0]["length"] for pair in paths.values()) == deploy.totals(mode)["frames"]
    if mode == "cuts":
        assert paths[3][0]["blocked"] and paths[3][1][0] not in arrivals
        assert paths[3][0]["ceiling"] == ledger.CAP
    elif mode == "synthetic":
        record = paths[38][0]
        assert record["closed"] == 37 and record["blocked"] and record["sent"] == 47
        assert record["ceiling"] == 46 * state.PRICE + ledger.CAP
    elif mode == "headroom":
        record = paths[99][0]
        assert record["charged"] + ledger.CAP > ledger.LIMIT >= record["ceiling"]
    else:
        record = paths[72][0]
        assert record["sent"] == 78 and record["closed"] == 78
        assert record["charged"] == 72 * state.PRICE + 6 * ledger.CAP


def test_published_only_offline():
    results = core.load(core.HERE / "deployment.json")
    assert deploy.verify(results) == core.digest(results)
    for mode in audit.COUNTS:
        case = results[mode]
        assert case["signer_loss_blocked"] and not case["durable_service"]
        assert case["stats"]["duplicates"] == 0
        for field in ("closed", "charged", "ceiling", "sent", "length"):
            changed = deepcopy(case)
            changed["evidence"]["proof"]["payload"]["items"][-1][field] += 1
            with pytest.raises(ValueError):
                deploy.check_case(changed, mode, results["transfer"]["contract"])


def test_nonstream_and_feedback_paths_are_forbidden(tmp_path):
    import os

    from cloud.codex.p21 import peer

    r, w = os.pipe()
    r2, w2 = os.pipe()
    with (
        os.fdopen(r, "rb") as left,
        os.fdopen(w, "wb") as loop,
        os.fdopen(r2, "rb"),
        os.fdopen(w2, "wb") as right,
        (tmp_path / "file").open("w") as regular,
    ):
        peer.pipes(left, right)
        with pytest.raises(core.Stop, match="CROSSED_PIPE"):
            peer.pipes(left, loop)
        with pytest.raises(core.Stop, match="PIPE_ONLY"):
            peer.pipes(left, regular)


@pytest.mark.parametrize(
    "name", ["origin", "destination", "cuts", "headroom", "schedule", "synthetic"]
)
def test_detached_role_isolation(name):
    command = deploy.command(name)
    assert all(
        x in command for x in ["--unshare-all", "--cap-drop", "--clearenv", "--remount-ro"]
    )
    assert not set(command) & {"/out", "/peer", "/ipc", "/vault", "/run/docker.sock", "--bind"}
    if name in audit.COUNTS:
        assert "--disable-userns" in command
        assert not any("cairn-progress" in p or ".cache" in p for p in command)
    else:
        assert "/workspace/cairn-progress/P20/D/linux" in command
    assert not any("p15-private" in p or "P21/A" in p for p in command)


def test_second_transfer_has_fresh_identities_and_installs():
    from cloud.codex.p21 import peer

    proof = core.load(core.HERE / "pipe.json")
    assert peer.verify(proof) == core.digest(proof["proof"])
    baseline = core.load(core.HERE / "deployment.json")["transfer"]
    assert proof["proof"]["contract"] == baseline["contract"]
    for role in t.ROLES:
        for k in ("nonce", "key"):
            assert proof["proof"]["pair"][role][k] != baseline["pair"][role][k]
    with pytest.raises(core.Stop):
        peer.verify(dict(proof, policy=core.ZERO))
    with pytest.raises(core.Stop):
        peer.verify(dict(proof, confirmed_physical=True))
