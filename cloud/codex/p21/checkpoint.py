"""Verify a signed *offline* prefix. Never infer a delivery or grant a restart.

No access to task labels, the Docker broker, an issuer or P1.5. An incomplete
prefix has no demonstrated freshness without a separately trusted earlier tip.
The final commitment, if published, must match the complete ledger.
"""

import re
import sys
from pathlib import Path

from . import dress, judge, meter, recount, warmup
from .core import HERE, ZERO, digest, directory, disconnected, exact, file, load, need, raw


def progress(folder, cells, version, published=None):
    directory(folder)
    exact(sorted(p.name for p in folder.iterdir()), ["arrivals", "ledger"])
    root = folder / "ledger"
    cursor = recount.Readback(root, version, cells)
    inventory = sorted(p.name for p in root.iterdir())
    stats = meter.Counter()
    records = [s for s in inventory if re.fullmatch(r"[0-9]{6}\.json", s)]
    arrivals = []
    complete = False
    delivered = 0
    last_closed = ZERO
    reservation = release = None
    for i, filename in enumerate(records, 1):
        need(filename == f"{i:06}.json" and not complete)
        row = load(root / filename, private=True)
        op = row["payload"]["op"]
        data = row["payload"]["data"]
        previous = cursor.last
        if op == "begin":
            cursor.slot += 1
        cursor.take(op, data)
        if op == "begin":
            need(cursor.slot == delivered + 1 and delivered < len(cells))
            exact(data, dict(cell=cells[delivered], material=meter.token(data["material"])))
            release = None
        elif op == "closed":
            exact(delivered, len(cells))
            exact(cursor.slot, delivered)
            exact(
                data,
                dict(
                    arrivals=len(arrivals),
                    peak=stats.peak,
                    spent=stats.spent,
                    usage=stats.total,
                ),
            )
            cursor.finish()
            complete = True
        else:
            need(cursor.slot == delivered + 1)
            if op == "reserve":
                n = len(stats.calls) + 1
                key = meter.intent(
                    cursor.trial, previous, cursor.slot, n, data["body"], data["size"]
                )
                number, cap = stats.reserve(key, data["size"])
                reservation = dict(n=number, token=key, body=data["body"], size=data["size"])
                exact(data, reservation | dict(cap=cap))
            elif op == "arrived":
                exact(data, reservation)
                stats.arrival(data["token"])
                arrivals.append(data["token"])
            elif op == "open":
                need(stats.arrived and release is None)
                need(re.fullmatch(r"[0-9a-f]{40}", data["base"]))
                exact(data, dict(base=data["base"], script=meter.token(data["script"])))
                release = data
            elif op == "settle":
                action = data["tool"]
                need(action != "write" or release is not None)
                billed = stats.settle(data["token"], data["n"], action, data["usage"])
                exact(
                    data,
                    dict(
                        n=reservation["n"],
                        token=reservation["token"],
                        amount=billed,
                        tool=action,
                        usage=data["usage"],
                    ),
                )
                reservation = None
            else:
                need(op == "delivered" and release is not None)
                receipt = load(root / f"artifact-{cursor.slot:02}.json", private=True)
                exact(release, dict(base=receipt["base"], script=digest(receipt["script"])))
                exact(data, dict(content=digest(receipt), spent=stats.spent))
                stats.close(cells[delivered], receipt["observation"])
                delivered += 1
                last_closed = cursor.last
    expected = ["start.json", *records] + [
        f"artifact-{i:02}.json" for i in range(1, delivered + 1)
    ]
    if complete:
        expected.append("end.json")
    exact(inventory, sorted(expected))
    need(len(set(arrivals)) == len(arrivals))
    need(
        file(folder / "arrivals", private=True) == "".join(s + "\n" for s in arrivals).encode()
    )
    exact(digest(load(root / "start.json", private=True)), cursor.trial)
    exact(sorted(p.name for p in root.iterdir()), inventory, "BUSY")
    if published is not None:
        anchor = published["ledger"]
        need(complete)
        exact(
            [cursor.trial, cursor.last, cursor.index, len(arrivals), delivered],
            [
                anchor["trial"],
                anchor["root"],
                anchor["events"],
                anchor["arrivals"],
                published["verified"],
            ],
        )
    return dict(
        status="RECORDED" if complete else "PREFIX_ONLY",
        authorized=False,
        resume=False,
        published=published is not None,
        trial=cursor.trial,
        events=cursor.index,
        head=cursor.last,
        positions=len(cells),
        last_closed=last_closed,
        delivered=delivered,
        active_position=cursor.slot if cursor.slot > delivered else None,
        arrivals=len(arrivals),
        metered=stats.count,
        unsettled=stats.pending is not None,
    )


def main():
    try:
        disconnected()
        (mode,) = sys.argv[1:]
        need(mode in ("dry", "exercise"))
        dry = mode == "dry"
        cells = warmup.PLAN if dry else meter.STEPS
        published = None
        if any((HERE / f).exists() for f in ("dry.json", "dress.json", "deliveries.csv")):
            published = judge.practice() if dry else judge.verify()
        result = progress(Path("/receipts"), cells, dress.version(), published)
    except Exception:
        print('{"status":"INCONSISTENT_OR_BUSY","authorized":false,"resume":false}')
        return 1
    print(raw(result).decode())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
