/** Only the installed plugin's profile, reader and actual rendered prompt. No model. */
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {readFileSync} from "node:fs";
import {performance} from "node:perf_hooks";
import {fetchMemory, render} from "../../../integrations/dsh/index.mjs";
import {profile} from "../../../integrations/dsh/install.mjs";
import {host, view} from "../../../integrations/dsh/retrieval.mjs";

const hash = value => createHash("sha256").update(value).digest("hex");
const [executable, retrieval, readerSocket, limit] = process.argv.slice(2);
const entryLimit = Number(limit);
const cfg = profile(executable, {
  retrieval, readerSocket, managed:false, memoryBytes:3800, details:true, entryLimit,
}).at(-1).insert[0].config;
const data = JSON.parse(readFileSync(0, "utf8"));
assert.deepEqual(Object.keys(data).sort(), ["id","task","task_hash"]);
assert.equal(hash(JSON.stringify(data.task)), data.task_hash);
const start = performance.now();
const memory = await fetchMemory(executable,process.cwd(),data.task,AbortSignal.timeout(225000),
  cfg.scope,cfg.minimum,cfg);
const prompt = render(memory, cfg.memoryBytes);
const client_ms = performance.now() - start;
const stats = memory[host], display = memory[view];
const json = JSON.stringify(display);
assert.equal(stats.entry_limit, entryLimit);
assert.equal(stats.task_bytes, Buffer.byteLength(data.task));
assert.equal(stats.query_bytes, stats.task_bytes);
assert(!stats.reasons.length && !memory.wiki.length && !memory.rules.length);
assert(!memory.more && !memory.entries && !memory.links && !memory.minimum);
assert(display.evidence.length <= entryLimit);
assert(Buffer.byteLength(json) <= 3800 && Buffer.byteLength(prompt) <= 4096);
if (prompt) {
  assert.equal(prompt.split("\n").at(-1), json);
  assert.deepEqual(JSON.parse(prompt.split("\n").at(-1)), display);
} else assert.equal(display.evidence.length, 0);
const files = display.evidence.map((e, i) => {
  const p = memory.evidence[i];
  assert.equal(e.kind, "IMPLEMENTATION_FACT");
  assert.equal(p.title, e.title);
  assert.deepEqual(p.sources, [e.title]);
  assert(e.text.trim() && p.version && p.id);
  return {path:e.title, id:p.id, version:p.version, text_sha256:hash(e.text),
    locator:!!e.locator_only, shared:e.shared_with ?? null, rank:p.atlas_rank ?? null,
    constant:/ \[constant\]/.test(e.text), called:!!e.static_call};
});
assert.equal(new Set(files.map(f => f.path)).size, files.length);
console.log(JSON.stringify({
  id:data.id, task_hash:data.task_hash, head:memory.head, revision:memory.revision,
  snapshot:memory.snapshot, view_sha256:hash(json), prompt_sha256:hash(prompt), files,
  ranking:memory.ranking, partial:memory.partial, counters:stats,
  json_bytes:Buffer.byteLength(json), prompt_bytes:Buffer.byteLength(prompt),
  characters:Array.from(prompt).length, client_ms:Math.round(client_ms*1000)/1000,
}));
