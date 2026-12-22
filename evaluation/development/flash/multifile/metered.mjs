/** Single-flight per-request reservations for the 16 remaining synthetic triplets. */
import {appendFileSync, readFileSync} from "node:fs";
import {inspect,parseUsage} from "../pilot/transport.mjs";
import {draft} from "./transport.mjs";

export const ENDPOINT="https://api.deepseek.com/anthropic/v1/messages";
const MAX=10_000_000_000, CAP=786_432_000;
const ALLOWED=["accept","anthropic-version","content-type","x-api-key"];

export function peak(usage) {
  for (const [key,n] of Object.entries(usage)) {
    if (!["input_tokens","cache_creation_input_tokens","cache_read_input_tokens","output_tokens"].includes(key) ||
        !Number.isSafeInteger(n) || n<0) throw new Error("Unexpected metering");
  }
  const hit=usage.cache_read_input_tokens ?? 0;
  const fresh=usage.input_tokens+(usage.cache_creation_input_tokens ?? 0);
  if (!(0<fresh+hit && fresh+hit<=1048576 && usage.output_tokens<=2048)) throw new Error("Missing metering");
  return hit*6+fresh*300+usage.output_tokens*1200;
}

export function bound(lease,slot,spent) {
  if (!lease.open || lease.slot!==slot || !Number.isSafeInteger(lease.deadline) ||
      Date.now()>=lease.deadline || lease.held!==CAP ||
      !Number.isSafeInteger(lease.previous_nusd) || lease.previous_nusd<0 ||
      !Number.isSafeInteger(spent) || spent<0 ||
      lease.previous_nusd+spent+CAP>MAX) throw new Error("Outside budget");
  return lease.previous_nusd+spent+CAP;
}

async function bodyOf(response) {
  if (!response.ok || !response.headers.get("content-type")?.includes("text/event-stream")) {
    await response.body?.cancel();
    throw new Error("Unexpected HTTP response");
  }
  const chunks=[];
  let size=0;
  for await (const block of response.body) {
    if ((size+=block.byteLength)>4194304) throw new Error("Oversized stream");
    chunks.push(block);
  }
  return Buffer.concat(chunks);
}

function install(spec) {
  const live=spec.transport==="official";
  const inner=globalThis.fetch;
  let blocked=false, busy=false, kind, n=0, spent=0;
  const append=(path,value)=>appendFileSync(path,JSON.stringify(value)+"\n",{mode:0o600,flush:true});
  const record=(type,details)=>append(spec.events,{type,...details});
  function halt(reason) {
    blocked=true;
    record("halt",{reason});
    throw new Error("Trial boundary closed");
  }
  function admit(value) {
    if (busy || kind || blocked || value!=="main") halt("concurrent");
    kind=value;
  }
  globalThis[Symbol.for("cairn.synthetic.measurement")]=Object.freeze({record,halt,admit,spec});
  globalThis.fetch=async (url,opts)=>{
    if (blocked || busy || kind!=="main" || String(url)!==ENDPOINT ||
        opts?.method!=="POST" || opts.redirect!=="error") halt("route");
    if (n>=8) halt("request_limit");
    busy=true;
    let seen, endpoint=ENDPOINT;
    try {seen=inspect(opts.body,spec,kind,++n);} catch {halt("payload");}
    const headers=new Headers(opts.headers);
    if (!headers.has("x-api-key") || headers.get("anthropic-version")!=="2023-06-01" ||
        headers.has("anthropic-beta")) halt("headers");
    for (const k of [...headers.keys()]) if (!ALLOWED.includes(k)) headers.delete(k);
    if (!live) {
      if (spec.transport!=="script" || headers.get("x-api-key")!=="synthetic-loopback-only" ||
          !spec.synthetic || !Number.isInteger(spec.port) || spec.port<=0 || spec.port>65535) halt("offline");
      endpoint="http://127.0.0.1:"+spec.port+"/anthropic/v1/messages";
    } else if (process.env.DEEPSEEK_API_KEY || spec.synthetic) halt("profile");
    try {
      const lease=JSON.parse(readFileSync(spec.lease,"utf8"));
      const ceiling=bound(lease,spec.slot,spent);
      // The next send is impossible until both the reservation and prior cost are durable.
      append(spec.meter,{n,reserve:CAP,ceiling});
    } catch {halt("budget");}
    const begin=Date.now();
    record("request",{n,kind,begin,bytes:Buffer.byteLength(opts.body),...seen});
    let status=0;
    try {
      const response=await inner(endpoint,{...opts,headers,redirect:"error"});
      status=response.status;
      const bytes=await bodyOf(response);
      const text=bytes.toString("utf8");
      const billed=parseUsage(text);
      const charge=peak(billed.usage);
      record("settled",{n,status,elapsed:Date.now()-begin,...billed});
      append(spec.meter,{n,charge});
      spent+=charge;
      const value=draft(text);
      if (value!==undefined) record("draft",{value});
      kind=undefined;
      busy=false;
      return new Response(bytes,{status,headers:{"content-type":"text/event-stream"}});
    } catch (err) {
      const code=err?.cause?.code;
      record("unsettled",{n,status,code:/^(E[A-Z0-9_]+|UND_ERR_[A-Z_]+)$/.test(code)?code:"unknown"});
      halt("transport");
    }
  };
}
if (process.env.CAIRN_REQUEST_SPEC) {
  if (process.env.CAIRN_SYNTHETIC_SPEC) throw new Error("Multiple transports");
  install(JSON.parse(readFileSync(process.env.CAIRN_REQUEST_SPEC,"utf8")));
}
