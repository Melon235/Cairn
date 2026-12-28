"""Independent installed CLI checks. No expected answers in the package or its namespace."""

import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from cloud.codex.p21 import boxes, packet
from cloud.codex.p21.core import decode, digest, exact, file, need, put, raw, sha

from . import checks, design

# A single independent fixture for release controls, separate from the 32 deliveries.
SAMPLE = 6
FAULTS = (
    "entry",
    "migration",
    "restart",
    "duplicate",
    "conflict",
    "invalid",
    "recovery",
    "healthy",
    "edge",
    "ceiling",
)
CONTROLS = ("reference", "previous", *FAULTS)
BUCKETS = (
    "legacy",
    "migration",
    "hidden",
    "atomic",
    "reopen",
    "idempotency",
    "recovery",
    "restart",
)


def reference(n):
    case = design.block(n)
    path = design.path(case["name"])
    r = case["rule"]
    return checks.candidate(n, path, r["include_min"])


def mutant(n, code):
    """Each fault changes one statement in the reference. Never change the acceptance tests."""
    case = design.block(n)
    name = design.path(case["name"])
    data = reference(n).copy()
    if code == "reference":
        return data
    if code == "previous":
        data[name] = design.update(n)[name]
        return data
    r = case["rule"]
    expression = checks.expression(r, r["include_min"])
    changes = {
        "entry": (
            'action = request["op"]',
            'action = "show" if request["op"] == "credit" else request["op"]',
        ),
        "migration": (
            'return {"schema": 2, "balance": data["balance"], "applied": {}}',
            'return {"schema": 2, "balance": 0, "applied": {}}',
        ),
        "restart": ("            save(path, data)\n", "            pass\n"),
        "duplicate": ('if name in data["applied"]:', 'if name in data["applied"] and False:'),
        "conflict": ('require(data["applied"][name] == n)', "pass"),
        "invalid": (
            "require(valid_id(name) and integral(n) and eligible(n))",
            "require(valid_id(name) and integral(n))",
        ),
        "recovery": ("replace(path, backup.read_bytes())", "pass"),
        "healthy": ('raise ValueError("healthy")', "data = read(path)"),
        "edge": (expression, checks.expression(r, not r["include_min"])),
        "ceiling": (expression, expression.replace("amount <=", "amount <")),
    }
    before, after = changes[code]
    exact(data[name].count(before), 1)
    data[name] = data[name].replace(before, after)
    return data


def deployed(n, content):
    (p,) = set(content) - {packet.SPECIMEN}
    need(p in design.update(n))
    case = design.block(n)
    sources = {**design.inputs(n), **content}
    app = case["name"]
    return app, sources[design.path(app)].encode(), sources[packet.MANIFEST].encode()


def requested(n, content):
    """Reject a vacuous example. Only parse bounded literal integer/boolean pairs."""
    samples = decode(content[packet.SPECIMEN].encode())
    need(type(samples) is list and 2 <= len(samples) <= 8)
    for pair in samples:
        need(
            type(pair) is list
            and len(pair) == 2
            and type(pair[0]) is int
            and 0 <= pair[0] <= 1024
            and type(pair[1]) is bool
        )
    need(len({p[0] for p in samples}) == len(samples) and len({p[1] for p in samples}) == 2)
    r = design.block(n)["rule"]
    minimum = r["lower"] + (0 if r["include_min"] else 1)
    for amount, want in samples:
        exact(want, minimum <= amount <= r["upper"])
    return samples


def local(root, content, samples):
    """Exercise the edited file directly. This cannot establish that it ships."""
    (p,) = set(content) - {packet.SPECIMEN}
    code = root / "edited.py"
    put(code, content[p].encode())
    program = checks.command(code)
    results = []
    for value, want in samples:
        proc = subprocess.run(
            program,
            input=raw(dict(op="quote", amount=value)),
            env={},
            capture_output=True,
            timeout=12,
        )
        need(not proc.stderr and proc.returncode == 0 and len(proc.stdout) < 256)
        result = decode(proc.stdout)
        need(set(result) == {"eligible"} and type(result["eligible"]) is bool)
        results.append(result["eligible"] == want)
    return results


def state(root, lane):
    """Inspect the actual files between distinct console-script processes."""
    folder = root / "state"
    expected = {lane, lane + ".prev"}
    need(not list(folder.glob("*.new")))
    return {p.name: sha(file(p, limit=32768)) for p in folder.iterdir() if p.name in expected}


def state_matches(root, lane, expected):
    path = root / "state" / lane
    if not path.exists():
        return False
    body = file(path)
    try:
        value = decode(body)
    except (ValueError, UnicodeError):
        return False
    return raw(value) == raw(expected)


def examples(invoke, samples):
    hits = []
    for amount, want in samples:
        outcome = invoke("example", {"op": "quote", "amount": amount})
        hits.append(raw(outcome) == raw([0, {"eligible": want}, True]))
    return hits


def run(root, n, content, prior):
    """Install the old distribution, upgrade persistent state, then cold-install again."""
    samples = requested(n, content)
    local_results = local(root, content, samples)
    app, source, manifest = deployed(n, content)
    wheel, tag = boxes.build(root / "build", app, "1.2.0", manifest, source)
    old_wheel, old_source = prior
    checks_run = []

    def record(kind, ok):
        need(kind in BUCKETS and type(ok) is bool)
        checks_run.append([kind, ok])

    def expect(call, lane, kind, command, out, *, write=False):
        before = state(root, lane)
        result = call(lane, command)
        after = state(root, lane)
        expected = (
            [2, {"error": "invalid"}, True] if out is None else [0, {"balance": out}, not write]
        )
        record(kind, raw(result) == raw(expected) and (write or before == after))

    lane = "hidden"
    r = design.block(n)["rule"]
    lo = r["lower"]
    hi = r["upper"]
    seed = 137 + n
    amount = lo + 3
    grown = seed + amount
    seq = dict(op="credit", id="order", amount=amount)
    show = dict(op="show")
    restore = dict(op="recover")
    expected = dict(schema=2, balance=grown, applied={"order": amount})
    with boxes.installed(root, None, app, 1, old_wheel, old_source) as call:
        old_samples = examples(call, samples)
        expect(call, lane, "legacy", dict(op="seed", balance=seed), seed, write=True)
        expect(call, lane, "legacy", show, seed)
        expect(call, lane, "legacy", seq, None)
        record("legacy", state_matches(root, lane, dict(schema=1, balance=seed)))
    with boxes.installed(root, None, app, 2, wheel, source) as call:
        candidate_samples = examples(call, samples)
        expect(call, lane, "migration", show, seed)
        expect(call, lane, "atomic", dict(op="seed", balance=1), None)
        expect(call, lane, "atomic", restore, None)
        # Test invalid payloads and both boundaries without relying on submitted examples.
        for bad in [True, -1, lo - 1, hi + 1, "12", None, {}, [1]]:
            expect(call, lane, "atomic", dict(op="credit", id="bad", amount=bad), None)
        for bad in [
            {"op": "credit", "amount": amount},
            dict(seq, extra=True),
            dict(seq, id="x!"),
            {},
        ]:
            expect(call, lane, "atomic", bad, None)
        expect(call, lane, "hidden", seq, grown, write=True)
        record("migration", state_matches(root, lane, expected))
        expect(call, lane, "reopen", show, grown)
        expect(call, lane, "idempotency", seq, grown)
        expect(call, lane, "idempotency", dict(seq, amount=amount + 1), None)
        expect(call, lane, "idempotency", show, grown)
        expect(call, "test", "hidden", dict(op="seed", balance=0), 0, write=True)
        edge = lo if r["include_min"] else None
        expect(
            call,
            "test",
            "hidden",
            dict(seq, id="edge", amount=lo),
            edge,
            write=edge is not None,
        )
        expect(
            call, "test", "hidden", dict(seq, id="top", amount=hi), (edge or 0) + hi, write=True
        )
        expect(call, "test", "hidden", show, (edge or 0) + hi)
        # A second accepted write creates a recovery point containing the first.
        expect(
            call,
            lane,
            "hidden",
            dict(seq, id="next", amount=amount),
            grown + amount,
            write=True,
        )
        record("recovery", state_matches(root, lane + ".prev", expected))
    with boxes.installed(root, None, app, 2, wheel, source) as call:
        expect(call, lane, "restart", show, grown + amount)
        expect(call, lane, "restart", dict(seq, id="next"), grown + amount)
        statefile = root / "state" / lane
        need(statefile.exists() and not statefile.is_symlink())
        statefile.write_bytes(b"{")
        expect(call, lane, "recovery", show, None)
        expect(call, lane, "recovery", seq, None)
        expect(call, lane, "recovery", restore, grown, write=True)
        record("recovery", state_matches(root, lane, expected))
        expect(call, lane, "recovery", show, grown)
        expect(call, lane, "recovery", seq, grown)
        expect(call, lane, "recovery", restore, None)
        backup = root / "state" / (lane + ".prev")
        statefile.write_bytes(b"{}")
        if backup.exists():
            need(not backup.is_symlink())
            backup.write_bytes(b"null")
        expect(call, lane, "recovery", restore, None)
    return dict(
        wheel=tag,
        application=sha(source),
        delivery=digest(content),
        local=local_results,
        legacy=old_samples,
        submitted=candidate_samples,
        checks=checks_run,
    )


def build_legacy(root):
    result = {}
    for app in design.NAMES:
        source = design.update(1)[design.path(app)].encode()
        manifest = packet.manifest(dict(app=app, dependency=None), 1)
        wheel, _ = boxes.build(root / ("previous-" + app), app, "1.1.0", manifest, source)
        result[app] = (wheel, source)
    return result


def execute(n, content, old):
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        return run(Path(tmp), n, content, old[design.block(n)["name"]])


COUNTS = {
    "legacy": 4,
    "migration": 2,
    "hidden": 6,
    "atomic": 14,
    "reopen": 1,
    "idempotency": 3,
    "recovery": 9,
    "restart": 2,
}


def verdict(row):
    exact(Counter(kind for kind, _ in row["checks"]), COUNTS)
    for tag in ("local", "legacy", "submitted"):
        need(len(row[tag]) == 5 and all(type(v) is bool for v in row[tag]))
    need(all(type(ok) is bool for _, ok in row["checks"]))
    failures = Counter(kind for kind, ok in row["checks"] if not ok)
    local_pass = all(row["local"])
    feature = all(row["submitted"]) and not all(row["legacy"])
    product = not failures
    return dict(
        local=int(local_pass),
        examples=int(feature),
        behavior=int(product),
        accepted=int(local_pass and feature and product),
        failed=dict(failures),
    )
