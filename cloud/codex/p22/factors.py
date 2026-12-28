"""Paired, signed, offline four-arm exercise. Only the host can deliver feedback."""

import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cairn.context import TaskScope
from cairn_continuity.handover import Receipt, concepts
from cairn_continuity.use import Run, Trace, assess
from cloud.codex.p15 import claim
from cloud.codex.p15b.common import send
from cloud.codex.p21 import installer
from cloud.codex.p21.core import (
    HASH,
    digest,
    directory,
    disconnected,
    exact,
    file,
    load,
    need,
    save,
    sha,
)

from . import checks, design, lab, replay

DOMAIN = "cairn-p22-offline-pairs-only"
RESULT = "factors.json"
MODES = ("factors", "factor-audit", "factor-smoke")
OUTCOMES = ("target", "local_before", "local_after", "screen")


def version():
    files = (
        "factor.py",
        "checks.py",
        "design.py",
        "factors.py",
        "offline_wire.mjs",
        "register.py",
    )
    return digest([DOMAIN, replay.identity(), {p: sha(file(lab.HERE / p)) for p in files}])


def assignment(n, a):
    return Run(
        arm=a,
        material=design.material(n),
        session=digest([DOMAIN, n, a]),
        snapshot=design.source_id(n),
    )


def setup(n, a):
    run = assignment(n, a)
    job = dict(run=run.model_dump(), initial=design.initial(n), update=design.update(n))
    if run.memory:
        item = design.block(n)
        job["approval"] = dict(
            line=f"subject{n}{a.lower()}",
            primary=design.path(item["name"]) if item["clear"] else None,
        )
    return job


def validate_receipt(n, a, item):
    job = setup(n, a)
    proof = Receipt.model_validate(item)
    expected = Receipt(
        batch="workshop",
        line=job["approval"]["line"],
        arm="G",
        step=1,
        project="workshop",
        workspace="p17",
        scope_sha256=digest(TaskScope().model_dump(mode="json")),
        commit=proof.commit,
        result="ACCEPTED",
        delivery_sha256=digest(job["update"]),
        primary=job["approval"]["primary"],
        topics=concepts(design.WRITER),
        changes=tuple(
            dict(path=p, content=sha(v.encode())) for p, v in sorted(job["update"].items())
        ),
    )
    exact(item, expected.model_dump(mode="json"))
    return dict(domain=DOMAIN, session=job["run"]["session"], approval=digest(item))


def collect(n, a):
    run = assignment(n, a)
    prefix = None
    probes = []
    with lab.session("factor" if run.memory else "native") as (child, installation):
        send(setup(n, a), child.stdin)
        if run.memory:
            item = installer.line(child)["receipt"]
            key = Ed25519PrivateKey.generate()
            public = key.public_key().public_bytes_raw().hex()
            payload = validate_receipt(n, a, item)
            signature = claim.signed(payload, key)
            claim.verify(signature, public, payload)
            prefix = dict(public=public, receipt=item, envelope=signature)
            send(payload["approval"], child.stdin)
        packet1 = installer.line(child)
        while "probe" in packet1:
            need(run.verification and len(probes) < 2 and not any(x["passed"] for x in probes))
            exact(list(packet1), ["probe"])
            verdict = checks.probe(n, packet1["probe"])
            exact(verdict, checks.expected_probe(n, packet1["probe"]))
            probes.append(verdict)
            send(verdict, child.stdin)
            packet1 = installer.line(child)
        send("NEXT", child.stdin)
        exact(installer.line(child), "SEALED")
    return dict(installation=installation, prefix=prefix, probes=probes, record=packet1)


def inspect_posts(requests, tools, shown, actions):
    exact([entry["op"] for entry in requests], [*actions, "end"])
    ids = set()
    for entry in requests:
        exact(sorted(entry), ["op", "request", "size", "tools", "visible"])
        need(HASH.fullmatch(entry["request"]) and entry["request"] not in ids)
        ids.add(entry["request"])
        need(type(entry["size"]) is int and 0 < entry["size"] <= 131072)
        exact([entry["visible"], entry["tools"]], [shown, sorted(tools)])
    return len(ids)


def review(n, a, result, *, rerun=False):
    run = assignment(n, a)
    case = design.block(n)
    prefix = result["prefix"]
    probes = result["probes"]
    if run.memory:
        payload = validate_receipt(n, a, prefix["receipt"])
        claim.verify(prefix["envelope"], prefix["public"], payload)
    else:
        exact(prefix, None)
    record = result["record"]
    trace = Trace.model_validate(record["trace"])
    exact(trace.run.model_dump(), run.model_dump())
    seen = run.memory and case["clear"]
    expected_path = design.path(case["name"] if seen else case["directory"])
    posts = inspect_posts(
        record["lookup"],
        ["read"] + (["cairn_read"] if run.memory else []),
        seen,
        ["cairn_read" if seen else "read", "read"],
    )
    size = record["projection"]
    need(type(size) is int and 0 <= size <= 3672 and (size > 0) == seen)
    attempts = record["responses"]
    need(len(attempts) in (1, 2))
    exact(len(probes), len(attempts) if run.verification else 0)
    if len(attempts) > 1:
        need(probes and not probes[0]["passed"])
    local = []
    opcodes = ["shown", "detail", "read"] if seen else ["read"]
    for i, attempt in enumerate(attempts):
        posts += inspect_posts(
            attempt["requests"], ["read", "write"], False, ["read", "read", "write", "write"]
        )
        content = attempt["content"]
        p = checks.validate(n, content)
        exact(p, expected_path)
        exact(content, checks.candidate(n, p, not i))
        source = sha(content[p].encode())
        before = sha((attempts[i - 1]["content"][p] if i else design.update(n)[p]).encode())
        body = digest(content)
        opcodes.extend(["read", "edit"])
        edit = trace.frames[len(opcodes) - 1].event
        exact(
            [edit.path, edit.before, edit.after, edit.artifact],
            [sha(p.encode()), before, source, body],
        )
        score = checks.expected_probe(n, content)
        if rerun:
            exact(checks.probe(n, content), score)
        local.append(int(score["passed"]))
        if run.verification:
            exact(score, probes[i])
            opcodes.append("check")
            event = trace.frames[len(opcodes) - 1].event
            exact(
                [event.response, event.passed, event.artifact],
                [digest(score), score["passed"], body],
            )
    exact([f.event.kind for f in trace.frames], opcodes)
    first = trace.frames[2 if seen else 0].event
    exact(
        [first.path, first.source],
        [sha(expected_path.encode()), sha(design.update(n)[expected_path].encode())],
    )
    if seen:
        exact(trace.frames[0].event.request, record["lookup"][0]["request"])
    measurement = assess(trace, record["seal"], body)
    exact(measurement.model_dump(), record["result"])
    need(measurement.accepted is None and not measurement.stale)
    exact(
        [measurement.shown, measurement.detailed, measurement.followed, measurement.edited],
        [seen] * 4,
    )
    exact(
        [measurement.checks, measurement.revised, measurement.corrected, measurement.verified],
        [
            len(probes),
            len(attempts) == 2,
            len(attempts) == 2 and bool(local[-1]),
            bool(run.verification and local[-1]),
        ],
    )
    target = int(expected_path == design.path(case["name"]))
    return dict(
        block=n,
        arm=a,
        material=run.material,
        posts=posts,
        bytes=size,
        shown=int(seen),
        detailed=int(measurement.detailed),
        followed=int(measurement.followed),
        edited=int(measurement.edited),
        checks=measurement.checks,
        corrected=int(measurement.corrected),
        verified=int(measurement.verified),
        target=target,
        local_before=local[0],
        local_after=local[-1],
        screen=target * local[-1],
    )


def counts(rows):
    design.verify_order([(r["block"], r["arm"]) for r in rows])
    for row in rows:
        case = design.block(row["block"])
        a = row["arm"]
        mem = a in "GB"
        check = a in "VB"
        shown = int(mem and case["clear"])
        need(0 <= row["bytes"] <= 3672 and bool(row["bytes"]) == bool(shown))
        exact([row[k] for k in ("shown", "detailed", "followed", "edited")], [shown] * 4)
        need(0 <= row["corrected"] <= int(check))
        exact(row["checks"], int(check) + row["corrected"])
        exact(row["posts"], 8 + row["corrected"] * 5)
        exact(row["screen"], row["local_after"] * row["target"])
        exact(row["verified"], int(check) * row["local_after"])
    fields = "shown detailed followed edited checks corrected verified posts".split()
    return {
        a: {key: sum(r[key] for r in rows if r["arm"] == a) for key in fields}
        for a in design.ARMS
    }


def summary(rows):
    return dict(actions=counts(rows), outcomes={k: design.rollup(rows, k) for k in OUTCOMES})


def load_chain(folder, *, capture=False, audit=False):
    directory(folder)
    plan = design.schedule()
    design.verify_order(plan)
    labels = [f"{i:02d}.json" for i in range(1, len(plan) + 1)] + ["complete.json", RESULT]
    listed = sorted(p.name for p in folder.iterdir())
    exact(listed, labels[: len(listed)])
    code = version()
    link = code
    image = None
    records = []
    rows = []
    for seq, (n, a) in enumerate(plan, 1):
        path = folder / labels[seq - 1]
        if capture and not path.exists():
            record = collect(n, a)
            exact(code, version())
            save(path, dict(block=n, arm=a, entry=record, previous=link))
        packed = load(path, private=True)
        item = packed["entry"]
        exact(packed, dict(block=n, arm=a, entry=item, previous=link))
        if image is None:
            image = item["installation"]
        exact(item["installation"], image)
        row = review(n, a, item, rerun=audit)
        records.append(item["record"])
        rows.append(row)
        link = digest(packed)
        if capture:
            print("PAIRED", seq, n, a, link[:12], flush=True)
    proof = dict(version=code, installation=image, seal=link)
    if capture and not (folder / "complete.json").exists():
        save(folder / "complete.json", proof)
    exact(load(folder / "complete.json", private=True), proof)
    return rows, records, proof


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in MODES)
    if mode == "factor-smoke":
        for n, a in [(1, "N"), (3, "G"), (6, "V"), (8, "B")]:
            review(n, a, collect(n, a), rerun=True)
            print("SMOKE", n, a, flush=True)
        return
    capture = mode == "factors"
    folder = Path("/output" if capture else "/audit")
    rows, records, seal = load_chain(folder, capture=capture, audit=not capture)
    if capture:
        # All observations now closed. Probe all arms without sending further feedback.
        for row, record in zip(rows, records, strict=True):
            for attempt in record["responses"]:
                n = row["block"]
                exact(
                    checks.probe(n, attempt["content"]),
                    checks.expected_probe(n, attempt["content"]),
                )
    result = dict(evidence=seal, rows=rows, results=summary(rows))
    if capture and not (folder / RESULT).exists():
        save(folder / RESULT, result)
    exact(load(folder / RESULT, private=True), result)
    if not capture:
        exact(load(lab.HERE / RESULT), result)
    print("FACTORS", len(rows), digest(result), flush=True)


if __name__ == "__main__":
    lab.isolated(main)
