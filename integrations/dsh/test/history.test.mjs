import test from "node:test";
import assert from "node:assert/strict";
import { budgets, compact, digest, expendable } from "../history.mjs";

test("step/history budgets reject ambiguous settings, with independent opt-outs", () => {
  assert.deepEqual(budgets(), {stepBytes:16384, historyBytes:49152});
  assert.deepEqual(budgets({stepBytes:0, historyBytes:0}), {stepBytes:0, historyBytes:0});
  for (const value of [1, -1, Infinity, 2000000, "4096", 4200.1]) {
    for (const key of ["historyBytes","stepBytes"]) assert.throws(() => budgets({[key]:value}));
  }
});

test("keep failed, modifying and test commands out of the old-result pool", () => {
  const can = (command, text="", exitCode=0) => expendable(
    {name:"bash", arguments:{command}}, {value:{exitCode}}, text);
  assert.ok(can("rg --files") && can("git log --oneline"));
  for (const cmd of ["git diff", "pytest -q", "cat x && make", "ls | tee /tmp/out", "sh -c ls",
    "rg tests >out", "ls $(test)", "find .", "cat x\nls", "git status;exit"]) assert.equal(can(cmd), false);
  assert.ok(!can("rg pattern","",1) && !can("cat report","ERROR: invalid label"));
  assert.ok(!expendable({name:"edit"}, {}, ""));
});

function fixture() {
  const displays = new Map(), events = [], saves = [], ops = [], nodes = [];
  const services = {
    spillStore: { async saveText(arg) {
      saves.push(arg);
      return {locator:"/local/detail.txt", retrievalHint:"Use read."};
    }},
    tokenMeter: {estimateMessage() { return 190; }},
  };
  const session = {
    surface:{nodes}, header:{id:"session"},
    eventAt:i => events[i],
    deriveEventMessage:e => e.data.message,
    append(type,data,options) {
      ops.push([type,data,options]);
      const idx = events.push({type,data})-1;
      if (options) nodes[nodes.indexOf(options.surfaceOp.startSeq)] = idx;
    },
  };
  function add(i, options={}) {
    const id = "call_"+i, text = "字".repeat(1000) + i;
    const message = Object.freeze({
      role:"tool", source:{callId:id}, toolCallId:id, content:[{type:"text", text}],
      ...options.message,
    });
    const data = {turn:5,step:i,result:"native",message,...options.data};
    nodes.push(events.push({type:"tool/result",data}) - 1);
    displays.set(id, {name:"read",size:Buffer.byteLength(text),hash:digest(text),sent:3,...options.entry});
    return text;
  }
  const run = (limit=4096, signal=new AbortController().signal) => compact(
    {get:key=>services[key]}, {session,displays}, 10, 5, signal, limit, Object.freeze,
  );
  return {session,services,events,saves,ops,add,run};
}

test("only prune earlier twice delivered same-turn tools. Count surviving recovery notices", async () => {
  const f = fixture();
  const first = f.add(1);
  f.add(2, {entry:{sent:1}});
  f.add(3, {data:{turn:3}});
  f.add(4, {data:{error:true}});
  f.add(5, {message:{isError:true}});
  f.add(6, {entry:{hash:"changed"}});
  f.add(7, {message:{source:{callId:"mismatch"}}});
  f.add(8);
  f.add(9);
  assert.equal(await f.run(15000), undefined);
  const report = await f.run();
  assert.equal(report.before, Buffer.byteLength(first)*4);
  assert.equal(report.replaced, 1);
  assert.ok(report.after > report.limit); // no license to drop recent or unsent results
  assert.equal(f.saves[0].owner.sessionId, "session");
  assert.equal(f.saves[0].content, first);
  assert.equal(f.events[0].data.message.content[0].text, first);
  assert.deepEqual(f.ops.map(([name])=>name), ["compaction/prune","tool/result"]);
  assert.equal(f.ops[0][1].shadowedTokenCount, 190);
  assert.equal(f.ops[1][1].result, "native");
  assert.match(f.ops[1][1].message.content[0].text, /\/local\/detail.txt/);
  assert.deepEqual(f.ops[1][2], {surfaceOp:{op:"replace",startSeq:0,endSeq:0},sourceEventSeqs:[0]});
  const again = await f.run();
  assert.equal(again.before, report.after);
  assert.equal(again.replaced, 0);
  assert.equal(f.ops.length, 2);
});

test("leave native history intact without recovery, metering or on cancellation", async () => {
  for (const disable of ["spill", "meter", "throw", "abort"]) {
    const f = fixture(), controller = new AbortController();
    f.add(1);
    f.add(2);
    if (disable === "spill") delete f.services.spillStore;
    if (disable === "meter") delete f.services.tokenMeter;
    if (disable === "throw") f.services.spillStore.saveText = () => { throw new Error(); };
    if (disable === "abort") controller.abort();
    const stats = await f.run(4096,controller.signal);
    assert.equal(stats.before, stats.after);
    if (disable !== "abort") assert.equal(stats.unavailable, 2);
    assert.deepEqual(f.ops, []);
  }
});
