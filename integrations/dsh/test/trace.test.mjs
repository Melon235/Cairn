import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { chmodSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { summarize } from "../report.mjs";
import { observe } from "../trace.mjs";
import { validateRoots } from "../sources.mjs";

const memory = {
  head: "1".repeat(40), revision: "2".repeat(40), rules: [],
  evidence: [{ kind: "LESSON", title: "sensitive", sources: ["private.py"], version: "a".repeat(64) }],
  wiki: [{ page_version: "b".repeat(64), body: "sensitive" }],
};

function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), "cairn-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const cwd = join(root, "repo"), dir = join(root, "trace");
  for (const folder of [cwd, dir]) mkdirSync(folder, { mode: 0o700 });
  const events = {};
  const ctx = { on(name, fn) { events[name] = fn; } };
  const session = { id: "sensitive-session" };
  const message = { id: "sensitive-id", source: { kind: "cairn-recall" }, role: "user", content: [{ type:"text", text:"sensitive" }] };
  const begin = observe(ctx, dir);
  const read = () => {
    const [name] = readdirSync(dir);
    const path = join(dir, name);
    assert.equal(statSync(path).mode & 0o077, 0);
    const raw = readFileSync(path, "utf8");
    assert.doesNotMatch(raw, /sensitive|private|\.py|secret|bash|cacheKey|ignored/);
    return raw.trim().split("\n").map(JSON.parse);
  };
  const request = (messages = [message], changes = {}) => {
    const options = { sessionId: session.id, messages, ...changes };
    assert.equal(events["llm/stream"](options, () => 42), 42);
  };
  return { cwd, dir, events, session, message, begin, request, read, ctx };
}

test("trace separates selection, actual exposure, observed paths and explicit citations", t => {
  const { cwd, events, session, message, begin, read, request } = fixture(t);
  begin(session, cwd, memory, message);
  const emit = (name, args, result) => events["tools/result"](
    { agent: { session }, name, arguments: args }, result);
  request([], { purpose: "ignored" });
  request([]);
  emit("read", { file_path: "private.py" }, { value: {} });
  request();
  emit("read", {}, { value: { path: join(cwd, "private.py"), lines: ["sensitive"] } });
  emit("read", { file_path: "../private.py" }, { value: {} });
  emit("edit", { file_path: "private.py" }, { isError: true });
  emit("apply_patch", {}, { value: { operations: [
    { status: "completed", path: "private.py" }, { status: "failed", path: "private.py" },
  ] } });
  emit("bash", { command: "cat private.py" }, { value: { exitCode: 0 } });
  events["session/event"](session, { type: "assistant/message", data: {
    message: { content: [
      { type: "reasoning", text: "ignored [C:E1]" },
      { type: "text", text: "sensitive [C:W1] [C:R2]" },
    ] }, usage: { cacheKey: "secret", inputTokens: 42, outputTokens: 3 },
  } });
  events["session/event"](session, { type: "turn/end" });
  request();
  const rows = read();
  assert.deepEqual(rows.map(r => r.seq), rows.map((_, i) => i + 1));
  assert.deepEqual(rows[0].items.map(r => r.ref), ["E1", "W1"]);
  assert.deepEqual(rows.filter(r => r.event === "request").map(r => r.included), [false, true]);
  const seen = [{ ref: "E1", source: 1 }];
  assert.deepEqual(rows.filter(r => r.event === "tool").map(r => [r.kind, r.outcome, r.links]), [
    ["read", "completed", []], ["read", "completed", seen], ["read", "completed", []],
    ["write", "error", []], ["write", "partial", seen], ["shell", "zero", []],
  ]);
  assert.deepEqual(rows.at(-2).cited, ["W1"]);
  assert.deepEqual(rows.at(-2).tokens, { inputTokens: 42, outputTokens: 3 });
  assert.equal(rows.at(-1).complete, true);
  assert.equal(rows[0].items[0].files[0], rows[4].files[0]);
  const result = summarize(rows);
  assert.equal(result.context.requests, 2);
  assert.equal(result.context.included, 1);
  assert.equal(result.context.tokens.inputTokens, 42);
  assert.equal(result.context.exactTotalTokens, null);
  assert.equal(result.context.usageCoverage.inputTokens, 1);
  assert.deepEqual(result.items[0].reads, [{ request: 2, source: 1 }]);
  assert.deepEqual(result.items[1].citations, [2]);
  assert.equal(summarize(rows.slice(0,-1)).terminal, "incomplete");
  assert.throws(() => summarize(rows.slice(1)), /contiguous/);
});

test("disabled by default, private and outside checkout, no symlinks, disposable on cancellation", t => {
  const { cwd, dir, events, session, message, begin, read, ctx } = fixture(t);
  assert.equal(observe({}), undefined);
  const link = join(cwd, "..", "link");
  symlinkSync(dir, link);
  for (const unsafe of [cwd, link, "."]) {
    assert.throws(() => observe(ctx, unsafe)(session, cwd, memory, message), /directory/);
  }
  chmodSync(dir, 0o755);
  assert.throws(() => begin(session, cwd, memory, message), /private/);
  chmodSync(dir, 0o700);
  const active = observe(ctx, dir);
  active(session, cwd, memory, message);
  events["agent/disposed"]({ agent: { session } });
  assert.equal(read().at(-1).complete, false);
});

test("count detail exposure only when exactly returned text reaches a later request", t => {
  const { cwd, events, session, message, begin, read, request } = fixture(t);
  const item = {version:"e".repeat(64), section_id:"sensitive", kind:"WIKI"};
  begin(session, cwd, { ...memory, more:[item] }, message);
  const content = [{type:"text", text:"private.py"}];
  const cite = () => events["session/event"](session, {type:"assistant/message",
    data:{message:{content:[{type:"text",text:"[C:D1]"}]}}});
  const result = {role:"tool",toolCallId:"private",content};
  request([{ ...message, content:[{type:"text",text:"compacted"}] }]);
  request();
  events["tools/result"]({agent:{session},name:"cairn_read",arguments:{ref:"D1"},callId:"private"},
    {content});
  cite();
  request([{...result,content:[{type:"text",text:"compacted"}]}]);
  cite();
  request([result]);
  cite();
  events["session/event"](session, {type:"turn/end"});
  const log = summarize(read());
  assert.deepEqual(log.context.includedRequests, [2]);
  assert.deepEqual(log.items.at(-1).details, [2]);
  assert.deepEqual(log.items.at(-1).detailRequests, [4]);
  assert.deepEqual(log.displays.heaviest, [{operation:1, kind:"detail", emitted:2, requests:2,
    bytes:Buffer.byteLength("compactedprivate.py"), first:3, last:4}]);
  assert.deepEqual(log.items.at(-1).citations, [4]);
  assert.match(log.items.at(-1).section, /^[0-9a-f]{64}$/);
});

test("only total counters from every request can form a complete turn total", t => {
  const { cwd, events, session, message, begin, read, request } = fixture(t);
  begin(session, cwd, memory, message);
  for (let i = 1; i <= 2; i++) {
    request();
    events["session/event"](session, {type:"assistant/message", data:{
      usage:{totalTokens: 100 + i, inputTokens:12, cacheReadTokens:85, outputTokens:3+i},
    }});
  }
  events["session/event"](session, {type:"turn/end"});
  const rows = read();
  assert.equal(summarize(rows).context.exactTotalTokens, 203);
  assert.equal(summarize(rows.slice(0,-1)).context.exactTotalTokens, null);
  const replies = rows.filter(row => row.event === "assistant");
  replies[1].request = 1;
  assert.equal(summarize(rows).context.exactTotalTokens, null);
});

test("separate test-only edits, bytecode, unchanged repeats and unresolved snapshots", async t => {
  const { cwd, dir, events, session, message, ctx, request, read } = fixture(t);
  for (const source of ["../bad", "src/../../outside", "tests/same", ".git", "/src"]) {
    assert.throws(() => validateRoots(source));
  }
  for (const folder of ["src", "tests", "tests/unit", "src/__pycache__"]) {
    mkdirSync(join(cwd,folder));
  }
  const code = join(cwd,"src/private.py"), original = join(cwd,"tests/unit/private.py");
  writeFileSync(code, "private = 1");
  writeFileSync(original, "assert True");
  const start = observe(ctx, dir, undefined, {roots:validateRoots("src"), checkLabels:true});
  const fact = { kind:"IMPLEMENTATION_FACT", version:"a".repeat(64),
    text:"0123456789ab prior | tests touched: tests/unit/private.py" };
  start(session, cwd, {...memory, evidence:[fact]}, message);
  let seq = 0;
  const run = async (command, ok, action = () => {}) => {
    request();
    const exec = {name:"bash", arguments:{command},callId:String(++seq),agent:{session}};
    const result = await events["tools/execute"](exec, async () => {
      action();
      return {value:{exitCode:ok ? 0 : 1,stderr:{text:ok?"Ran 1 test\nOK":"FAIL: test_private (unit.private.C)"}}};
    });
    events["tools/result"](exec, result);
  };
  const label = "check unit.private.C.test_private";
  await run(label, false);
  writeFileSync(original, "assert False");
  await run(label, true, () => writeFileSync(join(cwd,"src/__pycache__/private.pyc"), "cache"));
  await run(label, true);
  writeFileSync(join(cwd,"tests/unit/new.py"), "assert flag");
  await run("check unit.new", true);
  await run("check unit", true);
  await run(label, true, () => writeFileSync(code, "private = 2"));
  symlinkSync(original,join(cwd,"src/link.py"));
  await run(label, true);
  events["session/event"](session, {type:"turn/end"});
  const report = summarize(read());
  assert.deepEqual(report.items[0].moduleOverlaps, [1,2,3,5,6,7]);
  assert.deepEqual(report.followups, [{failure:1,write:null,rerun:2,status:"PASS_SIGNAL",
    productionChanged:false, testsChanged:true}]);
  assert.equal(report.verification.unchangedReruns,1);
  assert.equal(report.verification.byOrigin.new,1);
  assert.equal(report.verification.byOrigin.mixed,1);
  assert.deepEqual(report.checks.map(c => c.sources.stable), [true,true,true,true,true,false,false]);
});

test("a changed pinned file cannot discharge the minimum, even without full-tree tracking", async t => {
  for (const phase of ["before", "during", "after", "unchanged", "production", "symlink"]) {
    const { cwd, dir, events, session, message, ctx, request, read } = fixture(t);
    for (const folder of ["src", "tests"]) mkdirSync(join(cwd, folder));
    const body = "def test_cap(): assert 4 == 4\n";
    const target = { path:"tests/private.py", symbol:"test_cap", runner:"pytest",
      action:"RUN", content_sha256:createHash("sha256").update(body).digest("hex") };
    const file = join(cwd, target.path);
    writeFileSync(file, body);
    const roots = phase === "production" ? validateRoots("src") : undefined;
    observe(ctx, dir, undefined, {roots})(session, cwd, {...memory, minimum:[target]}, message);
    request();
    const exec = {name:"bash", callId:"private", agent:{session},
      arguments:{command:"pytest tests/private.py::test_cap"}};
    if (phase === "before") writeFileSync(file, "# different\n" + body);
    const result = await events["tools/execute"](exec, async () => {
      if (phase === "before") writeFileSync(file, body);
      if (phase === "during") writeFileSync(file, "def test_cap(): pass\n");
      return {value:{exitCode:0, stdout:{text:"1 passed"}}};
    });
    events["tools/result"](exec, result);
    if (phase === "during") writeFileSync(file, body);
    if (phase === "after") writeFileSync(file, "def test_cap(): pass\n");
    if (phase === "production") writeFileSync(join(cwd, "src/private.py"), "flag = 1");
    if (phase === "symlink") {
      writeFileSync(join(cwd,"src/private.py"), body);
      rmSync(file);
      symlinkSync(join(cwd,"src/private.py"), file);
    }
    events["session/event"](session, {type:"turn/end"});
    const rows = read();
    assert.ok(!JSON.stringify(rows).includes(target.content_sha256));
    const report = summarize(rows);
    const expected = phase === "production" ? "RECHECK" :
      phase === "unchanged" ? "PASS_SIGNAL" : "REVIEW_SOURCE";
    assert.equal(report.minimum.M1, expected, phase);
    assert.equal(report.verification.minimumPassSignals, Number(phase === "unchanged"));
  }
});
