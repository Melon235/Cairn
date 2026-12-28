"""Second reading from files. No access to the signing key or transport."""

from cloud.codex.p15 import claim
from cloud.codex.p20.p21 import costs

from . import dress, meter
from .core import ZERO, digest, directory, exact, file, load, need


class Readback:
    def __init__(self, root, code, steps):
        directory(root)
        self.root = root
        start = load(root / "start.json", private=True)
        self.public = meter.verify_identity(start, code, steps)
        self.trial = digest(start)
        self.last = ZERO
        self.index = 0
        self.slot = 0

    def take(self, op, data=None):
        self.index += 1
        r = load(self.root / f"{self.index:06}.json", private=True)
        if data is None:
            data = r["payload"]["data"]
        expected = meter.frame(self.trial, self.index, self.last, self.slot, op, data)
        claim.verify(r, self.public, expected)
        self.last = digest(r)
        return data

    def finish(self):
        expected = {"end.json", "start.json"}
        expected.update(f"{i:06}.json" for i in range(1, self.index + 1))
        expected.update(f"artifact-{i:02}.json" for i in range(1, self.slot + 1))
        exact(sorted(p.name for p in self.root.iterdir()), sorted(expected))
        exact(
            load(self.root / "end.json", private=True), dict(root=self.last, length=self.index)
        )


def reconstruct(folder, source, cells, code):
    directory(folder)
    exact(sorted(p.name for p in folder.iterdir()), ["arrivals", "ledger"])
    cursor = Readback(folder / "ledger", code, cells)
    gross = peak = inputs = outputs = 0
    history = {}
    arrived = []
    deliveries = []
    rows = []
    for index, cell in enumerate(cells, 1):
        cursor.slot = index
        record = load(cursor.root / f"artifact-{index:02}.json", private=True)
        key = cell["line"], cell["arm"]
        data = dress.inputs(source, cell, history, cursor.trial)
        cursor.take("begin", dict(cell=cell, material=digest(data)))
        payload = source.script(cell["line"], cell["step"])
        dress.candidate(data, payload, record, record["base"])
        obs = record["observation"]
        actions = meter.observation(cell, obs)
        need(len(actions) <= 24 and actions.count("cairn_verify") <= 2)
        largest = 0
        for n, action in enumerate(actions, 1):
            tip = cursor.last
            request = cursor.take("reserve")
            size, body = request["size"], request["body"]
            need(type(size) is int and 0 < size <= 131072)
            largest = max(size, largest)
            mark = meter.intent(cursor.trial, tip, index, n, body, size)
            upper = costs.PEAK_OBSERVED + gross + costs.RESERVE
            need(upper <= costs.LIMIT and mark not in arrived)
            peak = max(peak, upper)
            info = dict(n=n, body=body, size=size, token=mark)
            exact(request, info | dict(cap=upper))
            cursor.take("arrived", info)
            arrived.append(mark)
            if n == actions.index("write") + 1:
                cursor.take("open", dict(script=digest(payload), base=record["base"]))
            amount = (100 + n) * 300 + 5 * 1200
            cursor.take(
                "settle",
                dict(n=n, token=mark, tool=action, usage=[100 + n, 0, 5], amount=amount),
            )
            gross += amount
            inputs += 100 + n
            outputs += 5
        cursor.take("delivered", dict(content=digest(record), spent=gross))
        history.setdefault(key, []).append(dress.accepted(data["ticket"], record, cursor.last))
        deliveries.append(record)
        rows.append(
            dict(
                position=index,
                **cell,
                **obs,
                max_bytes=largest,
                cumulative=gross,
                chain=cursor.last,
            )
        )
    cursor.take(
        "closed", dict(arrivals=len(arrived), peak=peak, spent=gross, usage=inputs + outputs)
    )
    cursor.finish()
    observed = file(folder / "arrivals", private=True)
    need(observed == "".join(item + "\n" for item in arrived).encode(), "TRANSPORT_DRIFT")
    summary = dict(
        root=cursor.last,
        trial=cursor.trial,
        events=cursor.index,
        arrivals=len(arrived),
        input=inputs,
        output=outputs,
        peak=peak,
        tariff=gross,
        duplicates=0,
    )
    print("RECOUNT", len(rows), len(arrived), cursor.index, cursor.last[:12], flush=True)
    return deliveries, rows, summary
