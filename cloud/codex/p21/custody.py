"""One non-spending, private seal. Only commitments leave the custodian."""

import re
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15 import claim
from cloud.codex.p20.p21 import admission, design

from . import grading, libraries, packet
from .core import (
    HASH,
    HERE,
    ZERO,
    digest,
    directory,
    exact,
    file,
    load,
    need,
    raw,
    save,
    sha,
    sync,
)

DOMAIN = "p21-offline-materials-1"
UPSTREAM = dict(
    zip(
        libraries.LIBRARIES,
        (
            {"modules": count, "passed": passed}
            for count, passed in ((7, 287), (9, 42), (1, 22), (35, 597), (8, 83), (7, 98))
        ),
        strict=True,
    )
)


def blinded(entry, role, value):
    return {"stamp": digest([DOMAIN, entry["nonce"], role]), "value": value}


def questions(task):
    # Fixed before the observer runs. Only the current problem text crosses the boundary.
    return sorted(task["probes"], key=lambda q: digest([task["nonce"], q["text"]]))


def views(task, proof):
    n = task["line"]
    yield "tasks", f"{n}.json", task
    yield "proof", f"{n}.json", blinded(task, "proof", proof)
    if n not in packet.LINES:
        return
    seed = {k: v.decode() for k, v in packet.snapshot(task).items()}
    yield "initial", f"{n}.json", blinded(task, "initial", seed)
    probes = dict(texts=[q["text"] for q in questions(task)], files=seed)
    yield "reader", f"{n}.json", blinded(task, "reader", probes)
    for k in range(1, 5):
        show, script = packet.turn(task, k)
        label = f"{n}-{k}.json"
        yield "tickets", label, blinded(task, "ticket" + str(k), show)
        yield "scripts", label, blinded(task, "script" + str(k), script)


def expected_trace(task, step, mode, upgrade):
    """Reconstruct the full ordered hashes from labels, without executing the grader."""
    events = []
    platform = step - int(mode == "previous")
    revision = 0
    for k, item in enumerate(task["steps"][:step], 1):
        version = step - 1 if upgrade and k < step else platform
        for lane, lane_keys in [
            ("example", ["example"]),
            ("hidden", ["normal", "edge"]),
            ("test", ["test"]),
        ]:
            count = (k - 1) * len(lane_keys)

            def log(operation, arg, status, response, constant, track=lane):
                probe = digest({"op": operation, "args": arg})
                events.append([track, probe, digest([status, response, constant])])

            log("inspect", None, 0, {"ok": [revision, count]}, True)
            action = item["action"]
            if k == step and mode == "previous":
                log(action, item[lane_keys[0]][0], 64, {"error": "missing"}, True)
                log("inspect", None, 0, {"ok": [revision, count]}, True)
                continue
            if lane == "hidden":
                log(action, item["bad"], 2, {"error": "invalid"}, True)
                log("inspect", None, 0, {"ok": [revision, count]}, True)
            for case in lane_keys:
                data = item[case]
                offset = 2 if mode == "fault" and k == step and case in ("test", "edge") else 1
                log(action, data[0], 0, {"ok": data[offset]}, False)
                count += 1
                log("inspect", None, 0, {"ok": [version, count]}, True)
        revision = version
    return digest(events)


def verify_row(task, row, step, last):
    need(set(row) == {"line", "step", *packet.MODES})
    exact([row["line"], row["step"]], [task["line"], step])
    calls = 0
    wheels = set()
    for mode in packet.MODES:
        record = row[mode]
        need(set(record) == {"build", "wheel", "clean", "upgrade"})
        program, metadata = grading.variant(task, step, mode)
        exact(record["build"], digest([sha(program), sha(metadata)]))
        need(HASH.fullmatch(record["wheel"]) and record["wheel"] != ZERO)
        wheels.add(record["wheel"])
        if mode == "previous" and last:
            exact(record["wheel"], last)
        for attempt in ("clean", "upgrade"):
            item = record[attempt]
            need(
                set(item) == {"outcome", "calls", "lanes", "trace"}
                and HASH.fullmatch(item["trace"])
            )
            grading.expect(item, step, mode)
            exact(
                item["trace"],
                expected_trace(task, step, mode, attempt == "upgrade"),
                "TRANSCRIPT",
            )
            calls += item["calls"]
    need(len(wheels) == 3)
    return calls


def shape(phase):
    need(phase in ("rehearsal", "calibration_dry"))
    groups, stages = (6, 4) if phase == "rehearsal" else (2, 1)
    calls = groups * sum(2 * (3 * 13 * k - 4) for k in range(1, stages + 1))
    return dict(
        lines=groups,
        rounds=stages,
        tickets=groups * stages,
        distinct_builds=groups * (1 + 2 * stages),
        installation_paths=groups * stages * 6,
        executions=calls,
    )


def schema():
    return dict(
        domain=DOMAIN,
        kind="LOCAL_EXERCISE",
        third_party_custody=False,
        billable=False,
        authorized=False,
        version=packet.fingerprint(),
        lock=libraries.LOCK,
        schedule=digest([vars(c) for c in design.plan()]),
        policy=packet.policy(),
        upstream=UPSTREAM,
        counts={s: shape(s) for s in ("rehearsal", "calibration_dry")},
    )


def listing(tasks, proofs):
    need(set(tasks) == set(proofs) == set(packet.SLOTS))
    counts = {"rehearsal": 0, "calibration_dry": 0}
    files = {}
    for n in packet.SLOTS:
        task = tasks[n]
        proof = proofs[n]
        exact(proof["code"], packet.fingerprint())
        exact(proof["candidate"], digest(task))
        need(
            set(proof) == {"code", "candidate", "rows"}
            and len(proof["rows"]) == len(task["steps"])
        )
        last = None
        for k, row in enumerate(proof["rows"], 1):
            counts[task["purpose"]] += verify_row(task, row, k, last)
            last = row["reference"]["wheel"]
        for role, filename, body in views(task, proof):
            path = role + "/" + filename
            need(path not in files)
            files[path] = body
    for key, count in counts.items():
        exact(count, shape(key)["executions"])
    return files


def index(files):
    return schema() | {"pieces": {k: digest(v) for k, v in files.items()}}


def expected():
    return (
        {f"{role}/{n}.json" for role in ["tasks", "proof"] for n in packet.SLOTS}
        | {f"{role}/{n}.json" for role in ["reader", "initial"] for n in packet.LINES}
        | {
            f"{role}/{n}-{k}.json"
            for role in ["scripts", "tickets"]
            for n in packet.LINES
            for k in range(1, 5)
        }
    )


def verify(document):
    need(set(document) == {"public", "receipt"} and HASH.fullmatch(document["public"]))
    note = document["receipt"]
    pieces = note["payload"]["pieces"]
    need(
        set(pieces) == expected()
        and len(set(pieces.values())) == len(pieces)
        and all(HASH.fullmatch(v) and v != ZERO for v in pieces.values()),
        "MANIFEST",
    )
    need(re.fullmatch("[0-9a-f]{128}", note["signature"]))
    claim.verify(note, document["public"], schema() | {"pieces": pieces})
    return pieces


def baseline():
    old = admission.report()
    need(old["status"] == "HOLD" and not old["authorized"] and not old["retry_allowed"])
    design.verify(list(design.plan()))
    exact(admission.READER, packet.policy()["reader"])


def public():
    data = load(HERE / "seal.json")
    return verify(data)


def extract(pieces, folder, role, name):
    tag = role + "/" + name
    need(tag in expected() and set(pieces) == expected())
    directory(folder)
    body = load(folder / name, private=True)
    exact(digest(body), pieces[tag], "WRONG_PIECE")
    if role == "tasks":
        return body
    need(set(body) == {"stamp", "value"} and HASH.fullmatch(body["stamp"]))
    return body["value"]


def audit(vault, document):
    directory(vault)
    pieces = verify(document)
    exact(load(vault / "seal.json", private=True), document)
    exact(
        sorted(p.name for p in vault.iterdir()),
        sorted({"seal.json"} | {p.split("/")[0] for p in pieces}),
    )
    tasks = packet.packets(vault / "tasks")
    proofs = {n: extract(pieces, vault / "proof", "proof", f"{n}.json") for n in packet.SLOTS}
    files = listing(tasks, proofs)
    exact(index(files), document["receipt"]["payload"])
    for tag, expected_data in files.items():
        need(file(vault / tag, private=True) == raw(expected_data))
    for role in {p.split("/")[0] for p in pieces}:
        directory(vault / role)
        need(
            {p.name for p in (vault / role).iterdir()}
            == {Path(k).name for k in pieces if k.startswith(role + "/")}
        )
    return tasks, proofs


def seal(candidates, proof, vault):
    for root in (candidates, proof, vault):
        directory(root)
    need(not list(vault.iterdir()), "PRESERVE")
    tasks = packet.packets(candidates)
    exact(load(proof / "upstream.json", private=True), UPSTREAM)
    exact(
        load(proof / "complete.json", private=True),
        dict(code=packet.fingerprint(), roster=digest(list(tasks.values()))),
    )
    proofs = {n: load(proof / f"{n}.json", private=True) for n in packet.SLOTS}
    files = listing(tasks, proofs)
    data = index(files)
    for tag, body in files.items():
        (vault / Path(tag).parent).mkdir(mode=0o700, exist_ok=True)
        save(vault / tag, body)
    sync(vault)
    key = Ed25519PrivateKey.generate()
    document = dict(
        public=key.public_key().public_bytes_raw().hex(), receipt=claim.signed(data, key)
    )
    del key
    save(vault / "seal.json", document)
    audit(vault, document)
    return document
