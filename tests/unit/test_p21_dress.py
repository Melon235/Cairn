"""Local reservation, separate arrival, read-back and refusal tests."""

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p20.p21 import costs
from cloud.codex.p20.recovery.passive import Passive
from cloud.codex.p21 import checkpoint, core, dress, graph, meter, recount

H = "4" * 64
A = "5" * 64
SLOTS = meter.STEPS[:1]
# Public clock example only. Compare both parents and deliveries across two steps.
GIT_IDS = [
    ("f6d31400d6e749dbb61b21fa549529800dd4739f", "5f2e5be7e570177cc2c6c391b6656320d16f20dc"),
    ("f31e8008733473b6f8fbce79f6e41605a63314e0", "219512d649494f02cdcf5a54c8ee0c23248f2ecb"),
]


def test_exhaustion_preserves_existing_charge():
    book = meter.Counter(history=costs.LIMIT - costs.RESERVE)
    assert book.reserve(H, 131072) == (1, costs.LIMIT)
    book.arrival(H)
    price = book.settle(H, 1, "read", meter.usage(1))
    with pytest.raises(core.Stop, match="BUDGET"):
        book.reserve(A, 1)
    assert book.spent == price and book.peak == costs.LIMIT and not book.pending


@pytest.mark.parametrize(
    "values",
    [
        {"history": None},
        {"history": 0},
        {"history": True},
        {"history": costs.PEAK_OBSERVED - 1},
        {"other": -1},
        {"other": True},
        {"other": costs.LIMIT},
        {"ceiling": costs.LIMIT + 1},
        {"history": costs.LIMIT - costs.RESERVE, "other": 1},
        {"ceiling": costs.PEAK_OBSERVED + costs.RESERVE - 1},
    ],
)
def test_invalid_or_excess_coverage(values):
    book = meter.Counter(**values)
    with pytest.raises(core.Stop, match="BUDGET"):
        book.reserve(H, 27)
    assert book.spent == book.count == 0 and not book.pending


@pytest.mark.parametrize("size", [0, -1, True, 0.5, 131073])
def test_envelope_limit(size):
    with pytest.raises(core.Stop, match="LIMIT"):
        meter.Counter().reserve(H, size)


def test_ambiguity_freezes():
    book = meter.Counter()
    with pytest.raises(core.Stop):
        book.arrival(H)
    book.reserve(H, 3)
    with pytest.raises(core.Stop):
        book.arrival(A)
    with pytest.raises(core.Stop):
        book.reserve(A, 2)
    with pytest.raises(core.Stop):
        book.settle(H, 1, "read", meter.usage(1))
    book.arrival(H)
    for illegal in (
        lambda: book.arrival(H),
        lambda: book.reserve(A, 42),
        lambda: book.settle(H, 2, "read", meter.usage(2)),
        lambda: book.settle(A, 1, "read", meter.usage(1)),
        lambda: book.settle(H, 1, "read", [101, 0, True]),
        lambda: book.settle(H, 1, "read", [101, 0, 0]),
        lambda: book.settle(H, 1, "other", meter.usage(1)),
    ):
        with pytest.raises(core.Stop):
            illegal()
    assert book.pending == H and book.arrived and not book.spent
    assert book.peak == costs.PEAK_OBSERVED + costs.RESERVE


def test_no_25th():
    book = meter.Counter()
    for i in range(1, 25):
        key = core.digest(i)
        book.reserve(key, 103)
        book.arrival(key)
        book.settle(key, i, "read", meter.usage(i))
    with pytest.raises(core.Stop, match="LIMIT"):
        book.reserve(H, 1)
    assert book.spent == sum(meter.bill(i) for i in range(1, 25))


@pytest.mark.parametrize("arm", ["N", "G", "B"])
@pytest.mark.parametrize("k", range(1, 5))
def test_tool_limits(arm, k):
    cell = dict(step=k, arm=arm)
    detail = int(arm != "N")
    choices = meter.sequence(arm, k, detail, detail)
    row = dict(
        checked=int(arm == "B"),
        detail=detail,
        shown=detail,
        lead=detail,
        route="ENTRY" if detail else "NATIVE",
        messages=len(choices),
    )
    assert meter.observation(cell, row) == choices
    for field in ["checked", "detail", "shown", "messages"]:
        with pytest.raises(core.Stop):
            meter.observation(cell, dict(row, **{field: row[field] + 1}))
    with pytest.raises(core.Stop):
        meter.observation(cell, dict(row, lead=True))
    assert choices.count("write") == 2
    assert choices.count("cairn_verify") == int(arm == "B")
    assert choices.count("cairn_read") == detail


def recorded(tmp_path):
    root = tmp_path / "run"
    root.mkdir(mode=0o700)
    log = root / "ledger"
    log.mkdir(mode=0o700)
    source = dress.Practice()
    cell = SLOTS[0]
    with Passive(root / "arrivals") as sink:
        session = meter.Book(log, H, SLOTS, sink)
        request = dress.inputs(source, cell, {}, session.trial)
        session.begin(cell, core.digest(request))
        plan = meter.sequence("N", 1, 0, 0)
        for n, tool in enumerate(plan, 1):
            token = session.reserve(core.digest(n), 10)
            session.arrived(token=token, n=n, body=core.digest(n), size=10)
            if n == plan.index("write") + 1:
                session.open(source.script(1, 1), GIT_IDS[0][0])
            session.settle(token, n, tool, meter.usage(n))
        session.deliver(
            dict(
                base=GIT_IDS[0][0],
                commit=GIT_IDS[0][1],
                script=source.script(1, 1),
                build=request["ticket"]["build"],
                observation=dict(
                    checked=0, detail=0, lead=0, shown=0, messages=len(plan), route="NATIVE"
                ),
            )
        )
        session.finish()
        with pytest.raises(core.Stop):
            session.begin(cell, H)
        with pytest.raises(core.Stop):
            meter.Book(log, H, SLOTS, sink)
    return root


def test_independent_replay(tmp_path):
    root = recorded(tmp_path)
    artifacts, rows, stats = recount.reconstruct(root, dress.Practice(), SLOTS, H)
    assert stats["events"] == 22 and stats["arrivals"] == 6
    assert rows[0]["cumulative"] == stats["tariff"]
    assert artifacts[0]["script"] == dress.Practice().script(1, 1)
    assert graph.verify(dress.Practice(), SLOTS, artifacts) == 3


@pytest.mark.parametrize(
    "case",
    [
        "foreign",
        "trailing",
        "gap",
        "early",
        "ledger",
        "replace",
        "changed",
        "duplicate",
        "reorder",
        "omitted",
        "other",
        "artifact",
        "fork",
    ],
)
def test_replay_stops(tmp_path, case):
    root = recorded(tmp_path)
    log = root / "ledger"
    arrivals = root / "arrivals"
    original = arrivals.read_bytes().splitlines(keepends=True)
    args = [root, dress.Practice(), SLOTS, H]
    if case == "foreign":
        args[-1] = A
    elif case == "trailing":
        (log / "000900.json").write_text("{}")
    elif case == "gap":
        (log / "000010.json").rename(log / "lost")
    elif case == "early":
        (log / "end.json").write_text("{}")
    elif case == "ledger":
        target = log / "000002.json"
        event = core.load(target)
        event["payload"]["data"]["cap"] -= 1
        target.write_bytes(core.raw(event))
    elif case == "replace":
        (log / "000002.json").write_bytes((log / "000012.json").read_bytes())
    elif case == "changed":
        (log / "start.json").write_bytes(b'{"public":1,"public":2}')
    elif case == "duplicate":
        arrivals.write_bytes(b"".join(original + [original[0]]))
    elif case == "reorder":
        arrivals.write_bytes(b"".join(original[::-1]))
    elif case == "omitted":
        arrivals.write_bytes(b"".join(original[:-1]))
    elif case == "other":
        (root / "unregistered").write_text("")
    elif case == "artifact":
        path = log / "artifact-01.json"
        d = core.load(path)
        d["script"][next(iter(d["script"]))] += " "
        path.write_bytes(core.raw(d))
    else:
        (log / "000001.json").rename(root / "outside")
        (log / "000001.json").symlink_to(root / "outside")
    with pytest.raises((ValueError, FileNotFoundError, KeyError, InvalidSignature)):
        recount.reconstruct(*args)
    with pytest.raises((ValueError, FileNotFoundError, KeyError, InvalidSignature)):
        checkpoint.progress(root, SLOTS, args[-1])


@pytest.mark.parametrize("why", ["corrupt", "remove", "start", "extra"])
def test_rollback_denies_new_intent(tmp_path, why):
    log = tmp_path / "log"
    log.mkdir(mode=0o700)
    with Passive(tmp_path / "raw") as sink:
        session = meter.Book(log, H, SLOTS, sink)
        session.begin(SLOTS[0], H)
        if why == "corrupt":
            (log / "000001.json").write_text("{}")
        elif why == "remove":
            (log / "000001.json").rename(tmp_path / "missing")
        elif why == "start":
            (log / "start.json").write_text("{}")
        else:
            (log / "000003.json").write_text("{}")
        with pytest.raises(core.Stop):
            session.reserve(H, 10)
        assert not sink.expected and not sink.check()


@pytest.mark.parametrize("tool", [False, True])
def test_loopback_stream_and_recomputed_usage(monkeypatch, tool):
    import shutil
    import subprocess
    from types import SimpleNamespace

    from cloud.codex.p21 import wire

    # The production reviewer uses the namespace's fixed system PATH.
    # Run the same reviewer script with the developer's absolute node in unit tests.
    def local_review(command, **opts):
        node, path = command
        assert node == "node" and path.name == "review.mjs"
        return subprocess.run([shutil.which(node), path], **opts)

    monkeypatch.setattr(
        wire.gate,
        "subprocess",
        SimpleNamespace(run=local_review, PIPE=subprocess.PIPE, DEVNULL=subprocess.DEVNULL),
    )
    content = [("read", {"file_path": "app/demo.py"})] if tool else []
    body, counts = wire.response(5, content, "" if tool else "DONE")
    assert counts == meter.usage(5)
    assert body.endswith(b'event: message_stop\ndata: {"type": "message_stop"}\n\n')
    old = wire.respond

    def changed(target, n, calls, message):
        old(target, n + 1, calls, message)

    monkeypatch.setattr(wire, "respond", changed)
    with pytest.raises(core.Stop, match="DRIFT"):
        wire.response(5, content, "" if tool else "DONE")


def test_local_hook_rejects_aliases_reentry_and_unapproved_tools(tmp_path):
    import shutil
    import subprocess

    script = r"""
import {strict as assert} from "node:assert";
import {linkSync, mkdirSync, symlinkSync, unlinkSync, writeFileSync} from "node:fs";
import {pathToFileURL} from "node:url";
const {apply, safeFile} = await import(pathToFileURL(process.argv[2]));
const file = "app/core.py";
const test = "check/sample.json";
const spec = {root: process.cwd(), tools:["cairn_read","read","write","cairn_verify"],
  read:[file], write:[test, file]};
mkdirSync("app");
mkdirSync("check");
writeFileSync(file, "pass\n");
assert(safeFile(spec, file, false));
assert(!safeFile(spec, "app/../" + file, false));
assert(!safeFile(spec, "app/different.py", true));
assert(!safeFile(spec, test, false));
assert(safeFile(spec, test, true));
symlinkSync("missing", test);
assert(!safeFile(spec, test, true));
unlinkSync(test);
symlinkSync("../" + file, test);
assert(!safeFile(spec, test, true));
unlinkSync(test);
linkSync(file, test);
assert(!safeFile(spec, test, true));
assert(!safeFile(spec, file, false));
unlinkSync(test);
const hooks = {};
let tools;
await apply({on: (name, hook) => {hooks[name]=hook;},
  workingDirectory: {ensure: async () => spec.root}}, spec);
const agent = {ctx:{tools:{restrict: r=>{tools=r.allow;}}}, session:{id:1}};
hooks["agent/created"]({agent});
assert.deepEqual(tools,spec.tools);
assert.throws(()=>hooks["agent/created"]({agent}));
const stream = {purpose:"main", provider:"deepseek-official", model:"deepseek-flash", sessionId:1};
const next = () => 1;
assert.equal(hooks["llm/stream"](stream,next), 1);
for (const c of [{purpose:"compaction"},{provider:"other"},{model:"other"},{sessionId:2}]) {
  assert.throws(()=>hooks["llm/stream"]({...stream,...c},next));
}
const run = (name, args, options={}, action=next) =>
  hooks["tools/execute"]({agent, name, arguments:args, ...options},action);
const target = {file_path:file}, value = {...target,content:"pass\n"};
const sample = {file_path:test,content:"{}"};
const verify = {ref:"V1-0123456789abcdef"};
for (const args of [["shell",{}],["read",target,{parent:1}],["read",target,{agent:{}}],
    ["read",{...target,extra:true}],["read",{file_path:"README.md"}],["cairn_read",{ref:"Z1"}],
    ["write",value],["write",{...sample,content:"a".repeat(32769)}],
    ["write",{...sample,content:"\0"}],["cairn_verify",verify]]) {
  await assert.rejects(run(...args),/Outside the offline/);
}
assert.equal(await run("cairn_read",{ref:"E1"}),1);
const first = run("read",target);
await assert.rejects(run("read",target));
assert.equal(await first,1);
assert.equal(await run("write",sample),1);
await assert.rejects(run("read",target));
await assert.rejects(run("write",sample));
assert.equal(await run("write",value),1);
await assert.rejects(run("cairn_verify", {ref:"xyz"}));
assert.equal(await run("cairn_verify", verify),1);
await assert.rejects(run("cairn_verify", verify));
"""
    subprocess.run(
        [shutil.which("node"), "--input-type=module", "-", core.HERE / "fence.mjs"],
        cwd=tmp_path,
        input=script.encode(),
        env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
        check=True,
        timeout=15,
    )


@pytest.mark.parametrize(
    "case", ["intact", "gap", "tamper", "stale", "arm", "swapped", "unsafe"]
)
def test_independent_history(case):
    source = dress.Practice()
    cells = [dict(line=1, arm="N", step=i) for i in (1, 2)]
    delivered = [
        dict(base=before, commit=after, script=source.script(1, i))
        for i, (before, after) in enumerate(GIT_IDS, 1)
    ]
    if case == "intact":
        assert graph.verify(source, cells, delivered) == 5
        return
    if case == "gap":
        cells, delivered = cells[1:], delivered[1:]
    elif case == "tamper":
        delivered[1]["script"]["app/clock.py"] += "# extra\n"
    elif case == "stale":
        delivered[1]["base"] = delivered[0]["commit"]
    elif case == "arm":
        cells[0]["arm"] = "B"
    elif case == "swapped":
        delivered.reverse()
    elif case == "unsafe":
        delivered[0]["script"]["../escape"] = "x"
    with pytest.raises(core.Stop):
        graph.verify(source, cells, delivered)


def test_final_checkpoint_requires_exact_published_head(tmp_path):
    root = recorded(tmp_path)
    _, rows, ledger = recount.reconstruct(root, dress.Practice(), SLOTS, H)
    published = dict(ledger=ledger, verified=1)
    state = checkpoint.progress(root, SLOTS, H, published)
    assert state["last_closed"] == rows[0]["chain"]
    assert state["published"] and state["status"] == "RECORDED"
    assert state["delivered"] == 1 and state["head"] == ledger["root"]
    assert not state["authorized"] and not state["resume"]
    assert state["metered"] == state["arrivals"] == 6
    assert not state["unsettled"] and state["active_position"] is None
    for name in ("root", "trial", "events", "arrivals"):
        with pytest.raises(core.Stop):
            checkpoint.progress(root, SLOTS, H, dict(published, ledger=ledger | {name: A}))


def test_in_progress_can_be_observed_but_never_resumed(tmp_path):
    root = tmp_path / "trial"
    root.mkdir(mode=0o700)
    log = root / "ledger"
    log.mkdir(mode=0o700)

    def observe():
        before = {p: p.read_bytes() for p in log.iterdir()}
        result = checkpoint.progress(root, SLOTS, H)
        assert (
            result["status"] == "PREFIX_ONLY"
            and not result["resume"]
            and not result["authorized"]
        )
        assert result["delivered"] == 0 and result["last_closed"] == core.ZERO
        assert before == {p: p.read_bytes() for p in log.iterdir()}
        return result

    with Passive(root / "arrivals") as sink:
        session = meter.Book(log, H, SLOTS, sink)
        assert observe()["active_position"] is None
        session.begin(SLOTS[0], A)
        assert observe()["active_position"] == 1
        issued = session.reserve(H, 512)
        state = observe()
        assert state["unsettled"] and not state["arrivals"]
        session.arrived(token=issued, n=1, body=H, size=512)
        state = observe()
        assert state["unsettled"] and state["arrivals"] == 1 and state["metered"] == 0
        session.settle(issued, 1, "read", meter.usage(1))
        state = observe()
        assert not state["unsettled"] and state["arrivals"] == state["metered"] == 1
        with pytest.raises(core.Stop):
            checkpoint.progress(root, SLOTS, H, dict(ledger={}))


@pytest.mark.parametrize("dry", [False, True])
def test_published_rehearsal_cannot_authorize(dry):
    from cloud.codex.p21 import judge

    result = judge.practice() if dry else judge.verify()
    assert result["verified"] == (6 if dry else 72)
    assert result["verified_commits"] == (18 if dry else 162)
    assert result["builds"] == (18 if dry else 162)
    assert result["paths"] == (36 if dry else 432)
    assert result["calls"] == (420 if dry else 13464)
    assert not result["authorized"] and result["paid"] == 0
    assert result["real_model"] is False
    assert result["enrollment"]["real"] is False and not result["enrollment"]["retries"]
    assert result["enrollment"]["reserve"] == costs.RESERVE
    ledger = result["ledger"]
    assert ledger["events"] == 3 * (result["verified"] + ledger["arrivals"]) + 1
    assert ledger["duplicates"] == 0 and ledger["peak"] <= costs.LIMIT
    assert ledger["arrivals"] == sum(a["messages"] for a in result["arms"].values())


@pytest.mark.parametrize(
    "bad",
    ["order", "repeat", "wrong", "usage", "cost", "attempt", "proof", "duplicate", "missing"],
)
def test_public_dry_run_readback_rejects_edits(bad):
    from cloud.codex.p21 import judge

    data = core.load(core.HERE / "dry.json")
    rows, ledger = data["positions"], data["summary"]["ledger"]
    if bad == "order":
        rows.reverse()
    elif bad == "repeat":
        rows[1]["chain"] = rows[0]["chain"]
    elif bad == "wrong":
        rows[1]["arm"] = "B"
    elif bad == "usage":
        ledger["input"] += 1
    elif bad == "cost":
        rows[-1]["cumulative"] -= 1
    elif bad == "attempt":
        ledger["arrivals"] += 1
    elif bad == "proof":
        rows[0]["proof"] = rows[-1]["proof"]
    elif bad == "duplicate":
        ledger["duplicates"] = 1
    else:
        rows.pop()
    with pytest.raises(ValueError):
        judge.table(rows, ledger, dress.version(), dry=True)
