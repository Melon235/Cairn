"""Read-only reconstruction. The observer receives no test signing key, VM disk or transport."""

import json
import os
import re
import socket
import sys
from pathlib import Path

from cloud.codex.p15 import claim
from cloud.codex.p18.journal import checked
from evaluation.development.flash.construction.trial import ledger
from evaluation.development.flash.construction.trial.base import digest, encode
from evaluation.development.flash.construction.trial.ledger import require

from .state import DOMAIN

COUNTS = {"cuts": 12, "synthetic": 47, "headroom": 31, "schedule": 78}
SLOTS = {
    "cuts": [*range(1, 12), 20, 21, 22, 23],
    "synthetic": [38],
    "headroom": [99],
    "schedule": [72],
}


def load(path):
    info = path.lstat()
    require(
        path.resolve() == path
        and path.is_file()
        and info.st_size <= 524288
        and info.st_nlink == 1
        and info.st_uid == os.getuid()
        and info.st_mode & 0o777 == 0o400,
        "Invalid artifact",
    )
    data = path.read_bytes()
    item = json.loads(data)
    require(encode(item).encode() == data, "Noncanonical proof")
    return item


def sequence(mode, slot):
    """Independent order of committed events. Denied actions must leave no row."""
    first = ["start", "claim"]
    before = ["begin", "dispatch"]
    end = ["deliver", "decision", "close"]
    normal = before + ["final"] + end
    take = ["claim"]
    if mode == "schedule":
        results = []
        for pos in range(1, 73):
            if pos in {1, 11, 23, 35, 49, 71}:
                results += before + ["lost"] + end
            if pos in {13, 42, 69}:
                results += normal[:4] + take + normal[4:]
            else:
                results += normal
        return first + results
    if mode == "synthetic":
        return first + normal * 37 + ["begin"] + ["dispatch", "tool"] * 10 + take
    if mode == "headroom":
        return first + (before + ["filled"] + end) * 30 + before + ["charged"] + take
    require(mode == "cuts" and slot in SLOTS[mode], "Unregistered cut")
    paths = {
        1: take + normal,
        2: ["begin"] + take,
        3: before + take,
        4: before + take,
        5: before + ["tool"] + take,
        6: normal[:3] + take,
        7: normal[:4] + take + normal[4:],
        8: normal[:5] + take + normal[5:],
        9: normal + take,
        10: before + ["lost", "deliver"] + take + end[1:] + normal,
        11: before + ["lost"] + take,
        20: ["begin"] + take,
        21: normal[:4] + take + normal[4:],
        22: normal,
        23: ["begin"] + take,
    }
    return first + paths[slot]


def order(mode, dispatches):
    if mode != "cuts":
        (ids,) = dispatches.values()
        return ids
    # The first eight calls arrive before the first power cut. Case 3 only reserves.
    return [dispatches[i][0] for i in range(4, 12)] + [
        dispatches[1][0],
        dispatches[10][1],
        dispatches[21][0],
        dispatches[22][0],
    ]


def row(root, item, keys, source, expected=None):
    issuer, signer = keys
    slot = item["slot"]
    run = digest([DOMAIN, keys, slot])
    head = delivery = None
    prior = "0." + "0" * 64
    owner = ""
    stopped = False
    terminal = False
    sent = []
    n = item["length"]
    require(type(n) is int and 1 <= n <= 16384, "Implausible length")
    if expected is not None:
        require(n == len(expected), "Changed event count")
    path = root / f"slot-{slot:03}"
    copies = (path / "primary", path / "replica")
    require({p.name for p in path.iterdir()} == {"primary", "replica"}, "Unexpected artifact")
    for d in copies:
        require(
            sorted(p.name for p in d.iterdir()) == [f"{i:06}" for i in range(1, n + 1)],
            "Incomplete copy",
        )
    for i in range(1, n + 1):
        left, right = (load(d / f"{i:06}") for d in copies)
        require(encode(left) == encode(right), "Different copies")
        data = left["payload"]
        actor, op, grant, event, record = (
            data[k] for k in ("actor", "op", "transfer", "event", "record")
        )
        if expected is not None:
            require(op == expected[i - 1], "Unexpected event")
        claim.verify(
            left,
            signer,
            dict(
                domain=DOMAIN,
                purpose="frame",
                run=run,
                source=source,
                index=i,
                previous=prior,
                actor=actor,
                op=op,
                transfer=grant,
                event=event,
                record=record,
            ),
        )
        before = head["payload"]["state"] if head else None
        pending = before["pending"] if before else None
        if i == 1:
            require(op == "start" and not actor and grant is None, "Invalid registration")
        elif op == "claim":
            require(re.fullmatch("[0-9a-f]{64}", actor) and actor != owner, "Duplicate owner")
            require(
                re.fullmatch("[0-9a-f]{32}", grant["payload"]["challenge"]), "Invalid challenge"
            )
            claim.verify(
                grant,
                signer,
                dict(
                    domain=DOMAIN,
                    purpose="transfer",
                    actor=actor,
                    run=run,
                    source=source,
                    previous=prior,
                    challenge=grant["payload"]["challenge"],
                ),
            )
            owner = actor
            if pending and not delivery:
                stopped = True
        else:
            require(
                not stopped and owner and owner == actor and grant is None,
                "Lost send authority",
            )
        if op == "deliver":
            require(
                terminal
                and not delivery
                and pending
                and record is None
                and len(pending["requests"]) == len(pending["receipts"]) > 0,
                "Invalid delivery",
            )
            claim.verify(
                event,
                issuer,
                dict(
                    domain=DOMAIN,
                    run=run,
                    attempt=pending["attempt"],
                    terminal=prior,
                    lease=pending["lease"],
                    receipts=digest(pending["receipts"]),
                    charge=pending["charged"],
                    outcome="NO_HTTP_USAGE_OR_TOOLS" if pending["lost"] else "COMPLETED",
                ),
            )
            delivery = event
        else:
            claim.verify(record, signer, checked(head, event))
            action = event["action"]
            if action == "receipt":
                bill = event["proof"]["payload"]
                require(not terminal and not delivery, "Late charge")
                if bill["step"] == "lost":
                    terminal = True
                    require(
                        op == "lost"
                        and bill["n"] == 1
                        and not before["ledger"]["retry"]
                        and before["ledger"]["extras"] < ledger.RETRIES,
                        "Ineligible loss",
                    )
                else:
                    tariff = (
                        (1_000_000, 0, 2048) if op in {"filled", "charged"} else (321, 512, 40)
                    )
                    require(
                        bill["usage"]
                        == dict(
                            zip(
                                ("input_tokens", "cache_read_input_tokens", "output_tokens"),
                                tariff,
                                strict=True,
                            )
                        )
                        and bill["model"] == "deepseek-flash"
                        and bill["why"] in {"end_turn", "tool_use"},
                        "Unexpected usage",
                    )
                    terminal = bill["why"] == "end_turn"
                    require(
                        op in ({"filled", "final"} if terminal else {"tool", "charged"}),
                        "Mismatched receipt kind",
                    )
            else:
                require(op == action, "Head event differs")
                if action == "dispatch":
                    identifier = digest(
                        [DOMAIN, run, pending["attempt"], len(pending["requests"]) + 1]
                    )
                    require(
                        event["lease"]
                        == digest(
                            [DOMAIN, run, pending["attempt"], before["generation"], actor]
                        )
                        and event["ticket"]["payload"]["spec"]
                        == digest([DOMAIN, run, pending["contract"]]),
                        "Changed authorization",
                    )
                    require(
                        not terminal and not delivery and event["body"] == identifier,
                        "Bad request ID",
                    )
                    sent.append(identifier)
                if action in {"decision", "close"}:
                    key = "record" if action == "decision" else "decision"
                    require(
                        delivery and event[key] == digest([DOMAIN, "judged", delivery]),
                        "Missing delivery",
                    )
                if action == "close":
                    require(
                        event["chain"]
                        == digest([before["ledger"]["chain"], delivery, event["decision"]]),
                        "Unaccounted close",
                    )
                    delivery = None
                    terminal = False
            head = record
            status = head["payload"]["state"]
            require(status["issuer"] == issuer and status["run"] == run, "Unexpected identity")
        prior = f"{i}.{digest(left)}"
    status = head["payload"]["state"]
    p = status["pending"]
    total = status["ledger"]["spent"]
    paid = total + (p["charged"] if p else 0)
    ceiling = total
    if p:
        ceiling = p["requests"][-1][1] if p["requests"] else total + ledger.CAP
    require(paid <= ceiling <= ledger.LIMIT, "Reservation lost")
    require(
        encode(item)
        == encode(
            dict(
                slot=slot,
                length=n,
                tip=prior,
                blocked=stopped,
                sent=len(sent),
                closed=status["closed"],
                charged=paid,
                ceiling=ceiling,
            )
        ),
        "Invalid end statement",
    )
    return sent


def confirm(root, statement, keys, source, mode):
    require(mode in COUNTS, "Unregistered series")
    data = statement["payload"]
    items = data["items"]
    arrivals = (root / "observer").read_text("ascii").splitlines()
    claim.verify(
        statement,
        keys[1],
        dict(
            domain=DOMAIN,
            purpose="observer",
            mode=mode,
            source=source,
            issuer=keys[0],
            items=items,
            arrivals=digest(arrivals),
        ),
    )
    require([item["slot"] for item in items] == SLOTS[mode], "Missing case")
    require(len(arrivals) == len(set(arrivals)) == COUNTS[mode], "Arrival count")
    planned = set()
    dispatches = {}
    for item in items:
        ids = row(root, item, keys, source, sequence(mode, item["slot"]))
        dispatches[item["slot"]] = ids
        require(
            len(ids) == len(set(ids)) and not planned.intersection(ids), "Repeated dispatch"
        )
        # Slot 3 stops after durable reservation, before the first byte.
        if mode == "cuts" and item["slot"] == 3:
            require(len(ids) == 1 and item["blocked"], "Expected a lone reservation")
            require(ids[0] not in arrivals, "Reservation reached the receiver")
            continue
        group = set(ids)
        require(ids == [v for v in arrivals if v in group], "Session order")
        planned.update(group)
    require(
        planned == set(arrivals) and arrivals == order(mode, dispatches), "Unregistered arrival"
    )
    return len(planned)


def main():
    root = Path("/evidence")
    require(
        __debug__
        and os.statvfs(root).f_flag & os.ST_RDONLY
        and {n for _, n in socket.if_nameindex()} == {"lo"}
        and not Path("/run/docker.sock").exists(),
        "Read-only process required",
    )
    envelope = json.loads(sys.stdin.buffer.read(131072))
    statement = envelope.pop("proof")
    require(all(os.statvfs(d).f_flag & os.ST_RDONLY for d in root.iterdir()), "Writable copy")
    n = confirm(root, statement, **envelope)
    print("RECONSTRUCTED", n)


if __name__ == "__main__":
    main()
