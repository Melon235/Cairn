/** Final delivery is optional and policy-bound. The model still chooses the conclusion. */
import {fingerprint,hash} from "./assessment-view.mjs";

const bytes=s=>Buffer.byteLength(s,"utf8");
const code=/^V[1-8]-[0-9a-f]{16}@[12]$/;
const own=(x,k)=>Object.hasOwn(x,k);

// Accept exactly one flat JSON object, optionally fenced. Counting the string
// tokens also catches duplicated keys, including escaped aliases, before loss
// of provenance in JSON.parse. Every allowed key and value is a string.
export function parseAnswer(raw) {
  if (typeof raw!=="string" || bytes(raw)>4096) return;
  let text=raw.trim();
  const fence=/^```(?:json)?\r?\n([\s\S]+)\r?\n```$/.exec(text);
  if (fence) text=fence[1];
  try {
    const item=JSON.parse(text);
    if (!item || Array.isArray(item) || typeof item!=="object") return;
    const keys=Object.keys(item);
    if (!own(item,"entry") || !own(item,"answer") ||
        keys.some(k=>!["entry","answer","cite"].includes(k) || typeof item[k]!=="string" ||
          bytes(item[k])>255 || /[\x00-\x1f\x7f]/.test(item[k])) ||
        text.match(/"(?:[^"\\]|\\.)*"/g)?.length!==2*keys.length) return;
    return {entry:item.entry,answer:item.answer,cite:item.cite ?? ""};
  } catch { return; }
}

function location(s,key=s.plan.final_answer.entry_key) {
  const policy=s.plan.final_answer;
  if (key!==policy.entry_key && !policy.read_keys?.includes(key)) return;
  const item=s.plan.items.find(i=>i.key===key && i.predicate==="defines_symbol");
  if (item?.locations?.length!==1) return;
  const [where]=item.locations;
  if (key!==policy.entry_key || where.path===policy.entry) return where;
}

// Do not re-open a model-specified path. Match numbered dsh read output against
// the digest pinned by the policy's static collector. Partial/truncated reads
// never establish full-file coverage for a definition question.
export function rememberRead(s,exec,result) {
  const rule=s.plan?.final_answer;
  const path=exec.arguments?.file_path;
  if (!rule || exec.agent!==s.agent || exec.parent!==undefined || !exec.callId ||
      typeof path!=="string" || result.isError || s.dirty || s.writes) return;
  const key=path===rule.entry ? rule.entry_key :
    rule.read_keys?.find(k=>location(s,k)?.path===path);
  if (!key) return;
  const where=location(s,key), digest=fingerprint(result.content);
  if (!where || !digest) return;
  const text=result.content[0].text;
  if (bytes(text)>65536 || s.reads.size>=64) return;
  const lines=[];
  for (const line of text.split("\n")) {
    const prefix=(lines.length+1)+": ";
    if (line.startsWith(prefix)) lines.push(line.slice(prefix.length));
  }
  if (!lines.length) return;
  const full=["\n","\r\n"].some(eol=>{
    const body=lines.join(eol);
    return [body,body+eol].some(value=>hash(value)===where.file_sha256);
  });
  if (full) s.reads.set(exec.callId,{key,digest,epoch:s.epoch,lines:lines.length,source:where.file_sha256});
}

export function receiveRead(s,message) {
  const match=s.reads.get(message.toolCallId);
  if (match && match.epoch===s.epoch && match.digest===fingerprint(message.content) &&
      location(s,match.key)?.file_sha256===match.source) {
    match.delivered=true;
    if (match.key===s.plan.final_answer.entry_key) {
      s.entrySeen=true;
      s.readProof=match;
    }
  }
}

// In strict multi-file mode even a read before a possible write must be renewed.
// The turn ledger clears pending reads on every invalidation. Recheck the sealed
// facts as well. Diagnostic positions refer to [entry_key, ...read_keys] only.
function missingReads(s,rule,draft) {
  const missing=[];
  if (!rule.read_keys?.length) return missing;
  const delivered=new Set();
  for (const r of s.reads.values()) {
    if (r.delivered && r.epoch===s.epoch && location(s,r.key)?.file_sha256===r.source) {
      delivered.add(r.key);
    }
  }
  for (const [i,key] of [rule.entry_key,...rule.read_keys].entries()) {
    const fact=draft.assessments[key];
    if (!delivered.has(key) || (i && (fact?.status!=="VERIFIED" ||
        fact.freshness!=="CURRENT" || !fact.coverage.complete))) missing.push(i+1);
  }
  return missing;
}

// Validity depends on both delivery and the retained result. A later failed
// unmanaged run, a revocation or a replacement attempt invalidates old citations.
export function currentReceipt(s,ref) {
  if (s.closed || s.dirty || s.writes || !code.test(ref)) return;
  const hit=s.delivered.get(ref);
  if (!hit) return;
  const item=s.plan.items[hit.slot-1];
  const result=s.results.get(item?.group);
  const a=result?.receipt.attempt;
  if (!a || a.outcome!=="OBSERVED" || a.ordinal!==hit.attempt ||
      a.plan_id!==s.plan.plan_id || a.pin_id!==s.plan.pin_id ||
      s.grants.get(ref.split("@")[0])!==item) return;
  return {hit,item,result};
}

export function verifyCitations(s,text,record) {
  const refs=new Set();
  for (const match of text.matchAll(/\[C:V/g)) {
    const ref=/^\[C:(V[1-8]-[a-f0-9]{16}@[12])\]/.exec(text.slice(match.index,match.index+26));
    refs.add(ref?.[1]);
    if (refs.size>64) return false;
  }
  let valid=true;
  for (const ref of refs) {
    const hit=ref && currentReceipt(s,ref)?.hit;
    record({at:s.requests,valid:!!hit,...hit});
    if (!hit) valid=false;
  }
  return valid;
}

function proof(s,rule,draft) {
  const entry=draft.assessments[rule.entry_key];
  if (!entry || entry.freshness!=="CURRENT" || !entry.coverage.complete ||
      !["VERIFIED","CONTRADICTED"].includes(entry.status)) return;
  if (rule.scope==="definition") {
    const read=s.readProof;
    if (!read || read.epoch!==s.epoch || read.source!==location(s)?.file_sha256 ||
        draft.disposition!=="CHECKED") return;
    return {cite:rule.entry+"#L1-L"+read.lines,answer:entry.status==="VERIFIED" ? "YES":"NO"};
  }
  const items=s.plan.items.filter(i=>i.predicate==="test_cases_pass");
  const check=items[0], observed=draft.assessments[check?.key], minimum=draft.minimum;
  if (entry.status!=="VERIFIED" || items.length!==1 || check.minimum_keys.length!==1 ||
      minimum.length!==1 || minimum[0].key!==check.minimum_keys[0] ||
      observed?.freshness!=="CURRENT" || !observed.coverage.complete) return;
  const pass=observed.status==="VERIFIED" && minimum[0].execution==="FULFILLED" &&
    draft.disposition==="CHECKED";
  const fail=observed.status==="CONTRADICTED" && minimum[0].execution==="FAILED" &&
    draft.disposition==="BLOCKED";
  if (!pass && !fail) return;
  if (rule.scope==="repair" && pass &&
      (!s.edited || s.plan.pin.code_fingerprint===s.initialSnapshot)) return;
  for (const ref of s.delivered.keys()) {
    const live=currentReceipt(s,ref);
    if (!live || live.item!==check || observed.evidence.length!==1 ||
        live.result.artifact!==observed.evidence[0]) continue;
    const status=live.result.assessments[check.key];
    if (status.status!==observed.status || !status.coverage.complete) continue;
    return {cite:"[C:"+ref+"]",answer:rule.scope==="repair" ?
      (pass ? "FIXED":"BLOCKED") : (pass ? "YES":"NO")};
  }
}

export function rejected(reason) {
  return {review:{status:"REJECTED",reason},text:JSON.stringify({cairn:"REJECTED",reason})};
}

export function bindAnswer(s,raw) {
  const item=parseAnswer(raw), rule=s.plan.final_answer, draft=s.draft;
  if (!item) return rejected("FORMAT");
  if (item.entry!==rule.entry) return rejected("ENTRY");
  if (!s.entrySeen || !s.exposed) return rejected("NOT_DELIVERED");
  if (!draft || s.closed || s.untrusted || s.dirty || s.writes || !s.stopping ||
      s.inflight.size || s.signal.aborted || draft.pin_id!==s.plan.pin_id ||
      draft.omissions.length || draft.conflicts.length) return rejected("UNCONFIRMED");
  const missing=missingReads(s,rule,draft);
  if (missing.length) {
    const refusal=rejected("REQUIRED_READ");
    refusal.review.missing_reads=missing;
    return refusal;
  }
  const current=proof(s,rule,draft);
  if (!current) return rejected("NO_CURRENT_PROOF");
  if (current.answer!==item.answer) return rejected("CONCLUSION");
  const cite=rule.citation==="empty" ? "" : current.cite;
  // Only fill a blank. Never repair an explicit assertion about a different
  // receipt, or silently transplant a citation from another epoch.
  if (cite && item.cite && item.cite!==cite) return rejected("CITATION");
  const action=item.cite===cite ? "UNCHANGED" : cite ? "BOUND" : "CLEARED";
  return {review:{status:"ACCEPTED",action},
    text:JSON.stringify({entry:item.entry,answer:item.answer,cite})};
}

// Only a policy requesting structured delivery enables this middleware. Use
// dsh's own assembler. Never publish unvalidated final deltas, or retain the
// provider's raw replay state on a transformed terminal message.
export async function* finalStream(stream,Assembler,finalize) {
  const collected=[], parsed=new Assembler();
  let size=0;
  for await (const chunk of stream) {
    if (collected.at(-1)?.type==="finish") throw new Error("Cairn OUTPUT_INCOMPLETE");
    size+=bytes(JSON.stringify(chunk));
    if (size>1024*1024 || collected.length>=16384) throw new Error("Cairn OUTPUT_LIMIT");
    collected.push(chunk);
    parsed.push(chunk);
  }
  const final=collected.at(-1);
  if (final?.type!=="finish") throw new Error("Cairn OUTPUT_INCOMPLETE");
  const kind=final.reason?.kind;
  if (kind==="error" || kind==="aborted") {
    yield* collected.filter(c=>c.type==="usage" || c.type==="finish");
    return;
  }
  const blocks=parsed.blocks();
  const calls=blocks.some(b=>b.type==="tool-call");
  if (calls && kind==="tool-calls") {
    yield* collected;
    return;
  }
  const raw=kind==="stop" && blocks.every(b=>["text","reasoning"].includes(b.type))
    ? blocks.filter(b=>b.type==="text").map(b=>b.text).join("") : "";
  const text=await finalize(raw);
  yield {type:"block-start",index:0,blockType:"text"};
  yield {type:"text-delta",index:0,text};
  yield {type:"block-end",index:0,block:{type:"text",text}};
  for (const c of collected) if (c.type==="usage") yield c;
  yield {type:"finish",reason:final.reason};
}
