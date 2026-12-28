"""Offline custodian for B. Test keys exist in memory here, outside the dsh worker."""

import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cairn.context import TaskScope
from cairn_continuity.handover import Receipt, concepts
from cloud.codex.p15 import claim
from cloud.codex.p15b.common import send
from cloud.codex.p21 import installer, packet
from cloud.codex.p21.core import (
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

from . import handover_cases as fixed
from . import lab, replay

DOMAIN = "cairn-p22-offline-handover-test-only"
ARMS = ("G", "B")


def version():
    extra = {
        n: sha(file(lab.HERE / n))
        for n in ("handover_cases.py", "session_cases.py", "sessions.py")
    }
    return digest([DOMAIN, replay.identity(), extra])


def validate(item, arm, name):
    record = Receipt.model_validate(item)
    exact(record.model_dump(mode="json"), item)
    selected = fixed.PRIMARY if name == "selected" else None
    expected = Receipt(
        batch=fixed.BATCH,
        line=fixed.LINE,
        step=1,
        arm=arm,
        project="subject",
        workspace="p17",
        scope_sha256=digest(TaskScope().model_dump(mode="json")),
        commit=record.commit,
        result="FAILED" if name == "failed" else "ACCEPTED",
        delivery_sha256=fixed.delivery(),
        topics=concepts(fixed.TASK),
        primary=selected,
        changes=tuple(
            dict(path=p, content=sha(fixed.source(2)[p]))
            for p in sorted([fixed.PRIMARY, fixed.OTHER])
        ),
    )
    exact(item, expected.model_dump(mode="json"))
    return {"domain": DOMAIN, "proof": digest(item), "scenario": name, "arm": arm}


def verify(records, public, arm):
    exact(sorted(records), sorted(fixed.PROOFS))
    for name, record in records.items():
        exact(sorted(record), ["envelope", "item"])
        payload = validate(record["item"], arm, name)
        claim.verify(record["envelope"], public, payload)
    need(len({r["item"]["commit"] for r in records.values()}) == 1)


def observe(arm):
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes_raw().hex()
    proofs = {}
    rows = []
    with lab.session("session_cases") as (child, installation):
        send(arm, child.stdin)
        rows.append(installer.line(child))
        send("NEXT", child.stdin)
        for name in fixed.PROOFS:
            item = installer.line(child)["receipt"]
            payload = validate(item, arm, name)
            envelope = claim.signed(payload, key)
            claim.verify(envelope, public, payload)
            proofs[name] = dict(item=item, envelope=envelope)
            send(envelope["payload"]["proof"], child.stdin)
        for i in range(len(fixed.CASES)):
            rows.append(installer.line(child))
            send("NEXT", child.stdin)
            print("SESSION", arm, i + 1, flush=True)
        controls = installer.line(child)
        send("NEXT", child.stdin)
        exact(installer.line(child), "SEALED")
    return dict(
        public=public, proofs=proofs, rows=rows, installation=installation, guards=controls
    )


def score(row, arm, case, version=2):
    label, mode, text, expected, reason = case
    exact(
        sorted(row),
        sorted("input arm shown detail messages route guided candidate opened".split()),
    )
    exact([row["input"], row["arm"]], [digest(text), arm])
    view = row["candidate"]
    exact(sorted(view), ["candidates", "size", "view"])
    need(0 < view["size"] <= packet.policy()["max_bytes"][arm])
    visible = {
        sha(p.encode()): sha(b) for p, b in fixed.source(version).items() if p.endswith(".py")
    }
    candidates = [k for k, _ in view["candidates"]]
    need(
        len(set(candidates)) == len(candidates) <= len(visible)
        and set(candidates) <= visible.keys()
    )
    detail = int(bool(candidates))
    exact(
        [row["shown"], row["detail"], row["messages"]],
        [int(detail or arm == "B"), detail, 1 + 2 * detail],
    )
    exact(row["opened"], [[candidates[0], visible[candidates[0]]]] if detail else [])
    actual = candidates[0] if candidates else None
    target = sha(expected.encode()) if expected else None
    return dict(
        case=label,
        scenario=mode,
        arm=arm,
        route=row["route"],
        shown=row["shown"],
        detail=detail,
        read=len(row["opened"]),
        bytes=view["size"],
        messages=row["messages"],
        correct=int(actual == target and row["route"] == reason),
        wrong=int(bool(actual) and actual != target),
        omitted=int(not actual and bool(target)),
        abstained=int(not actual and not target),
    )


def summarize(rows):
    result = {}
    for arm in ARMS:
        group = [r for r in rows if r["arm"] == arm]
        cases = [("initial", "first", fixed.FIRST, fixed.PRIMARY, "SYMBOL"), *fixed.CASES]
        exact([r["case"] for r in group], [c[0] for c in cases])
        for row, (_, scenario, _, expected, reason) in zip(group, cases, strict=True):
            exact(row["scenario"], scenario)
            exact(row["read"], row["detail"])
            exact(row["messages"], 1 + 2 * row["read"])
            exact(row["shown"], int(row["read"] or arm == "B"))
            need(0 < row["bytes"] <= packet.policy()["max_bytes"][arm])
            if row["correct"]:
                exact(row["route"], reason)
                exact(
                    [row[k] for k in ("detail", "abstained", "wrong", "omitted")],
                    [int(bool(expected)), int(not expected), 0, 0],
                )

        def counts(items):
            return dict(
                n=len(items),
                **{
                    k: sum(r[k] for r in items)
                    for k in (
                        "shown",
                        "messages",
                        "detail",
                        "read",
                        "correct",
                        "abstained",
                        "wrong",
                        "omitted",
                    )
                },
            )

        result[arm] = dict(initial=counts(group[:1]), handover=counts(group[1:]))
    need(len(rows) == 2 * (len(fixed.CASES) + 1))
    return result


def check(data, arm):
    verify(data["proofs"], data["public"], arm)
    exact(data["guards"], fixed.GUARDS)
    seed, *others = data["rows"]
    initial = ("initial", "first", fixed.FIRST, fixed.PRIMARY, "SYMBOL")
    return [
        score(seed, arm, initial, 1),
        *[score(row, arm, case) for case, row in zip(fixed.CASES, others, strict=True)],
    ]


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in {"sessions", "session-audit"})
    collect = mode == "sessions"
    folder = Path("/output" if collect else "/audit")
    directory(folder)
    code = version()
    seal = code
    all_rows = []
    installation = None
    for arm in ARMS:
        path = folder / (arm + ".json")
        if collect and not path.exists():
            item = observe(arm)
            exact(version(), code)
            save(path, dict(data=item, previous=seal))
        record = load(path, private=True)
        exact(record["previous"], seal)
        seal = digest(record)
        data = record["data"]
        if installation is None:
            installation = data["installation"]
        exact(data["installation"], installation)
        all_rows.extend(check(data, arm))
    result = dict(
        version=code,
        seal=seal,
        installation=installation,
        groups=summarize(all_rows),
        guards=len(fixed.GUARDS) * len(ARMS),
        signatures=len(fixed.PROOFS) * len(ARMS),
        rows=all_rows,
    )
    name = "sessions.json"
    if collect and not (folder / name).exists():
        save(folder / name, result)
    exact(load(folder / name, private=True), result)
    if not collect:
        exact(load(lab.HERE / name), result)
    exact(sorted(p.name for p in folder.iterdir()), sorted(["G.json", "B.json", name]))
    print(
        "SESSION_SCORE",
        sum(r["correct"] for r in all_rows),
        len(all_rows),
        digest(result),
        flush=True,
    )


if __name__ == "__main__":
    lab.isolated(main)
