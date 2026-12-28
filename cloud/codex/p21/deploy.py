"""Offline Linux deployment, byte transfer and synthetic takeover supervisor."""

import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from cloud.codex.p15 import claim
from cloud.codex.p15b.common import ROOT, receive, send
from cloud.codex.p20.recovery import artifacts, audit, lab, memory, package, run, state
from cloud.codex.p20.recovery.passive import Passive
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest as identifier

from . import detached, transfer
from .core import HERE, digest, directory, disconnected, exact, isolated_main, load, need, save

OUT = Path("/out")
LINUX = artifacts.BASE / "linux"
MODES = ["transfer", *audit.COUNTS]


def command(role):
    station = role in transfer.ROLES
    need(station or role in audit.COUNTS)
    cmd = [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--unshare-user",
        "--cap-drop",
        "ALL",
        "--new-session",
        "--die-with-parent",
    ]
    if not station:
        cmd.append("--disable-userns")
    for s in ["bin", "lib", "lib64"]:
        cmd.extend(["--symlink", "usr/" + s, "/" + s])
    rt = Path(sys.executable).resolve().parents[1]
    mounts = ["/usr", rt, ROOT, "/etc/passwd", "/etc/group", "/etc/hosts", "/etc/nsswitch.conf"]
    if station:
        mounts += [
            package.CACHE / "uv",
            package.CACHE / "cairn-codex/uv-0.12.8",
            LINUX,
            artifacts.BASE / "packages",
            artifacts.BASE / "pg-runtime.tar",
        ]
    for p in mounts:
        cmd.extend(["--ro-bind", str(p), str(p)])
    return cmd + [
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--chdir",
        str(ROOT),
        "--remount-ro",
        "/",
        "--clearenv",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "PATH",
        "/usr/local/bin:/usr/bin:/bin",
        "--",
        sys.executable,
        "-B",
        "-m",
        "cloud.codex.p21." + ("station" if station else "detached"),
        role,
    ]


class Channel:
    def __init__(self, child):
        self.child = child

    def send(self, msg):
        send(msg, self.child.stdin)

    def read(self):
        msg = receive(self.child.stdout)
        if isinstance(msg, dict) and set(msg) == {"refused"}:
            rows = msg["refused"]
            need(
                len(rows) <= 7
                and all(re.fullmatch("[a-z0-9_]{2,30}-[0-9]{1,5}", s) for s in rows)
            )
            print("PEER_FAILURE", *rows, flush=True)
            raise ValueError("Stopped")
        return msg

    def end(self):
        self.child.stdin.close()
        need(self.child.wait(timeout=60) == 0 and not self.child.stdout.read(1), "PEER_EXIT")


@contextmanager
def isolated(role):
    with subprocess.Popen(
        command(role),
        env={},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    ) as proc:
        try:
            yield Channel(proc)
            exact(proc.poll(), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=30)


def relay(source, destination):
    exact(destination.read(), "ACCEPT_STREAM")
    source.send("STREAM")
    for _ in range(transfer.SIZE // 65536):
        part = source.child.stdout.read(65536)
        exact(len(part), 65536)
        exact(destination.child.stdin.write(part), 65536)
    destination.child.stdin.flush()


def migrate(tmp, current):
    ram, pins = memory.build_guest(LINUX, tmp, 1)
    exact(list(pins), [current["build"][k] for k in ("wheel", "environment", "image")])
    exact(artifacts.files(Path("/tmp/finished-1/venv"))["entries"], 1461)
    refusals = {}
    with isolated("origin") as a, isolated("destination") as b:
        # No multiplexing. Identity pins come from two processes we just launched.
        peers = transfer.pairing(a.read(), b.read(), current)
        a.send(peers)
        b.send(peers)
        print("PAIRED 3 COLD_INSTALLS", flush=True)
        offer = a.read()
        b.send(offer)
        relay(a, b)
        print("TRANSFERRED", transfer.SIZE, flush=True)
        target = b.read()
        a.send(target)
        consent = a.read()
        closed = a.read()
        a.end()
        exact(closed["closed"], "origin")
        refusals["origin"] = closed["refusals"]
        print("ORIGIN_OFFLINE", flush=True)
        b.send(consent)
        result = b.read()
        closed = b.read()
        b.end()
        exact(closed["closed"], "destination")
        refusals["destination"] = closed["refusals"]
    evidence = dict(
        chain=[offer, target, consent, result],
        pair=peers,
        contract=current,
        physical=False,
        refusals=refusals,
        sent=0,
    )
    transfer.audit(evidence, current)
    exact(artifacts.content(ram), current["build"]["image"])
    print("RESTORE_OK 2 BOOTS 2 RECEIPTS 1 EXCLUSION 8 REFUSALS", flush=True)
    return evidence


def totals(mode):
    return load(HERE.parent / "p20/rehearsal.json")["cases"][mode]


def failover(mode, tmp, current):
    initial = digest(current)
    with (
        lab.Machines(LINUX, tmp) as machines,
        Passive(tmp / "observer") as sink,
        isolated(mode) as peer,
    ):
        signer = detached.Remote(peer)
        test = lab.Lab(
            tmp, machines, sink, lambda: initial if run.identity() == current["fixture"] else ""
        )
        need(not test.cases)
        test.vault = signer
        if mode == "cuts":
            test.stops()
            test.overlap()
            test.faults()
            test.clone()
        elif mode == "synthetic":
            test.frozen()
        elif mode == "headroom":
            test.headroom()
        elif mode == "schedule":
            test.schedule()
        else:
            raise ValueError("Unknown scenario")
        count = sink.check()
        proof = lab.statement(test, mode)
        lab.independently_check(test, mode)
        stats = dict(
            boots=len(machines.history),
            frames=sum(c.state.index for c in test.cases),
            arrivals=count,
            duplicates=count - len(set(sink.expected)),
            denied=test.denied,
            reconstructed=len(sink.expected),
        )
        exact(stats, totals(mode))
        signer.close()
        # The still-live execution machines cannot use the lost signer.
        case = test.cases[0]
        case.refuses("status", "Issuer or source drift")
        exact(sink.check(), count)
    return dict(evidence=proof, stats=stats, signer_loss_blocked=True, durable_service=False)


def summary(mode, slot, keys):
    """Derive expected counters and transport ids from the frozen test plan alone."""
    ops = audit.sequence(mode, slot)
    run_id = identifier([state.DOMAIN, keys, slot])
    expected = []
    lease = 0
    spent = charged = closed = 0
    frozen = opened = delivery = False
    for op in ops:
        if op == "begin":
            opened = True
            lease += 1
            ordinal = 0
            upper = ledger.CAP
        if op == "claim" and opened and not delivery:
            frozen = True
        if op == "dispatch":
            ordinal += 1
            upper = charged + ledger.CAP
            expected.append(identifier([state.DOMAIN, run_id, lease, ordinal]))
        if op in state.REASONS:
            charged += ledger.price(state.usage(op))
        if op == "lost":
            charged += ledger.CAP
        if op == "deliver":
            delivery = True
        if op == "close":
            opened = delivery = False
            spent += charged
            charged = 0
            closed += 1
    metrics = dict(
        slot=slot,
        length=len(ops),
        blocked=frozen,
        sent=len(expected),
        closed=closed,
        charged=spent + charged,
        ceiling=spent + (upper if opened else 0),
    )
    return metrics, expected


def check_case(record, mode, current):
    exact(sorted(record), ["durable_service", "evidence", "signer_loss_blocked", "stats"])
    exact(record["stats"], totals(mode))
    exact([record["durable_service"], record["signer_loss_blocked"]], [False, True])
    pack = record["evidence"]
    keys = pack["keys"]
    need(len(set(keys)) == len(keys) == 2)
    for k in keys:
        transfer.valid_sha(k)
    proof = pack["proof"]
    source = digest(current)
    exact(pack, dict(source=source, keys=keys, mode=mode, proof=proof))
    items = proof["payload"]["items"]
    dispatches = {}
    for row, slot in zip(items, audit.SLOTS[mode], strict=True):
        data, dispatches[slot] = summary(mode, slot, keys)
        n, sep, marker = row["tip"].partition(".")
        exact([n, sep], [str(data["length"]), "."])
        transfer.valid_sha(marker)
        exact(row, dict(data, tip=row["tip"]))
    arrivals = audit.order(mode, dispatches)
    exact([len(arrivals), len(set(arrivals))], [audit.COUNTS[mode]] * 2)
    exact(sum(row["length"] for row in items), record["stats"]["frames"])
    claim.verify(
        proof,
        keys[1],
        dict(
            source=source,
            mode=mode,
            items=items,
            domain=state.DOMAIN,
            purpose="observer",
            issuer=keys[0],
            arrivals=identifier(arrivals),
        ),
    )
    return keys


def verify(results):
    current = transfer.contract()
    exact(sorted(results), sorted(MODES))
    transfer.audit(results["transfer"], current)
    identities = [results["transfer"]["pair"][role]["key"] for role in transfer.ROLES]
    for mode in audit.COUNTS:
        identities.extend(check_case(results[mode], mode, current))
    exact(len(set(identities)), 10)
    return digest(results)


def main():
    mode, work = sys.argv[1:]
    disconnected()
    folder = Path(work)
    version = run.preflight(folder)
    directory(OUT)
    current = transfer.contract()
    if mode == "audit":
        results = {m: load(OUT / (m + ".json"), private=True) for m in MODES}
        exact(len(list(OUT.iterdir())), len(MODES))
        exact(results, load(HERE / "deployment.json"))
        print("CHECKED", verify(results), flush=True)
    else:
        need(mode in MODES)
        path = OUT / (mode + ".json")
        need(not path.exists(), "PRESERVE")
        with tempfile.TemporaryDirectory(dir=folder) as storage:
            if mode == "transfer":
                data = migrate(Path(storage), current)
            else:
                data = failover(mode, Path(storage), current)
                check_case(data, mode, current)
        exact(current, transfer.contract())
        save(path, data)
        print("VERIFIED", mode, digest(data), flush=True)
    exact(version, run.identity())
    need(not list(folder.iterdir()))
    artifacts.validate()
    print("CLEAN", flush=True)


if __name__ == "__main__":
    isolated_main(main)
