/** Yard trial only. One in-flight main request, one durable reservation per send. */
import {appendFileSync,readFileSync} from "node:fs";
import {createHash} from "node:crypto";
import {inspect,parseUsage} from "../../pilot/transport.mjs";
import {bound,ENDPOINT,peak} from "../../multifile/metered.mjs";

const CAP=786432000;
const sha=s=>createHash("sha256").update(s).digest("hex");
const denied=/\/(?:home|mnt|Users|root|run\/secrets)\/|\.credentials|\.git\/config|CAIRN_DSN|PRIVATE KEY|sk-[a-z0-9]{14,}/i;
const allowedHeaders=["accept","content-type","anthropic-version","x-api-key"];

export function inspectTrial(body,spec,n) {
  // Reuse the frozen wire schema and secret filter. Its first-turn recall requirement
  // applied to all arms of the earlier trial. Here apply it explicitly to G and B.
  const seen=inspect(body,spec,"main",Math.max(n,2));
  const data=JSON.parse(body);
  if (denied.test(JSON.stringify(data)) || !["N","G","B"].includes(spec.arm) ||
      (spec.arm==="N" && seen.recall!==0) ||
      (n===1 && (Boolean(seen.recall)!==(spec.arm!=="N") ||
        !data.messages.some(m=>m.role==="user" && m.content.some(c=>
          c.type==="text" && c.text.includes(spec.prompt)))))) throw new Error("Wrong intervention");
  const recallText=data.messages.filter(m=>m.role==="user").flatMap(m=>m.content)
    .filter(c=>c.type==="text" && c.text.includes("Cairn project recall."))
    .map(c=>c.text.replace(spec.prompt,"")).join("\n");
  const visible=[...new Set(recallText.match(/app\/service\/[A-Za-z_][A-Za-z_0-9]*\.py/g)??[])];
  return {...seen,visible,body_sha256:sha(body)};
}

export function inQuota(requests,output) {
  return requests<24 && output+2048<=24576;
}

async function collect(response) {
  if (response.status!==200 || !response.headers.get("content-type")?.includes("text/event-stream")) {
    await response.body?.cancel();
    throw new Error("Not a model stream");
  }
  const chunks=[];
  let size=0;
  for await (const chunk of response.body) {
    if ((size+=chunk.length)>4194304) throw new Error("Response too large");
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

function install(spec) {
  const fetch=globalThis.fetch;
  let admitted=false,closed=false,busy=false,spent=0,requests=0,output=0;
  function append(path,value) {
    appendFileSync(path,JSON.stringify(value)+"\n",{mode:0o600,flush:true});
  }
  const record=(type,fields)=>append(spec.events,{type,...fields});
  function halt(reason) {
    if (!closed) record("halt",{reason});
    closed=true;
    throw new Error("Yard transport closed");
  }
  function admit(kind) {
    if (busy || admitted || closed || kind!=="main") halt("route");
    admitted=true;
  }
  globalThis[Symbol.for("yard.measurement")]=Object.freeze({spec,record,halt,admit});
  globalThis.fetch=async (url,opts)=>{
    if (closed || busy || !admitted || String(url)!==ENDPOINT ||
        opts?.method!=="POST" || opts?.redirect!=="error") halt("route");
    if (!inQuota(requests,output) || (typeof opts.body==="string" && Buffer.byteLength(opts.body)>131072)) halt("quota");
    busy=true;
    const n=++requests;
    let seen;
    try {seen=inspectTrial(opts.body,spec,n);} catch {halt("payload");}
    const headers=new Headers(opts.headers);
    if (!headers.get("x-api-key") || headers.has("anthropic-beta") ||
        headers.get("anthropic-version")!=="2023-06-01") halt("headers");
    for (const k of [...headers.keys()]) if (!allowedHeaders.includes(k)) headers.delete(k);
    let endpoint=ENDPOINT;
    if (spec.transport==="loopback") {
      if (!spec.synthetic || headers.get("x-api-key")!=="synthetic-loopback-only" ||
          !Number.isInteger(spec.port) || spec.port<1 || spec.port>65535) halt("offline");
      endpoint="http://127.0.0.1:"+spec.port+"/anthropic/v1/messages";
    } else if (spec.transport!=="official" || spec.port!==null || process.env.DEEPSEEK_API_KEY ||
               spec.synthetic!==false || !/^[a-f0-9]{64}$/.test(spec.frozen) ||
               headers.get("x-api-key")==="synthetic-loopback-only") halt("profile");
    try {
      const lease=JSON.parse(readFileSync(spec.lease,"utf8"));
      if (lease.contract!==spec.contract || lease.transport!==spec.transport) throw new Error();
      const ceiling=bound(lease,spec.slot,spent);
      append(spec.meter,{n,reserve:CAP,ceiling});
    } catch {halt("budget");}
    const begin=Date.now();
    record("request",{n,kind:"main",begin,bytes:Buffer.byteLength(opts.body),...seen});
    let status=0;
    try {
      const response=await fetch(endpoint,{...opts,headers,redirect:"error"});
      status=response.status;
      const raw=await collect(response);
      const billed=parseUsage(raw.toString("utf8"));
      const charge=peak(billed.usage);
      record("settled",{n,status,elapsed:Date.now()-begin,reply_sha256:sha(raw),...billed});
      append(spec.meter,{n,charge});
      spent+=charge;
      output+=billed.usage.output_tokens;
      busy=false;
      admitted=false;
      return new Response(raw,{status,headers:{"content-type":"text/event-stream"}});
    } catch(err) {
      const code=err?.cause?.code;
      record("unsettled",{n,status,code:/^(E[A-Z0-9_]+|UND_ERR_[A-Z_]+)$/.test(code)?code:"unknown"});
      halt("transport");
    }
  };
}
if (process.env.YARD_SPEC) {
  if (process.env.CAIRN_REQUEST_SPEC || process.env.CAIRN_SYNTHETIC_SPEC) throw new Error("Multiple transports");
  install(JSON.parse(readFileSync(process.env.YARD_SPEC,"utf8")));
}
