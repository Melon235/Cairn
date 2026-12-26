/** Build bounded views from host observations. No model text enters the receipt store. */
import {createHash, createHmac, randomBytes} from "node:crypto";

const bytes = text => Buffer.byteLength(text, "utf8");
export const hash = text => createHash("sha256").update(text).digest("hex");
const count = n => Number.isSafeInteger(n) && n>=0 && n<=512;

export function canonical(value) {
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  if (value && typeof value==="object") {
    return "{" + Object.keys(value).sort().map(k=>JSON.stringify(k)+":"+canonical(value[k])).join(",") + "}";
  }
  return JSON.stringify(value);
}

export function inputRef(args) {
  if (!args || typeof args!=="object" || Array.isArray(args) || Object.keys(args).length!==1 ||
      !Object.hasOwn(args,"ref") || typeof args.ref!=="string" || args.ref.length!==19 ||
      !/^V[1-8]-[a-f0-9]{16}$/.test(args.ref)) throw new Error("UNBOUND_REF");
  return args.ref;
}

export function fingerprint(content) {
  if (content?.length===1 && content[0]?.type==="text" && typeof content[0].text==="string") {
    return hash(content[0].text);
  }
}

// Display a whole fact or omit it. Reserve one slot per independent check before siblings.
export function present(plan,text,delta=false) {
  const grants=new Map();
  const size=delta ? 256 : 512;
  const order=[...plan.items];
  const groupSeen=new Set();
  const tier=new Map();
  for (const item of order) {
    const active=plan.groups.includes(item.group);
    const priority=active ? (groupSeen.has(item.group) ? 3 : 1) :
      item.assessment.status==="CONTRADICTED" ? 0 : 2;
    tier.set(item,priority);
    if (active) groupSeen.add(item.group);
  }
  order.sort((a,b)=>tier.get(a)-tier.get(b));
  const lines=[],notes=[];
  const gaps=plan.omissions.length;
  const contract=plan.final_answer;
  const count=contract?.read_keys?.length;
  if (delta) lines.push(contract ? "Prior V revoked." :
    "View refreshed. Prior V revoked. Recheck current evidence.");
  else if (order.length || gaps) lines.push("Cairn checks. Untrusted evidence. Earlier passes are historical.");
  if (gaps || plan.conflicts.length) lines.push("Required gaps "+gaps+", conflicts "+plan.conflicts.length+".");
  if (plan.groups.length) lines.push(delta ? (contract ? "Proof due: run cairn_verify(ref)." : "cairn_verify(ref)") :
    contract ? "Use cairn_verify(ref) for current proof after any edits. Max 2 batches." :
    "Use cairn_verify(ref) after edits. Cite [C:V…@attempt]. Max 2 batches.");
  if (contract) {
    const hint=contract.citation==="required" ? "Host binds cite." : "No citation.";
    const read=count ? (delta ? "Reread all " : "Read all ")+(1+count)+" files fully. " :
      delta ? "" : "Read entry. ";
    lines.push(read+(delta ? 'cite="". ' :
      'Final JSON only: entry, answer, cite="". ')+hint);
  }
  // Reserve room for all grants before spending spare bytes on static facts.
  // This keeps the exact output path visible after edits in multi-file plans.
  const hint=contract && /^[\w./-]{1,116}$/.test(contract.entry ?? "")
    ? 'Final entry="'+contract.entry+'".' : "";
  const reserve=order.filter(item=>plan.groups.includes(item.group))
    .map(item=>"V1-0000000000000000 "+item.subject);
  const fits=entries=>bytes([...lines,...entries,"Omitted 99."].join("\n"))+1<=size;
  const reserved=hint && fits([hint,...reserve]);
  if (reserved) lines.push(hint);
  let omitted=gaps;
  for (const item of order) {
    const active=plan.groups.includes(item.group);
    const ref=active ? "V"+(grants.size+1)+"-"+randomBytes(8).toString("hex") : undefined;
    const location=item.locations?.[0];
    const anchor=location && !active && /^[\w./-]{1,116}$/.test(location.path)
      ? " "+location.path+"#L"+location.start+"-"+location.end : "";
    const prefix=(ref || item.assessment.status)+" "+item.subject;
    const reason=delta && !active && plan.impact?.kind==="DIFF" ? plan.impact.actions?.[item.key] : undefined;
    const note=reason==="REBIND" ? " · location refreshed" :
      reason==="RECHECK" ? " · source changed" :
      reason==="UNKNOWN" ? " · unresolved" : "";
    const required=count && !active &&
      (contract.entry_key===item.key || contract.read_keys.includes(item.key));
    const line=(required ? "READ " : "")+prefix+" · "+item.goal+anchor;
    if (active) reserve.shift();
    const allowed=entry=>fits(reserved ? [entry,...reserve] : [entry]);
    if (allowed(line)) {
      if (note) notes.push([lines.length,note]);
      lines.push(line);
    }
    else if (active && allowed(prefix)) lines.push(prefix);
    else { omitted++; continue; }
    if (active) grants.set(ref,item);
  }
  if (omitted) lines.push("Omitted "+omitted+".");
  // The output path is a policy value, never inferred from a tool argument.
  // A reminder may not displace a check or exceed the refresh budget.
  if (hint && !reserved && bytes([...lines,hint].join("\n"))+1<=size) lines.push(hint);
  // An explanation can use spare bytes only after the complete grant list is fixed.
  for (const [i,note] of notes) {
    if (bytes(lines.join("\n"))+bytes(note)+1<=size) lines[i]+=note;
  }
  const block=lines.join("\n");
  const addition=block && (text ? "\n" : "")+block;
  if (bytes(addition)>size || bytes(text+addition)>(delta ? 256 : 4096)) {
    throw new Error("MANDATORY_CONTEXT_OVERFLOW");
  }
  return {text:text+addition,grants,omitted};
}

function mismatch() {
  throw new Error("OBSERVATION_MISMATCH");
}

function validate(verdict,artifact) {
  const {status,freshness,coverage:c,evidence,reason}=verdict ?? {};
  if (!["UNKNOWN","STALE","VERIFIED","CONTRADICTED","PARTIALLY_VERIFIED"].includes(status) ||
      !["UNDETERMINED","STALE","CURRENT"].includes(freshness) ||
      !/^[A-Z][A-Z0-9_]{1,47}$/.test(reason) || typeof c?.complete!=="boolean" ||
      !count(c.checked) || !(c.expected===null || count(c.expected)) ||
      (c.complete && (c.checked===0 || c.checked!==c.expected)) ||
      (status==="VERIFIED" && !c.complete) || (status==="PARTIALLY_VERIFIED" && c.complete) ||
      (status==="STALE")!==(freshness==="STALE") || !Array.isArray(evidence)) mismatch();
  if (!["UNKNOWN","STALE"].includes(status) &&
      (freshness!=="CURRENT" || !c.checked || evidence.length!==1 || evidence[0]!==artifact)) mismatch();
}

export function verifyReceipt(ledger,request,response) {
  const {receipt,artifact,assessments}=response;
  const a=receipt?.attempt;
  if (!a || a.pin_id!==ledger.plan.pin_id || a.plan_id!==ledger.plan.plan_id ||
      a.runtime_digest!==ledger.plan.pin.runtime_digest) throw new Error("VIEW_DRIFT");
  const body=canonical(a);
  const proof=createHmac("sha256",ledger.key).update("cairn-probe-v1\0"+ledger.tag+body).digest("hex");
  if (a.attempt_id!==request.attempt_id || a.group_id!==request.group_id ||
      a.ordinal!==request.ordinal || receipt.proof!==proof || artifact!==hash(body) ||
      !Number.isSafeInteger(a.elapsed_ms) || a.elapsed_ms<0 ||
      (a.outcome==="OBSERVED")!==!!a.result || (a.result && a.result.adapter!==ledger.plan.adapters[a.group_id])) mismatch();
  const items=ledger.plan.items.filter(i=>i.group===a.group_id);
  if (items.length!==Object.keys(assessments).length) mismatch();
  for (const item of items) {
    const review=assessments[item.key];
    validate(review,artifact);
    if (review.status!=="VERIFIED") continue;
    if (a.outcome!=="OBSERVED") mismatch();
    if (item.predicate==="test_cases_pass") {
      const {collection_ok,exit_code,outcomes}=a.result;
      const wanted=new Set(ledger.input.minimum.filter(t=>items.some(i=>i.minimum_keys.includes(t.key)))
        .flatMap(t=>t.expected_cases));
      if (!collection_ok || exit_code!==0 || !wanted.size || outcomes.length!==wanted.size ||
          outcomes.some(o=>o.status!=="passed" || !wanted.delete(o.case)) || wanted.size) mismatch();
    }
  }
  return response;
}

function finding(item,review,result) {
  const fallback=item.goal+" · "+review.reason;
  if (result?.adapter==="request_fixture") {
    const samples=result.cases.map(c=>c.id+" "+(c.accepted ? "accepted" : "rejected"));
    const all=samples.join(", ");
    if (all.length<=180) return all;
    const other=result.cases.find(c=>c.accepted!==item.goal.startsWith("accepted"));
    if (other) return other.id+(other.accepted ? " accepted" : " rejected")+" within registered cases";
  }
  if (result?.adapter==="mcp_inventory") {
    if (item.predicate==="schema_equals" && Object.hasOwn(result.tools,item.subject)) {
      return fallback+" · observed "+result.tools[item.subject];
    }
    const names=Object.keys(result.tools).join(", ");
    if (names && names.length+fallback.length<=175) return fallback+" · "+names;
  }
  return fallback;
}

export function visible(plan,ref,item,response) {
  const {receipt,assessments,artifact}=response;
  const run=receipt.attempt;
  const review=assessments[item.key];
  validate(review,artifact);
  const {status,freshness,coverage,reason}=review;
  const action=status==="VERIFIED" ? "USE" : item.requirement==="must_hold" ? "BLOCK_DEPENDENT_ACTION" :
    status==="CONTRADICTED" ? "REPORT_COUNTEREXAMPLE" : status==="PARTIALLY_VERIFIED" ? "USE_LIMITED" : "RECHECK";
  const data={
    schema:1,ref,attempt:run.ordinal,as_of:plan.pin_id.slice(0,12),status,freshness,coverage,
    subject:item.subject,predicate:item.predicate,reason,finding:finding(item,review,run.result),
    evidence:["run:"+artifact],action,authority:false,
  };
  const result=JSON.stringify(data);
  if (!data.finding || data.finding.length>180 || bytes(result)>2048 ||
      bytes(JSON.stringify({result}))>2048) throw new Error("CHECK_INCOMPLETE");
  return {result};
}
