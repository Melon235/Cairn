"""Read-only schedule rules and signed local request accounting.

A synthetic domain, no connection to a provider. One failed, ambiguous or
incomplete write ends this identity. An existing directory is never resumed.
"""

import re
import secrets
from dataclasses import asdict

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15 import claim
from cloud.codex.p20.p21 import costs, design
from cloud.codex.p20.recovery.state import public
from evaluation.development.flash.construction.trial import ledger

from .core import HASH, ZERO, digest, directory, exact, load, need, save

DOMAIN = "p21-loopback-only-1"
TARIFF = dict(
    history_floor=costs.PEAK_OBSERVED,
    additional=0,
    ceiling=costs.LIMIT,
    reserve=costs.RESERVE,
    retries=0,
    real=False,
)
STEPS = [asdict(x) for x in design.plan()]
ROUTES = ("ABSENT", "AMBIGUOUS", "MATCH", "PREVIOUS", "SYMBOL", "ENTRY", "CONTINUATION")


def token(v):
    need(isinstance(v, str) and HASH.fullmatch(v) and v != ZERO)
    return v


def usage(n):
    need(type(n) is int and 1 <= n <= 24)
    return [100 + n, 0, 5]


def bill(n):
    missed, hit, reply = usage(n)
    amount = ledger.price(
        {"input_tokens": missed, "cache_read_input_tokens": hit, "output_tokens": reply}
    )
    exact(amount, 300 * missed + 6 * hit + 1200 * reply)
    return amount


def sequence(arm, step, detail, lead):
    need(arm in design.ARMS and 1 <= step <= 4 and 0 <= lead <= detail <= 1)
    intro = (
        ["cairn_read", "read", "read"] + ["read"] * (1 - lead) if detail else ["read", "read"]
    )
    return (
        intro
        + ["read"] * (1 + int(step > 1))
        + ["write", "write"]
        + (["cairn_verify"] if arm == "B" else [])
        + ["end"]
    )


def observation(cell, row):
    exact(sorted(row), ["checked", "detail", "lead", "messages", "route", "shown"])
    need(all(type(v) is int for k, v in row.items() if k != "route"))
    arm, step = cell["arm"], cell["step"]
    detail, lead = row["detail"], row["lead"]
    if arm == "N":
        exact([row["route"], detail, lead], ["NATIVE", 0, 0])
    else:
        need(row["route"] in ROUTES)
        exact(detail, int(row["route"] not in ("ABSENT", "AMBIGUOUS")))
    path = sequence(arm, step, detail, lead)
    exact(
        [row["checked"], row["shown"], row["messages"]],
        [int(arm == "B"), int(detail or arm == "B"), len(path)],
    )
    return path


class Counter:
    """Conservative coverage until a successful receipt replaces a reservation."""

    def __init__(self, history=costs.PEAK_OBSERVED, ceiling=costs.LIMIT, other=0):
        self.history = history
        self.ceiling = ceiling
        self.other = other
        self.pending = None
        self.total = 0
        self.peak = 0
        self.count = 0
        self.spent = 0
        self.arrived = False
        self.calls = []
        self.finished = False

    def reserve(self, current, size):
        need(not self.finished and self.pending is None and not self.arrived, "NO_REPLAY")
        n = len(self.calls) + 1
        need(n <= 24 and type(size) is int and 0 < size <= 131072, "LIMIT")
        token(current)
        need(costs.fits(self.history, self.spent, self.other, self.ceiling), "BUDGET")
        cap = self.history + self.spent + self.other + costs.RESERVE
        self.pending = current
        self.peak = max(cap, self.peak)
        return n, cap

    def arrival(self, current):
        need(
            not self.arrived and self.pending is not None and self.pending == current,
            "UNRESERVED",
        )
        self.arrived = True

    def settle(self, current, n, action, metered):
        need(self.arrived and self.pending == current and not self.finished, "NO_METER")
        exact(n, len(self.calls) + 1)
        exact(metered, usage(n), "USAGE")
        need(action in {"read", "write", "cairn_read", "cairn_verify", "end"})
        debit = bill(n)
        self.spent += debit
        self.total += sum(metered)
        self.count += 1
        self.calls.append(action)
        self.pending = None
        self.arrived = False
        self.finished = action == "end"
        return debit

    def close(self, cell, observed):
        need(self.finished and not self.arrived and self.pending is None, "OPEN")
        exact(self.calls, observation(cell, observed), "TOOL_ORDER")
        self.calls = []
        self.finished = False


def identity(key, code, steps):
    return dict(
        public=public(key),
        domain=DOMAIN,
        nonce=secrets.token_hex(32),
        code=code,
        plan=digest(steps),
        constraints=TARIFF,
    )


def verify_identity(signed, code, steps):
    record = signed["payload"]
    key = token(record["public"])
    expected = dict(
        domain=DOMAIN,
        nonce=token(record["nonce"]),
        code=code,
        plan=digest(steps),
        public=key,
        constraints=TARIFF,
    )
    claim.verify(signed, key, expected)
    return key


def frame(trial, seq, prev, position, op, data):
    return dict(
        domain=DOMAIN, trial=trial, seq=seq, previous=prev, position=position, op=op, data=data
    )


def intent(trial, prior, pos, n, body, size):
    token(body)
    return digest([DOMAIN, trial, prior, pos, n, body, size])


class Book:
    def __init__(self, root, code, steps, sink):
        directory(root)
        need(not list(root.iterdir()), "PRESERVE")
        self.root = root
        self.key = Ed25519PrivateKey.generate()
        self.steps = steps
        self.start = claim.signed(identity(self.key, code, steps), self.key)
        save(root / "start.json", self.start)
        self.trial = digest(self.start)
        self.signer = verify_identity(load(root / "start.json", private=True), code, steps)
        self.seq = 0
        self.position = 0
        self.last = ZERO
        self.stats = Counter()
        self.sink = sink
        self.active = False
        self.final = False

    def write(self, op, data):
        need(not self.final)
        exact(digest(load(self.root / "start.json", private=True)), self.trial, "REGISTRATION")
        if self.seq:
            prior = load(self.root / f"{self.seq:06}.json", private=True)
            exact(digest(prior), self.last, "TIP")
        self.seq += 1
        fields = frame(self.trial, self.seq, self.last, self.position, op, data)
        signed = claim.signed(fields, self.key)
        path = self.root / f"{self.seq:06}.json"
        save(path, signed)
        read = load(path, private=True)
        claim.verify(read, self.signer, fields)
        self.last = digest(read)
        return self.last

    def begin(self, cell, material):
        need(not self.active and self.position < len(self.steps) and not self.final)
        exact(cell, self.steps[self.position], "ORDER")
        self.position += 1
        self.write("begin", dict(cell=cell, material=material))
        self.active = True
        self.released = False

    def reserve(self, body, size):
        need(self.active)
        exact(self.sink.check(), self.stats.count, "OBSERVER")
        exact(sum(1 for _ in self.root.iterdir()), self.seq + self.position, "INVENTORY")
        n = len(self.stats.calls) + 1
        expected = intent(self.trial, self.last, self.position, n, body, size)
        n, cap = self.stats.reserve(expected, size)
        self.message = dict(n=n, body=body, size=size, token=expected)
        self.write("reserve", self.message | dict(cap=cap))
        self.sink.expected.append(expected)
        return expected

    def arrived(self, **message):
        # The passive receiver does no de-duplication or expected-id checking.
        self.sink.receive(message["token"])
        need(self.active)
        exact(message, self.message)
        self.stats.arrival(message["token"])
        self.write("arrived", message)
        return message["n"]

    def open(self, script, base):
        need(self.active and not self.released and self.stats.arrived)
        need(re.fullmatch("[0-9a-f]{40}", base))
        self.write("open", dict(script=digest(script), base=base))
        self.released = True

    def settle(self, token, n, tool, usage):
        need(self.active and (tool != "write" or self.released))
        amount = self.stats.settle(token, n, tool, usage)
        self.write("settle", dict(n=n, token=token, tool=tool, usage=usage, amount=amount))
        return n

    def deliver(self, body):
        need(self.active and self.released)
        self.stats.close(self.steps[self.position - 1], body["observation"])
        exact(self.sink.check(), self.stats.count)
        save(self.root / f"artifact-{self.position:02}.json", body)
        self.active = False
        return self.write("delivered", dict(content=digest(body), spent=self.stats.spent))

    def finish(self):
        need(not self.active and not self.final and self.stats.pending is None)
        exact(self.position, len(self.steps))
        self.write(
            "closed",
            dict(
                arrivals=self.sink.check(),
                peak=self.stats.peak,
                spent=self.stats.spent,
                usage=self.stats.total,
            ),
        )
        self.final = True
        save(self.root / "end.json", dict(root=self.last, length=self.seq))
