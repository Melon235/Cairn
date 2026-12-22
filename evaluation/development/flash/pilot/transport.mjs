/** Evaluation only. The parent durably reserves the full worst case for all eight requests
 * before enabling the live transport. A failed stream cannot open up the reservation again.
 */
import {createHash} from "node:crypto";
import {appendFileSync,readFileSync} from "node:fs";

const hash = data => createHash("sha256").update(data).digest("hex");
const URL_ALLOWED="https://api.deepseek.com/anthropic/v1/messages";
const IN_MAX=1048576, OUT_MAX=393216;
const FIELDS=["input_tokens","output_tokens","cache_read_input_tokens","cache_creation_input_tokens"];
const ENVELOPE=new Set(["model","stream","messages","max_tokens","thinking","system",
  "temperature","stop_sequences","tools"]);

export function parseUsage(sse) {
  let start=false,stop=false,delta=false,model,why;
  const usage={};
  for (const line of sse.split(/\r?\n/)) {
    if (!line.startsWith("data:")) continue;
    const event=JSON.parse(line.slice(5));
    if (stop || event.type==="error") throw new Error("Bad stream");
    if (event.type==="message_stop") stop=true;
    if (event.type!=="message_start" && event.type!=="message_delta") continue;
    if (event.type==="message_start") {
      if (start || delta) throw new Error("Duplicate start");
      start=true;
      model=event.message?.model;
    } else {
      if (!start) throw new Error("Missing start");
      why=event.delta?.stop_reason ?? why;
      if (event.usage?.output_tokens!==undefined) delta=true;
    }
    const current=(event.message ?? event).usage ?? {};
    for (const key of FIELDS) {
      if (!(key in current)) continue;
      if (!Number.isSafeInteger(current[key]) || current[key]<(usage[key] ?? 0)) throw new Error("Invalid usage");
      usage[key]=current[key];
    }
  }
  const inputs=usage.input_tokens+(usage.cache_read_input_tokens ?? 0)+(usage.cache_creation_input_tokens ?? 0);
  if (!start || !delta || !stop || usage.input_tokens===undefined || usage.output_tokens===undefined ||
      inputs<1 || inputs>IN_MAX ||
      usage.output_tokens>2048 || !["end_turn","stop_sequence","max_tokens","tool_use","refusal"].includes(why) ||
      !/^(deepseek-flash|deepseek-v4\.1-flash(?:-1214)?)$/i.test(model)) throw new Error("Incomplete accounting");
  return {usage,model,why};
}

export function inspect(body,spec,kind,n) {
  if (typeof body!=="string" || Buffer.byteLength(body)>131072 ||
      /\/home\/|\/mnt\/|\/root\/|\/Users\/|postgres(?:ql)?:\/\/|\.credentials\.yaml|DEEPSEEK_API_KEY|CAIRN_DSN|sk-[a-zA-Z0-9]{14,}/i.test(body)) {
    throw new Error("Unexpected material");
  }
  const data=JSON.parse(body);
  if (Object.keys(data).some(key=>!ENVELOPE.has(key)) || data.model!=="deepseek-flash" ||
      data.max_tokens!==2048 || data.thinking?.type!=="disabled" || data.stream!==true ||
      !Array.isArray(data.messages) || (data.system!==undefined && typeof data.system!=="string")) {
    throw new Error("Unexpected configuration");
  }
  const tools=(data.tools ?? []).map(t=>t.name).sort();
  if (kind==="main" && tools.join()!==[...spec.tools].sort().join()) throw new Error("Unexpected tools");
  if (kind==="compaction" && tools.length) throw new Error("Tools in compaction");
  if (!["main","compaction"].includes(kind)) throw new Error("Purpose");
  const delivered=[];
  let recall=0,carried=0;
  for (const message of data.messages) {
    if (!["user","assistant"].includes(message.role) || !Array.isArray(message.content)) {
      throw new Error("Unexpected message");
    }
    for (const block of message.content) {
      if (!["text","tool_result","tool_use"].includes(block.type)) throw new Error("Unexpected content");
      if (block.type==="tool_use" && !spec.tools.includes(block.name)) throw new Error("Unexpected call");
      if (block.type==="tool_result" && typeof block.content!=="string" &&
          (!Array.isArray(block.content) || block.content.some(b=>b.type!=="text"))) {
        throw new Error("Non-text result");
      }
      if (block.type==="text" && message.role==="user" && block.text.includes("Cairn project recall.")) {
        recall+=Buffer.byteLength(block.text);
      }
      if (block.type==="tool_result" && !block.is_error) {
        const text=typeof block.content==="string" ? block.content :
          block.content.map(b=>b.type==="text" ? b.text : "").join("");
        carried+=Buffer.byteLength(text);
        delivered.push({id:hash(block.tool_use_id),bytes:Buffer.byteLength(text),
          digest:hash(text)});
      }
    }
  }
  if (n===1 && (kind!=="main" || !recall || !JSON.stringify(data.messages).includes(spec.taskStart))) {
    throw new Error("Missing recall or task");
  }
  return {delivered,recall,carried,tools};
}

async function readStream(response) {
  if (!response.ok || !response.headers.get("content-type")?.includes("text/event-stream")) {
    await response.body?.cancel();
    throw new Error("Unexpected HTTP response");
  }
  const chunks=[];
  let size=0;
  for await (const chunk of response.body) {
    if ((size+=chunk.byteLength)>4194304) throw new Error("Oversized stream");
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

function install(spec) {
  const live=spec.transport==="official";
  const inner=globalThis.fetch;
  let kind,blocked=false,requests=0,busy=false;
  function record(type,details={}) {
    appendFileSync(spec.events,JSON.stringify({type,...details})+"\n",{mode:0o600,flush:true});
  }
  function halt(reason) {
    blocked=true;
    record("halt",{reason});
    throw new Error("Trial boundary closed");
  }
  function admit(value) {
    if (busy || kind || blocked || !["main","compaction"].includes(value)) halt("concurrent");
    kind=value;
  }
  globalThis[Symbol.for("cairn.synthetic.measurement")]=Object.freeze({spec,record,halt,admit});
  globalThis.fetch=async (url,opts)=>{
    if (blocked || busy || !kind || String(url)!==URL_ALLOWED || opts?.method!=="POST" ||
        opts.redirect!=="error") halt("route");
    if (requests>=8) halt("request_limit");
    busy=true;
    const n=++requests;
    let seen;
    try {
      seen=inspect(opts.body,spec,kind,n);
    } catch (e) {
      if (!live) console.error("Offline envelope",e.message);
      halt("payload");
    }
    const headers=new Headers(opts.headers);
    if (!headers.has("x-api-key") || headers.get("anthropic-version")!=="2023-06-01" ||
        headers.has("anthropic-beta")) halt("headers");
    // Keep SDK authentication opaque. Do not forward dsh user, session or telemetry identifiers.
    for (const key of [...headers.keys()]) {
      if (!["accept","anthropic-version","content-type","x-api-key"].includes(key)) headers.delete(key);
    }
    let endpoint=URL_ALLOWED;
    if (!live) {
      if (spec.transport!=="script" || headers.get("x-api-key")!=="synthetic-loopback-only" ||
          !Number.isInteger(spec.port) || spec.port<=0 || spec.port>65535) halt("offline");
      endpoint="http://127.0.0.1:"+spec.port+"/anthropic/v1/messages";
    } else {
      const reservation=JSON.parse(readFileSync(spec.lease,"utf8"));
      if (process.env.DEEPSEEK_API_KEY || reservation.slot!==spec.slot || !reservation.open ||
          reservation.held!==8*(IN_MAX*300+OUT_MAX*1200) || Date.now()>=reservation.deadline) halt("budget");
    }
    const begin=Date.now();
    record("request",{n,kind,begin,bytes:Buffer.byteLength(opts.body),...seen});
    let status=0;
    try {
      const response=await inner(endpoint,{...opts,headers,redirect:"error"});
      status=response.status;
      const bytes=await readStream(response);
      const billed=parseUsage(bytes.toString("utf8"));
      record("settled",{n,status,elapsed:Date.now()-begin,...billed});
      kind=undefined;
      busy=false;
      return new Response(bytes,{status,headers:{"content-type":"text/event-stream"}});
    } catch {
      record("unsettled",{n,status});
      halt("transport");
    }
  };
}

if (process.env.CAIRN_SYNTHETIC_SPEC) {
  install(JSON.parse(readFileSync(process.env.CAIRN_SYNTHETIC_SPEC,"utf8")));
}
