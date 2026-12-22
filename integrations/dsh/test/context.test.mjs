import test from "node:test";
import assert from "node:assert/strict";
import { limitDisplays, measure } from "../context.mjs";

function setup(store) {
  const on = {};
  const session = { id: "s", header: { id: "s" } };
  const metrics = limitDisplays({ on(name, fn) { on[name] = fn; }, get: () => store }, 2048);
  let id = 0;
  return {
    events: on,
    session,
    stream: (...messages) => on["llm/stream"]({ sessionId: "s", messages }, () => 1),
    async tool(name, text, value = {}, options = {}) {
      const exec = { name, callId: String(++id), agent: { session }, ...options.exec };
      const result = { isError: false, value, content: [{ type: "text", text }], ...options.result };
      const decision = await on["tools/post-execute"](exec, result,
        () => Promise.resolve(options.decision ?? { kind: "accept" }));
      assert.equal(result.value, value);
      assert.equal(decision.kind, options.decision?.kind ?? "accept");
      const content = decision.content ?? result.content;
      return { content, role: "tool", toolCallId: exec.callId, display: metrics.get(exec) };
    },
  };
}

function read(start, n, character = "界") {
  const lines = Array.from({ length: n }, (_, i) => ({ number: i + start, text: character.repeat(40) }));
  const text = "<path>book.py</path>\n<type>file</type>\n<content>\n" +
    lines.map(l => l.number + ": " + l.text).join("\n") + "\n</content>";
  return [text, { path: "book.py", offset: start, totalLines: 300, lines }];
}

test("line pages are recoverable and repeats can be forced or restored after compaction", async () => {
  const f = setup();
  const args = read(15, 100);
  const first = await f.tool("read", ...args);
  const text = first.content[0].text;
  assert.equal(first.display.action, "page");
  assert.equal(first.display.after, Buffer.byteLength(text));
  assert.ok(first.display.after <= 2048);
  const continuation = Number(text.match(/offset=(\d+)/)[1]);
  assert.equal(continuation, Number([...text.matchAll(/^(\d+): /gm)].at(-1)[1]) + 1);
  assert.ok(continuation > 15 && !text.includes("\ufffd"));
  assert.equal((await f.tool("read", ...args)).display.action, "page");
  f.stream(first);
  const second = await f.tool("read", ...args);
  assert.equal(second.display.action, "repeat");
  assert.equal((await f.tool("read", ...args)).display.action, "page");
  assert.equal((await f.tool("read", ...read(15, 100, "改"))).display.action, "page");
  f.stream({ ...first, content: [{ type: "text", text: "compacted" }] });
  assert.equal((await f.tool("read", ...args)).display.action, "page");
  f.stream(first);
  f.events["session/event"](f.session, { type: "turn/end" });
  assert.equal((await f.tool("read", ...args)).display.action, "page");
});

test("preserve failure diagnostic, exit and exact dsh retrieval path, fail open if unavailable", async () => {
  const long = "首".repeat(6000) + "\nFAILED case A\n" + "尾".repeat(6000) + "\n[exit code: 1]";
  let saves = 0;
  const f = setup({ async saveText({ content, owner }) {
    assert.equal(owner.sessionId, "s");
    assert.equal(content, long);
    saves++;
    return { locator: "/local/session/shell", retrievalHint: "Use read." };
  } });
  const row = await f.tool("bash", long, { exitCode: 1 });
  assert.equal(row.display.action, "preview");
  assert.equal(saves, 1);
  const text = row.content[0].text;
  assert.ok(Buffer.byteLength(text) <= 2048 && !text.includes("\ufffd"));
  assert.match(text, /\/local\/session\/shell.*\nFAILED case A/);
  assert.ok(text.endsWith("[exit code: 1]"));
  for (const store of [undefined, { async saveText() { throw new Error("storage"); } }]) {
    const unchanged = await setup(store).tool("grep", long);
    assert.equal(unchanged.display.action, "unavailable");
    assert.equal(unchanged.content[0].text, long);
  }
});

test("never rewrite policy, mixed media, failures, nested, aborted or edit results", async () => {
  assert.throws(() => limitDisplays({}, 0), /toolBytes/);
  const f = setup();
  for (const options of [
    { decision: {kind: "block"} }, { decision: {kind: "accept", value: {}} },
    { result: {isError: true} }, { exec: {parent: {}} },
    { exec: {signal: AbortSignal.abort()} },
    { result: {content: [{ type: "image" }] } },
  ]) assert.equal((await f.tool("read", ...read(1, 40), options)).display, undefined);
  assert.equal((await f.tool("edit", "z".repeat(9000))).display, undefined);
});

test("count request text by role and tool, including negative deltas, omit hidden blocks", () => {
  const tools = new Map([["42", "read"]]);
  const row = measure({ messages: [
    {role: "user", content: [{ type: "text", text: "账本" }]},
    {role: "user", source: {kind: "cairn-recall"}, content: [{type: "text", text: "data"}]},
    {role: "tool", toolCallId: "42", content: [{ type: "text", text: "αβγ" }]},
    {role: "assistant", content: [{type: "tool-call", arguments: "{}"}, {type: "reasoning",
      get text() { throw new Error("must not read"); }}]},
  ] }, tools);
  assert.equal(row.unmeasured, 1);
  assert.deepEqual([row.sizes.user, row.sizes.recall, row.sizes.read, row.sizes.arguments], [6,4,6,2]);
  const next = measure({ messages: [] }, tools, row.sizes);
  assert.deepEqual(next.delta, { recall: -4, user: -6, arguments: -2, read: -6 });
});

test("a small batch page cannot suppress a later, larger solo read", async () => {
  const f = setup();
  const batch = Array.from({length:16}, (_, i) => ({type:"tool-call",name:"read",id:String(i+1)}));
  const announce = content => f.events["session/event"](f.session, {
    type:"assistant/message",data:{message:{content}},
  });
  announce(batch);
  const args = read(1, 60);
  const first = await f.tool("read",...args);
  assert.equal(first.display.stepShare,1024);
  assert.equal(first.display.action,"page");
  f.stream(first);
  announce([batch[1]]);
  const solo = await f.tool("read",...args);
  assert.equal(solo.display.action,"page");
  assert.ok(solo.display.after > first.display.after && solo.display.after <= 2048);
  f.stream(first, solo);
  assert.equal((await f.tool("read",...args)).display.action,"repeat");
});

test("only identical successful read-only operations may share a display; tests always keep theirs", async () => {
  const f = setup(), text = "结果".repeat(200);
  const run = (command, extra={}) => f.tool("bash",text,{exitCode:0,...extra},
    {exec:{arguments:{command}}});
  const first = await run("cat a");
  f.stream(first);
  assert.equal((await run("cat b")).display.action,"kept");
  assert.equal((await run("cat a")).display.action,"repeat");
  assert.equal((await run("cat a")).display.action,"kept");
  for (const changes of [{timedOut:true},{aborted:true},{signal:15},{exitCode:1}]) {
    assert.equal((await run("cat a",changes)).display.action,"kept");
  }
  for (const command of ["check tests.invoices", "python -m pytest", "sed -i 's/a/b/g' data.txt"]) {
    f.stream(await run(command));
    assert.equal((await run(command)).display.action,"kept");
  }
  for (const name of ["grep","glob"]) {
    const search = () => f.tool(name,text,{}, {exec:{arguments:{pattern:"topic"}}});
    f.stream(await search());
    assert.equal((await search()).display.action,"repeat");
    f.stream();
    assert.equal((await search()).display.action,"kept");
  }
});
