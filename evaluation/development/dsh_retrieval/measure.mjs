/** Call the installed-profile entry points without starting dsh, tools or a model. */
import {createHash} from "node:crypto";
import {readFileSync} from "node:fs";
import {performance} from "node:perf_hooks";
import {fetchMemory, render} from "../../../integrations/dsh/index.mjs";
import {profile} from "../../../integrations/dsh/install.mjs";
import {host, view} from "../../../integrations/dsh/retrieval.mjs";

const sort = x => Array.isArray(x) ? x.map(sort) : x && typeof x === "object" ?
  Object.fromEntries(Object.keys(x).sort().map(k => [k,sort(x[k])])) : x;
const digest = value => createHash("sha256").update(JSON.stringify(sort(value))).digest("hex");
const [executable, retrieval, readerSocket] = process.argv.slice(2);
const cfg = profile(executable, {retrieval, readerSocket, managed:false}).at(-1).insert[0].config;
const data = JSON.parse(readFileSync(0,"utf8"));
if (digest(data.task) !== data.task_hash || Object.keys(data).sort().join() !== "id,task,task_hash") {
  throw new Error("Unverified input");
}
const start = performance.now();
const memory = await fetchMemory(executable,process.cwd(),data.task,AbortSignal.timeout(225000),
  cfg.scope,cfg.minimum,cfg);
const prompt = render(memory, cfg.memoryBytes);
const client_ms = performance.now() - start;
const stats = memory[host];
const display = memory[view];
if (stats.reasons.length || stats.task_bytes !== stats.query_bytes ||
    memory.rules.length || memory.wiki.length ||
    display.evidence.some(e => e.kind !== "IMPLEMENTATION_FACT" || !e.text.trim())) {
  throw new Error("Incomplete retrieval or unexpected input");
}
const visible = display.evidence.map(e => e.title);
if (new Set(visible).size !== visible.length) throw new Error("Repeated file");
console.log(JSON.stringify({
  id:data.id, task_hash:data.task_hash, head:memory.head, revision:memory.revision,
  view_sha256:digest(display), visible,
  locators:display.evidence.filter(e => e.locator_only).map(e => e.title),
  call_sites:display.evidence.filter(e => e.static_call).map(e => e.title),
  ranking:memory.ranking, partial:memory.partial, counters:stats,
  json_bytes:Buffer.byteLength(JSON.stringify(display)), prompt_bytes:Buffer.byteLength(prompt),
  characters:Array.from(prompt).length, client_ms:Math.round(client_ms*1000)/1000,
}));
