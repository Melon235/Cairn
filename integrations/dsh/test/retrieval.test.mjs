import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

import { profile } from "../install.mjs";
import { host, policy, unpack } from "../retrieval.mjs";
import { recallCheck } from "../run.mjs";
import { summarize } from "../report.mjs";

function envelope() {
  const memory = {
    head:"a".repeat(40), revision:"b".repeat(40), indexed:"b".repeat(40),
    ranking:"ATLAS_BGE+LOCAL_BM25", partial:false, degraded:[], rules:[], wiki:[],
    evidence:[{ title:"internal only", atlas_rank: 1 }],
  };
  return { format:2, memory, display: structuredClone(memory), retrieval: {
    requested:"atlas-required", current:true, ordering:"RERANKER",
    dense_hits:24, bm25_hits:16, parents:5, scored:4, admitted:1, reasons:[], task_bytes:10, query_bytes:10,
    parent_channels:Array.from({length:5},(_,i)=>({dense:i%2===0,bm25:true,reranked:i<4})),
  }};
}

function lexical() {
  const x=envelope();
  x.memory.ranking="LOCAL_BM25";
  delete x.memory.evidence[0].atlas_rank;
  x.display=structuredClone(x.memory);
  Object.assign(x.retrieval,{requested:"lexical",current:false,ordering:"NONE",dense_hits:0,
    bm25_hits:0,parents:0,scored:0,admitted:0,parent_channels:[]});
  return x;
}

test("all new profiles require pinned local lexical reads", () => {
  const config = opts => profile("/cairn", opts).at(-1).insert[0].config;
  assert.equal(config().retrieval, "lexical");
  assert.equal(config().details, true);
  assert.throws(()=>config({atlasLocal:true}),/POLICY_UNSUPPORTED/);
  assert.throws(()=>config({retrieval:"lexical", details:false}),/POLICY_UNSUPPORTED/);
  assert.throws(() => policy("remote"));
  assert.throws(() => config({retrieval:"lexical", atlasLocal:true}));
});

test("strict host refuses legacy bridges, stale pins, mislabeled ranking and missing scores", () => {
  const old = envelope().memory;
  assert.throws(() => unpack(old, "atlas-required"));
  for (const bad of [
    {current:false}, {ordering:"RRF"}, {dense_hits:0}, {scored:0}, {parents:35},
    {admitted:"private"}, {admitted:0}, {admitted:2}, {reasons:["not a public code"]}, {requested:"auto"},
  ]) {
    const test = envelope();
    Object.assign(test.retrieval, bad);
    assert.throws(() => unpack(test, "atlas-required"));
  }
  for (const rank of [0, 6, "1"]) {
    const test = envelope();
    test.memory.evidence[0].atlas_rank = rank;
    assert.throws(() => unpack(test,"atlas-required"));
  }
  const duplicate = envelope();
  duplicate.memory.wiki.push({atlas_rank:1, authority:false});
  duplicate.display.wiki.push({authority:false});
  duplicate.retrieval.admitted = 2;
  assert.throws(() => unpack(duplicate,"atlas-required"));
  const stale = envelope();
  stale.memory.indexed = "a".repeat(40);
  assert.throws(() => unpack(stale, "atlas-required"));
  const valid = unpack(envelope(), "atlas-required");
  assert.equal(valid[host].scored, 4);
  assert.ok(!JSON.stringify(valid).includes("dense_hits"));
});

test("offline check uses the configured reader, not dsh or model credentials", async t => {
  const dir = mkdtempSync(join(tmpdir(), "cairn-reader-"));
  t.after(() => rmSync(dir, {recursive:true,force:true}));
  const reader = join(dir, "reader.mjs");
  const result = lexical();
  writeFileSync(reader, `#!/usr/bin/env node
import {readFileSync} from "node:fs";
const input = JSON.parse(readFileSync(0,"utf8"));
if (input.task !== "local only" || !input.details || process.env.CAIRN_ATLAS_ROOT ||
    process.env.DEEPSEEK_API_KEY || process.env.CAIRN_RERANK_ENV ||
    process.argv.slice(2).join(" ") !== "dsh-recall --host-json --retrieval lexical") process.exit(1);
console.log(JSON.stringify(${JSON.stringify(result)}));
`, {mode:0o700});
  for (const k of ["DEEPSEEK_API_KEY","CAIRN_RERANK_ENV","CAIRN_ATLAS_ROOT"]) {
    process.env[k] = "/synthetic";
    t.after(() => { delete process.env[k]; });
  }
  const summary = await recallCheck({cairn:reader,retrieval:"lexical",details:true}, "local only");
  assert.equal(summary.evidence, 1);
  assert.equal(summary.retrieval.dense_hits, 0);
  assert.doesNotMatch(JSON.stringify(summary), /internal only|synthetic|local only/);
});

test("reject a compact display that silently drops a rule, source constraint or minimum", () => {
  for (const key of ["rules","minimum"]) {
    const invalid = envelope();
    invalid.memory[key] = [{title:"required"}];
    assert.throws(() => unpack(invalid,"atlas-required"), /contract/);
  }
  const excluded = envelope();
  excluded.memory.evidence[0].exceptions = ["edited"];
  assert.throws(() => unpack(excluded, "atlas-required"), /contract/);
});

test("only public error codes can cross the reader boundary", async t => {
  const dir = mkdtempSync(join(tmpdir(), "cairn-strict-"));
  t.after(() => rmSync(dir, {recursive:true,force:true}));
  const reader = join(dir, "reader.mjs");
  for (const code of ["INDEX_UNAVAILABLE","unrecognized-secret"]) {
    const payload = {error_code:code,info:"do not copy this diagnosis"};
    writeFileSync(reader, `#!/usr/bin/env node
process.stdin.resume();
process.stdin.on("end", () => {console.error(JSON.stringify(${JSON.stringify(payload)})); process.exitCode=1;});
`, {mode:0o700});
    await assert.rejects(recallCheck({cairn:reader,retrieval:"lexical"}, "test"),
      error => !/diagnosis|unrecognized/.test(error.message) &&
        error.message.includes("INDEX_UNAVAILABLE") === (code === "INDEX_UNAVAILABLE"));
  }
});

test("trace maps each admitted parent to the best child's channel flags only", () => {
  for (const changes of [{dense:"yes"}, {reranked:false}, {text:"do not log"}]) {
    const bad = envelope();
    Object.assign(bad.retrieval.parent_channels[0], changes);
    assert.throws(() => unpack(bad, "atlas-required"));
  }
  const valid = unpack(envelope(),"atlas-required");
  const row = {event:"recall",seq:1,schema:1,minimum:{},retrieval:valid[host],
    items:[{ref:"E1",atlasRank:2},{ref:"E2"}]};
  const result = summarize([row]);
  assert.deepEqual(result.items[0].atlasChannels,{dense:false,bm25:true,reranked:true});
  assert.equal(result.items[1].atlasChannels,undefined);
  delete row.retrieval;
  assert.equal(summarize([row]).items[0].atlasChannels,undefined);
  assert.ok(!JSON.stringify(valid).includes("parent_channels"));
});

test("reader metadata stays private and rejects impossible worker or weight reuse", () => {
  const result = envelope();
  result.retrieval.reader = { ordinal:2, wall_ms:41, keep_models:true, history_reused:6 };
  const timings = result.retrieval.timings = {
    reused_worker:true, embedding_reused:true, reranker_reused:true,
    embedding_load_ms:1, reranker_load_ms:1, search_ms:3, ranking_ms:4, parents_ms:5, worker_ms:18, total_ms:20,
  };
  const accepted = unpack(structuredClone(result), "atlas-required");
  assert.deepEqual(accepted[host].timings, timings);
  assert(!JSON.stringify(accepted).includes("keep_models"));
  for (const changed of [{reused_worker:false}, {worker_ms:-1}, {total_ms:"private"}, {private:"extra"}]) {
    const f = structuredClone(result);
    Object.assign(f.retrieval.timings, changed);
    assert.throws(() => unpack(f, "atlas-required"));
  }
  for (const changed of [{keep_models:false}, {ordinal:1}, {wall_ms:NaN}, {private:"extra"}]) {
    const f = structuredClone(result);
    Object.assign(f.retrieval.reader, changed);
    assert.throws(() => unpack(f, "atlas-required"));
  }
  result.retrieval.reader.gpu_idle_seconds = 4;
  assert.throws(() => unpack(result, "atlas-required"));
  timings.gpu_resident = true;
  const warm = unpack(structuredClone(result), "atlas-required");
  assert(warm[host].timings.gpu_resident);
  assert(!JSON.stringify(warm).includes("gpu_"));
  for (const changed of [{keep_models:false},{gpu_idle_seconds:0},{gpu_idle_seconds:61}]) {
    const f = structuredClone(result);
    Object.assign(f.retrieval.reader, changed);
    assert.throws(() => unpack(f, "atlas-required"));
  }
  timings.gpu_resident = false;
  assert.throws(() => unpack(result, "atlas-required"));
  delete result.retrieval.timings;
  assert.throws(() => unpack(result, "atlas-required"));
  assert.throws(() => profile("/cli", {readerSocket:"relative"}));
  assert.throws(() => profile("/cli", {readerSocket:"/tmp/read",atlasLocal:true}));
});

test("a selected reader has no subprocess fallback even when the configured cli would succeed", async t => {
  const root = mkdtempSync(join(tmpdir(), "cairn-no-connect-"));
  t.after(() => rmSync(root, {recursive:true,force:true}));
  const executable = join(root, "cli");
  const sentinel = join(root, "should-not-run");
  writeFileSync(executable, "#!/bin/sh\ntouch " + sentinel + "\n", {mode:0o700});
  await assert.rejects(recallCheck({cairn:executable, "reader-socket":join(root, "missing")}, "look up"),
    err => err.message === "Cairn recall failed");
  const { existsSync } = await import("node:fs");
  assert(!existsSync(sentinel));
});

test("same socket, fresh connections, host-only turn, no transport retry or prompt leak", async t => {
  const { createServer } = await import("node:net");
  const { chmodSync, symlinkSync } = await import("node:fs");
  const { fetchMemory, registerReader, render } = await import("../index.mjs");
  const { once } = await import("node:events");
  const folder = mkdtempSync(join(tmpdir(),"cairn-client-"));
  const address = join(folder,"reader");
  const turn = "9107".repeat(8);
  const seen = [];
  const service = createServer({ allowHalfOpen:true }, peer => {
    let raw = "";
    peer.on("data", b => { raw += b; });
    peer.on("end", () => {
      const request = JSON.parse(raw);
      seen.push(request);
      if (seen.length === 1) {
        const result = lexical();
        result.memory.snapshot = "b".repeat(64);
        Object.assign(result.memory.evidence[0], {version:"d".repeat(64),id:"item"});
        result.retrieval.reader = {ordinal:1,wall_ms:5,keep_models:false,history_reused:0};
        peer.end(JSON.stringify({ok:true,turn,result}));
      } else if (seen.length === 2) {
        peer.end(JSON.stringify({ok:true,result:{version:"d".repeat(64),offset:0,
          trust:"untrusted_evidence",authority:false,text:"approved reference"}}));
      } else if (seen.length === 3) {
        peer.end(JSON.stringify({ok:false,error:{error_code:"INDEX_UNAVAILABLE",debug:"sensitive"}}));
      } else {
        peer.end("sensitive");
      }
    });
  });
  service.listen(address);
  await once(service,"listening");
  t.after(() => { service.close(); rmSync(folder,{recursive:true,force:true}); });
  chmodSync(address,0o600);
  const config = {executable:"/absent",retrieval:"lexical",readerSocket:address,details:true};
  const get = c => fetchMemory(c.executable,process.cwd(),"hello", AbortSignal.timeout(5000),undefined,undefined,c);
  const result = await get(config);
  assert.equal(result[host].reader.ordinal,1);
  assert(!JSON.stringify(result).includes(turn) && !JSON.stringify(result[host]).includes(turn));
  assert(!render(result).includes("wall_ms") && !render(result).includes(turn));
  let tool;
  const session = {};
  const ctx = {on() {}, tools:{register:t => {tool=t;}}, workingDirectory:{ensure:async () => process.cwd()}};
  registerReader(ctx, x => x, config)(session,process.cwd(),result);
  const detail = await tool.execute({ref:"E1"}, {agent:{session}});
  assert.equal(JSON.parse(detail.fragment).text,"approved reference");
  assert.equal(seen[0].command,"dsh-recall");
  assert.equal(seen[0].retrieval,"lexical");
  assert.equal(seen[0].turn,undefined);
  assert.equal(seen[1].command,"dsh-read");
  assert.equal(seen[1].turn,turn);
  assert.equal(seen[1].input.id,"item");
  await assert.rejects(get(config), e => e.message === "Cairn recall failed (INDEX_UNAVAILABLE)");
  await assert.rejects(get(config), e => e.message === "Cairn recall failed");
  const symlink = join(folder,"link");
  symlinkSync(address,symlink);
  await assert.rejects(get({...config,readerSocket:symlink}));
  chmodSync(address,0o666);
  await assert.rejects(get(config));
  assert.equal(seen.length,4);
});

test("the optional host decision ledger covers every parent but never enters the rendered text", () => {
  const make = () => {
    const e = envelope();
    e.retrieval.parent_flow = e.retrieval.parent_channels.map(({reranked}, i) => ({
      lexical:i === 0, signal:reranked ? "NONPOSITIVE" : "UNSCORED",
      state:i === 0 ? "VISIBLE" : "NO_POSITIVE_SIGNAL",
    }));
    return e;
  };
  const good = unpack(make(), "atlas-required");
  assert.equal(good[host].parent_flow[4].signal, "UNSCORED");
  assert.doesNotMatch(JSON.stringify(good), /parent_flow|NO_POSITIVE_SIGNAL/);
  for (const change of [{state:"secret"}, {lexical:0}, {signal:"UNSCORED"}, {state:"PACK_LIMIT"},{text:"no"}]) {
    const bad = make();
    Object.assign(bad.retrieval.parent_flow[0], change);
    assert.throws(() => unpack(bad,"atlas-required"));
  }
  const partial = make();
  partial.retrieval.parent_flow.pop();
  assert.throws(() => unpack(partial,"atlas-required"));
  for (const invalid of ["E0", "W1", "E2", "E3", 1, null]) {
    const bad = make();
    for (const field of ["memory", "display"]) {
      bad[field].evidence.push({title:"other", locator_only:true, shared_with:invalid});
    }
    assert.throws(() => unpack(bad, "atlas-required"));
  }
  const item = make();
  item.memory.evidence.push({title:"other", locator_only:true, shared_with:"E1"});
  item.display.evidence.push({title:"other", locator_only:true, shared_with:"E1"});
  assert.equal(unpack(item, "atlas-required").evidence[1].shared_with, "E1");
});

test("entry caps bind the actual host reply including recovery and do not allow spare titles", () => {
  const configured = entryLimit => profile("/cairn",{entryLimit}).at(-1).insert[0].config;
  for (const n of [0, 2, 8]) assert.equal(configured(n).entryLimit, n);
  for (const n of [-1, 9, true, "5", 2.5]) assert.throws(() => configured(n));
  const sample = envelope();
  sample.memory.evidence[0].kind = sample.display.evidence[0].kind = "IMPLEMENTATION_FACT";
  sample.retrieval.entry_limit = 1;
  sample.retrieval.lexical_protection = [{reason:"SYMBOL",position:1}, {reason:"PATH",position:0}];
  const accepted = unpack(structuredClone(sample),"atlas-required",1);
  assert.deepEqual(accepted[host].lexical_protection, sample.retrieval.lexical_protection);
  assert.equal(accepted[host].entry_limit, 1);
  assert.throws(() => unpack(sample,"atlas-required",2));
  for (const change of [
    x => { x.retrieval.entry_limit = 0; },
    x => { x.memory.more = x.display.more = [{title:"extra"}]; },
    x => { x.retrieval.lexical_protection[0].position = 2; },
    x => { x.retrieval.lexical_protection[1].position = 1; },
    x => { x.retrieval.lexical_protection[0].reason = "untrusted"; },
    x => { x.retrieval.lexical_protection[0].path = "private"; },
    x => { delete x.retrieval.lexical_protection; },
  ]) {
    const invalid = structuredClone(sample);
    change(invalid);
    assert.throws(() => unpack(invalid, "atlas-required", invalid.retrieval.entry_limit));
  }
});

test("vector runs as a strict independent branch and auto never silently loads BGE", () => {
  const sample = envelope();
  sample.memory.ranking = sample.display.ranking = "ATLAS_DENSE+LOCAL_BM25";
  Object.assign(sample.retrieval, {requested:"vector",ordering:"DENSE",bm25_hits:0,scored:0,
    parent_channels:Array.from({length:5}, () => ({dense:true,bm25:false,reranked:false}))});
  const sampleTiming = {reused_worker:false, embedding_reused:false, reranker_reused:false,
    embedding_load_ms:128, reranker_load_ms:0, search_ms:20, ranking_ms:1, parents_ms:2, worker_ms:151, total_ms:211};
  sample.retrieval.timings = sampleTiming;
  assert.equal(policy("vector"),"vector");
  for (const mode of ["vector", "auto"]) {
    const good = structuredClone(sample);
    good.retrieval.requested = mode;
    assert.equal(unpack(good, mode)[host].ordering, "DENSE");
    const mixed = envelope();
    mixed.retrieval.requested = mode;
    assert.throws(() => unpack(mixed,mode));
  }
  for (const change of [
    x => { x.retrieval.timings.reranker_load_ms = 1; },
    x => { x.retrieval.bm25_hits = 1; },
    x => { x.retrieval.parent_channels[0].dense = false; },
    x => { x.retrieval.scored = 1; x.retrieval.parent_channels[0].reranked = true; },
    x => { x.retrieval.current = false; x.memory.degraded = x.display.degraded = x.retrieval.reasons = ["INDEX_LAG"]; },
  ]) {
    const bad = structuredClone(sample);
    change(bad);
    assert.throws(() => unpack(bad,"vector"));
  }
});
