"""Fresh test identities only. No VM, provider, workspace history or actual ledger."""

import json
import secrets

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p20.recovery import (
    artifacts,
    audit,
    guardian,
    image,
    lab,
    memory,
    passive,
    state,
    virtual,
)
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import encode


class Host:
    def __init__(self, role):
        self.role = role
        self.boot = secrets.token_hex(18)
        self.values = {}
        self.pending = None

    def ask(self, slot, action):
        assert self.pending is None
        self.pending = (
            slot,
            action,
            secrets.token_hex(16),
            self.values.get(slot, virtual.ZERO),
        )
        return self.pending

    def finish(self, new=None):
        assert self.pending
        if new is not None:
            self.values[self.pending[0]] = new
        self.pending = None

    def witness(self, slot, old=None, new=None):
        assert self.role == "witness"
        if old is not None:
            assert self.values.get(slot, virtual.ZERO) == old
            assert int(new.split(".")[0]) == int(old.split(".")[0]) + 1
            self.values[slot] = new
        return self.values.get(slot, virtual.ZERO)


class Counts:
    def __init__(self):
        self.bodies = []
        self.expected = []

    @property
    def arrived(self):
        return len(self.bodies)

    def receive(self, token):
        self.bodies.append(token)

    def check(self):
        assert self.expected == self.bodies
        assert len(set(self.bodies)) == self.arrived
        return self.arrived


class Pair:
    def __init__(self, tmp):
        self.sink = Counts()
        self.identity = lambda: "a" * 64
        self.a = Host("owner")
        self.b = Host("standby")
        self.w = Host("witness")
        self.tmp = tmp
        self.vault = guardian.Vault(tmp / "keyless")
        self.cases = []
        self.denied = 0


@pytest.fixture
def pair(tmp_path):
    return Pair(tmp_path)


@pytest.fixture
def case(pair):
    return lab.Case(pair, 1, pair.a)


@pytest.mark.parametrize(
    "cut,charge,upper,arrivals",
    [
        ((), 0, ledger.CAP, 0),
        (("reserve",), 0, ledger.CAP, 0),
        (("unmetered",), 0, ledger.CAP, 1),
        (("tool",), state.PRICE, ledger.CAP, 1),
        (("tool", "final"), 2 * state.PRICE, ledger.CAP + state.PRICE, 2),
        (("lost",), ledger.CAP, ledger.CAP, 1),
    ],
)
def test_incomplete_can_never_claim_delivery(case, cut, charge, upper, arrivals):
    case.actions("begin", *cut)
    assert case.claim(case.lab.b) == "FROZEN"
    assert case.claim(case.lab.a) == "FROZEN"
    for op in ("deliver", "decision", "final", "lost", "close", "begin"):
        case.refuses(op, "No signed delivery")
    assert case.state.budget == (charge, upper)
    assert case.lab.sink.arrived == arrivals
    case.review()


@pytest.mark.parametrize("last", ["final", "lost"])
@pytest.mark.parametrize("decided", [True, False])
def test_delivered_recovers_without_transport(case, last, decided):
    case.actions("begin", last, "deliver")
    if decided:
        case.actions("decision")
    assert case.claim(case.lab.b) == ("CLOSE_ONLY" if decided else "DECIDE_ONLY")
    case.refuses("final", "Already finished")
    if not decided:
        case.actions("decision")
    case.refuses("decision", "Conflicting decision")
    case.actions("close")
    case.refuses("close", "No pending attempt")
    assert case.lab.sink.arrived == 1 and case.state.state["closed"] == 1
    assert case.state.state["ledger"]["retry"] is (last == "lost")
    case.review()


def test_signed_loss_does_not_grant_another_loss(case):
    case.finish("lost")
    case.actions("begin")
    case.refuses("lost", "Unsupported loss fixture")
    case.actions("final", "deliver", "decision", "close")
    s = case.state.state["ledger"]
    assert (s["done"], s["extras"], s["spent"]) == (1, 1, ledger.CAP + state.PRICE)
    case.review()


def test_writes_after_transfer_are_serialized(pair):
    lab.Lab.overlap(pair)
    assert pair.sink.arrived == 1
    assert pair.denied == 6


def test_grant_cannot_change_machine_or_slot(case):
    other = lab.Case(case.lab, 2, case.lab.a)
    grant = case.gateway.authorize(case.lab.b)
    other.refuses("claim", "", kind=InvalidSignature, guest=case.lab.b, grant=grant)
    case.refuses("claim", "", kind=InvalidSignature, guest=Host("standby"), grant=grant)
    case.refuses("claim", "Missing transfer proof")
    case.review()


def test_no_cached_send_after_drift(case):
    case.actions("begin")
    owner = case.lab.a
    issuer = case.lab.vault
    source = case.log.identity
    before = case.state
    case.log.identity = lambda: "7" * 64
    case.refuses("final", "Issuer or source drift")
    case.log.identity = source
    issuer.available = False
    case.refuses("final", "Issuer or source drift")
    issuer.available = True
    pending = owner.ask(1, "status")
    case.refuses("final", "Crossed request", queued=pending)
    case.refuses("status", "Response not pending", queued=pending)
    with guardian.hold(case.log.root):
        case.refuses("final", "", kind=BlockingIOError)
    assert before == case.state and case.lab.sink.arrived == 0
    case.review()


@pytest.mark.parametrize(
    "damage", ["one", "both", "permissions", "inventory", "witness", "vault", "anchor", "alias"]
)
def test_recheck_full_chain_before_send(case, damage):
    earlier = case.state
    case.actions("begin", "tool")
    a, b = (d / "000001" for d in case.log.copies)
    if damage in {"one", "both"}:
        record = json.loads(a.read_bytes())
        record["signature"] = "0" * 128
        for p in [a, b] if damage == "both" else [a]:
            p.chmod(0o600)
            p.write_bytes(encode(record).encode())
            p.chmod(0o400)
    elif damage == "permissions":
        a.chmod(0o600)
    elif damage == "inventory":
        a.rename(a.with_suffix(".removed"))
    elif damage == "witness":
        case.lab.w.values[1] = earlier.tip
    elif damage == "vault":
        case.lab.vault.latest[case.log.run] = earlier.tip
    elif damage == "anchor":
        entry = case.lab.vault.storage / case.log.run / str(case.state.index)
        entry.rename(entry.with_suffix(".removed"))
    elif damage == "alias":
        a.with_name("extra").hardlink_to(a)
    case.refuses("final", "", kind=(ValueError, InvalidSignature, OSError))
    assert case.lab.sink.arrived == 1


@pytest.mark.parametrize(
    "point", ["write_first", "write_second", "note", "commit", "confirm", "arrival"]
)
def test_uncertain_dispatch_does_not_repeat(case, monkeypatch, point):
    case.actions("begin")
    host = case.lab.a
    sink = case.lab.sink

    class Stop(RuntimeError):
        pass

    def fail(*args, **kwargs):
        raise Stop

    def after(fn):
        def wrapped(*args, **kwargs):
            fn(*args, **kwargs)
            fail()

        return wrapped

    with monkeypatch.context() as patch:
        if point in {"write_first", "write_second"}:
            target = case.log.copies[int(point == "write_second")]
            original = guardian.immutable

            def write(path, raw):
                original(path, raw)
                if path.parent == target:
                    fail()

            patch.setattr(guardian, "immutable", write)
        elif point == "note":
            patch.setattr(case.lab.vault, "note", after(case.lab.vault.note))
        elif point in {"commit", "confirm"}:
            original = case.lab.w.witness

            def commit(slot, old=None, new=None):
                if old is None:
                    return original(slot)
                if point == "confirm":
                    original(slot, old, new)
                fail()

            patch.setattr(case.lab.w, "witness", commit)
        else:
            patch.setattr(sink, "receive", after(sink.receive))
        with pytest.raises(Stop):
            case.gateway.call(host, "final")
    case.refuses("final", "")
    if point in {"arrival", "confirm"}:
        proof = case.gateway.authorize(case.lab.b)
        value = case.gateway.call(case.lab.b, "claim", grant=proof)
        assert value.frozen
        case.refuses("final", "No signed delivery", guest=case.lab.b)
    else:
        with pytest.raises(ValueError):
            case.gateway.authorize(case.lab.b)
    assert sink.arrived == int(point == "arrival")


def test_private_observer_includes_duplicates(tmp_path):
    token = "2" * 64
    with (
        pytest.raises(ValueError, match="repeated arrival"),
        passive.Passive(tmp_path / "sink") as sink,
    ):
        sink.expected.append(token)
        sink.receive(token)
        sink.receive(token)
        assert sink.arrived == 2
    assert (tmp_path / "sink").read_text().splitlines() == [token, token]


def test_private_observer_checks_order(tmp_path):
    with (
        pytest.raises(ValueError, match="unexpected|Unexpected"),
        passive.Passive(tmp_path / "sink") as sink,
    ):
        sink.expected.extend(["4" * 64, "3" * 64])
        for token in reversed(sink.expected):
            sink.receive(token)


def test_disks_never_overwrite_or_share(tmp_path):
    out = tmp_path / "disk"
    virtual.create(out)
    assert out.stat().st_mode & 0o777 == 0o600
    assert out.stat().st_size == 1024 * 1024
    with pytest.raises(FileExistsError):
        virtual.create(out)
    with pytest.raises(ValueError):
        virtual.create(tmp_path / "overflow", 512)
    duplicate = tmp_path / "disk2"
    duplicate.hardlink_to(out)
    init = tmp_path / "demo"
    init.write_bytes(b"")
    init.chmod(0o600)
    with pytest.raises(ValueError):
        virtual.launch(tmp_path, init, duplicate, "owner")


def test_no_docker_key_or_shared_host_in_guest_cli(tmp_path, monkeypatch):
    observed = {}

    def run(cmd, **kw):
        observed.update(kw)
        observed["cmd"] = cmd
        return True

    monkeypatch.setattr(virtual.subprocess, "Popen", run)
    for name in ("usr", "lib", "boot"):
        (tmp_path / name).mkdir()
    init = tmp_path / "init"
    init.write_bytes(b"")
    init.chmod(0o600)
    disk = virtual.create(tmp_path / "disk")
    assert virtual.launch(tmp_path, init, disk, "destination")
    args = observed["cmd"]
    assert "--disable-userns" in args and "--unshare-all" in args
    assert observed["env"] == {} and observed["close_fds"] is True
    assert "readonly=on" in args[-1]
    assert args[args.index(disk) - 1] == "--ro-bind"
    assert args[args.index("-nic") + 1] == "none" and "-nodefaults" in args
    mounts = [
        tuple(args[i : i + 3]) for i, v in enumerate(args) if v in {"--ro-bind", "--bind"}
    ]
    assert mounts == [
        ("--ro-bind", tmp_path / "usr", "/usr"),
        ("--ro-bind", tmp_path / "lib", "/lib"),
        ("--ro-bind", tmp_path / "boot", "/boot"),
        ("--ro-bind", init, "/initial"),
        ("--ro-bind", disk, "/disk"),
    ]
    assert virtual.launch(tmp_path, init, disk, "owner")
    live = observed["cmd"]
    assert [
        tuple(live[i : i + 3]) for i, v in enumerate(live) if v in {"--ro-bind", "--bind"}
    ] == [
        *mounts[:-1],
        ("--bind", disk, "/disk"),
    ]
    with pytest.raises(ValueError):
        virtual.launch(tmp_path, init, disk, "invalid")


def test_seal_binds_actual_bytes_and_receiver(pair):
    disk = virtual.create(pair.tmp / "volume")
    init = pair.tmp / "ram"
    init.write_bytes(b"kernel")
    stamp = pair.identity()
    a, b = pair.a.boot, pair.b.boot
    proof = memory.Transfer(pair.vault, a, ("f" * 64, 2), stamp, init, disk)
    wrong = proof.consent(pair.vault, b)
    with pytest.raises(InvalidSignature):
        proof.apply(wrong, "other", stamp, init, disk)
    with pytest.raises(InvalidSignature):
        proof.apply(wrong, b, "other", init, disk)
    with pytest.raises(ValueError, match="fresh receiver"):
        proof.consent(pair.vault, a)
    init.write_bytes(b"new")
    with pytest.raises(InvalidSignature):
        proof.apply(wrong, b, stamp, init, disk)
    init.write_bytes(b"kernel")
    with disk.open("r+b") as f:
        f.write(b"X")
    with pytest.raises(InvalidSignature):
        proof.apply(wrong, b, stamp, init, disk)
    with disk.open("r+b") as f:
        f.write(b"\0")
    proof.apply(wrong, b, stamp, init, disk)
    with pytest.raises(ValueError, match="Already released"):
        proof.apply(wrong, b, stamp, init, disk)


@pytest.mark.parametrize("name", [".", "..", "../x", "/x", "a/../b", "a//b", "a\nb", "usr/bin"])
def test_newc_rejects_paths_and_duplicate_entries(name):
    with pytest.raises(AssertionError):
        image.Archive().put(name, b"oops")


def test_newc_is_deterministic_and_rejects_links_as_parents(tmp_path):
    data = image.Archive()
    data.put("usr/bin/task", b"true", execute=True)
    data.link("bin/run", "/usr/bin/task")
    with pytest.raises(AssertionError):
        data.put("bin/run/sub", b"oops")
    a, b = tmp_path / "one", tmp_path / "two"
    data.write(a)
    data.write(b)
    assert a.read_bytes() == b.read_bytes()
    assert a.read_bytes().startswith(b"070701") and b"TRAILER!!!\0" in a.read_bytes()
    assert a.stat().st_size % 512 == 0
    with pytest.raises(FileExistsError):
        data.write(a)


def test_inventory_covers_mode_type_name_content_and_link_target(tmp_path):
    root = tmp_path / "inputs"
    root.mkdir(mode=0o700)
    path = root / "boot"
    path.write_bytes(b"data")
    path.chmod(0o600)
    values = [artifacts.files(root)]
    path.chmod(0o400)
    values.append(artifacts.files(root))
    path.rename(root / "moved")
    values.append(artifacts.files(root))
    path.symlink_to("moved")
    values.append(artifacts.files(root))
    path.rename(root / "alias")
    path.symlink_to("other")
    values.append(artifacts.files(root))
    with pytest.raises(ValueError):
        artifacts.content(path)
    assert len({v["sha256"] for v in values}) == len(values)
    root.chmod(0o755)
    with pytest.raises(ValueError):
        artifacts.files(root)


def test_platform_pins_and_maximum():
    lock = json.loads(artifacts.LOCK.read_bytes())
    assert artifacts.content(artifacts.LOCK) == artifacts.DIGEST
    assert len(lock["packages"]) == 70 and lock["linux"]["entries"] == 1671
    assert all(len(v) == 64 and bytes.fromhex(v) for v in lock["packages"].values())
    assert state.PRICE == 147372 and state.MAX_COST == 302457600
    assert 30 * state.MAX_COST + ledger.CAP <= ledger.LIMIT < 31 * state.MAX_COST + ledger.CAP
    assert (ledger.CAP, ledger.LIMIT, ledger.RETRIES) == (786432000, 10000000000, 6)


@pytest.mark.parametrize("last", ["final", "lost"])
def test_second_reader_reconstructs_charges_and_delivery(case, last):
    case.actions("begin", last, "deliver")
    case.claim(case.lab.b)
    case.actions("decision", "close")
    statement = lab.statement(case.lab, "cuts")
    item = statement["proof"]["payload"]["items"][0]

    def review(item):
        return audit.row(case.lab.tmp, item, statement["keys"], case.lab.identity())

    assert review(item) == case.lab.sink.bodies
    for field, wrong in [
        ("tip", virtual.ZERO),
        ("sent", 2),
        ("closed", 0),
        ("charged", 0),
        ("ceiling", 0),
        ("blocked", True),
        ("length", 1),
    ]:
        with pytest.raises(ValueError):
            review(dict(item, **{field: wrong}))
    with pytest.raises(InvalidSignature):
        audit.row(case.lab.tmp, item, statement["keys"], "b" * 64)


def test_second_reader_sees_sealed_copy_drift(case):
    case.actions("begin", "tool", "reserve")
    case.claim(case.lab.b)
    statement = lab.statement(case.lab, "synthetic")
    item = statement["proof"]["payload"]["items"][0]
    assert (
        item["blocked"]
        and len(audit.row(case.lab.tmp, item, statement["keys"], case.lab.identity())) == 2
    )
    earlier = case.log.copies[1] / "000001"
    earlier.chmod(0o600)
    earlier.write_bytes(b"{}")
    earlier.chmod(0o400)
    with pytest.raises(ValueError, match="Different copies"):
        audit.row(case.lab.tmp, item, statement["keys"], case.lab.identity())


def test_current_disk_does_not_confer_a_boot_identity(case):
    case.actions("begin")
    clone = Host("owner")
    clone.values = case.owner.values.copy()
    assert clone.values[1] == case.state.tip and clone.boot != case.owner.boot
    case.refuses("final", "Stale lease", guest=clone)
    assert case.lab.sink.arrived == 0
    case.review()


@pytest.mark.parametrize(
    "mode,expected", [("cuts", 13), ("headroom", 31), ("schedule", 78), ("synthetic", 47)]
)
def test_second_reader_registers_every_cut(mode, expected):
    events = [audit.sequence(mode, slot) for slot in audit.SLOTS[mode]]
    assert all(row[:2] == ["start", "claim"] for row in events)
    assert sum(row.count("dispatch") for row in events) == expected
    assert sum(row.count("lost") for row in events) == {"cuts": 2, "schedule": 6}.get(mode, 0)


def test_observer_checks_case_order_without_deduplication():
    cuts = {slot: [f"{slot}-first"] for slot in audit.SLOTS["cuts"]}
    cuts[10].append("10-retry")
    count = audit.order("cuts", cuts)
    assert len(count) == 12 and count[:2] == ["4-first", "5-first"]
    assert count[8:] == ["1-first", "10-retry", "21-first", "22-first"]


def test_second_reader_rejects_a_different_cut_even_if_well_signed(case):
    case.actions("begin", "final", "deliver")
    case.claim(case.lab.b)
    case.actions("decision", "close")
    proof = lab.statement(case.lab, "cuts")
    item = proof["proof"]["payload"]["items"][0]
    args = (case.lab.tmp, item, proof["keys"], case.lab.identity())
    assert audit.row(*args, audit.sequence("cuts", 7)) == case.lab.sink.bodies
    with pytest.raises(ValueError, match="Unexpected event"):
        audit.row(*args, audit.sequence("cuts", 8))
    with pytest.raises(ValueError, match="Changed event count"):
        audit.row(*args, audit.sequence("cuts", 4))


@pytest.mark.parametrize("kind", ["wheel", "installed", "boot", "alias", "none"])
def test_cold_restore_requires_all_three_fresh_builds(tmp_path, monkeypatch, kind):
    observed = []

    def synthesize(root, tmp, n):
        observed.append(n)
        path = tmp / str(n)
        if n == 3 and kind == "alias":
            path.hardlink_to(tmp / "1")
        else:
            path.write_bytes(b"guest")
        fields = ["wheel", "installed", "boot"]
        if n == 3 and kind in fields:
            fields[fields.index(kind)] = "changed"
        return path, tuple(fields)

    monkeypatch.setattr(memory, "build_guest", synthesize)
    if kind == "none":
        first, last = memory.repeat(None, tmp_path)
        assert first != last and (first.name, last.name) == ("1", "3")
    else:
        with pytest.raises(ValueError, match="Different"):
            memory.repeat(None, tmp_path)
    assert observed == [1, 2, 3]


def test_failure_discloses_only_synthetic_line_number():
    from types import SimpleNamespace

    guest = SimpleNamespace(
        read=lambda timeout: ["FAILED", "UnknownError", "do-not-echo", "test.py-137"]
    )
    with pytest.raises(ValueError) as error:
        memory.checked_read(guest, 30)
    assert str(error.value) == "Guest check failed test.py-137"


@pytest.mark.parametrize(
    "damage",
    [
        "wheel",
        "recorded_wheel",
        "url",
        "missing",
        "extra",
        "size",
        "digest",
        "script",
        "link",
        "absolute",
        "traversal",
        "duplicate",
        "self",
        "installer",
    ],
)
def test_reject_unverifiable_installs(tmp_path, damage):
    import base64
    import csv
    import hashlib
    import os

    from cloud.codex.p20.recovery.package import installed_receipt

    dest = tmp_path / "env"
    libs = dest / "packages"
    wheel = tmp_path / "lab.whl"
    wheel.write_bytes(b"test fixture")
    meta = libs / "cairn_project_memory-0.1.0.dist-info"
    meta.mkdir(parents=True)
    direct = {
        "archive_info": {"hashes": {"sha256": hashlib.sha256(wheel.read_bytes()).hexdigest()}},
        "url": wheel.as_uri(),
    }
    origin = meta / "direct_url.json"
    origin.write_text(json.dumps(direct))
    installer = meta / "INSTALLER"
    installer.write_text("pip\n")
    code = libs / "cairn/tool.py"
    code.parent.mkdir()
    code.write_bytes(b"pass\n")
    cli = dest / "bin/cairn"
    cli.parent.mkdir()
    cli.write_bytes(b"pass\n")
    record = meta / "RECORD"

    def entries():
        rows = []
        for file in (cli, code, installer, origin):
            data = file.read_bytes()
            encoded = (
                base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            )
            rows.append([os.path.relpath(file, libs), "sha256=" + encoded, str(len(data))])
        rows.append([str(record.relative_to(libs)), "", ""])
        return rows

    def write(rows):
        with record.open("w", newline="") as handle:
            csv.writer(handle).writerows(rows)

    rows = entries()
    write(rows)
    installed_receipt(wheel, dest, libs)
    if damage == "wheel":
        wheel.write_bytes(b"unapproved")
    elif damage in {"url", "recorded_wheel"}:
        if damage == "url":
            direct["url"] = dest.as_uri()
        else:
            direct["archive_info"]["hashes"]["sha256"] = "f" * 64
        origin.write_text(json.dumps(direct))
        rows = entries()
    elif damage == "installer":
        installer.write_text("different")
        rows = entries()
    elif damage == "missing":
        rows.pop(1)
    elif damage == "extra":
        (meta / "untracked").write_text("extra")
    elif damage == "script":
        cli.write_bytes(b"exit\n")
    elif damage == "size":
        rows[0][2] = "6"
    elif damage == "digest":
        rows[0][1] = "sha256=incorrect"
    elif damage == "link":
        code.rename(dest / "saved")
        code.symlink_to(dest / "saved")
    elif damage == "traversal":
        (tmp_path / "outside").write_bytes(cli.read_bytes())
        rows[0][0] = "../../outside"
    elif damage == "absolute":
        rows[0][0] = str(cli)
    elif damage == "duplicate":
        rows.append(rows[0])
    elif damage == "self":
        rows[-1][2] = "0"
    write(rows)
    with pytest.raises(AssertionError):
        installed_receipt(wheel, dest, libs)
