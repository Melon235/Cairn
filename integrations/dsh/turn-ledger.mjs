/** dsh owns the turn. Grants, attempts and retained evidence never enter conversation state. */
import {randomBytes} from "node:crypto";
import {realpathSync} from "node:fs";
import {startFile} from "./trace.mjs";
import {fingerprint, hash, inputRef, present, verifyReceipt, visible} from "./assessment-view.mjs";
import {bindAnswer,finalStream,receiveRead,rejected,rememberRead,verifyCitations} from "./final-answer.mjs";

const nonce=()=>randomBytes(16).toString("hex");
const readonly=new Set(["cairn_read","cairn_verify","read","glob","grep"]);
const editors=new Set(["edit","write","apply_patch","str_replace_editor"]);
const byteLength=s=>Buffer.byteLength(s,"utf8");
const reject=code=>{ throw new Error(code); };
const record=(s,event,fields={})=>s.file?.record(event,{epoch:s.epoch,...fields});
const stamp=(s,item)=>s.plan.items.indexOf(item)+1;
const bound=s=>({plan_id:s.plan.plan_id,pin_id:s.plan.pin_id,input:s.input});
const active=(s,epoch)=>!s.closed && s.epoch===epoch && !s.writes && !s.dirty && !s.stopping;
const statusCodes=new Set(["BAD_ENVELOPE","RUN_NOT_ALLOWED","VIEW_DRIFT","BUDGET_EXHAUSTED",
  "UNBOUND_REF","OBSERVATION_MISMATCH","CHECK_INCOMPLETE"]);

function invalidate(s,reason) {
  ++s.epoch;
  s.controller.abort();
  s.controller=new AbortController();
  s.dirty=true;
  s.suspended=false;
  s.draft=undefined;
  s.opening=undefined;
  s.grants.clear();
  s.pending.clear();
  s.reads.clear();
  s.readProof=undefined;
  s.answer=undefined;
  if (reason!=="POSSIBLE_WRITE") s.entrySeen=false;
  s.inflight.clear();
  s.delivered.clear();
  s.exposed=false;
  record(s,"invalidated",{reason});
}

function checkStable(before,next) {
  for (const field of Object.keys(before.pin)) {
    if (field!=="code_fingerprint" && before.pin[field]!==next.pin[field]) reject("VIEW_DRIFT");
  }
  if ((before.pin_id===next.pin_id)!==(before.pin.code_fingerprint===next.pin.code_fingerprint) ||
      (before.pin_id===next.pin_id && before.plan_id!==next.plan_id)) reject("VIEW_DRIFT");
}

function issue(s,text,delta) {
  const view=present(s.plan,text,delta);
  s.grants=view.grants;
  record(s,"displayed",{delta,bytes:byteLength(view.text),omitted:view.omitted,
    slots:[...view.grants.values()].map(item=>stamp(s,item))});
  s.evidence?.record("plan",{epoch:s.epoch,plan:s.plan,
    slots:[...view.grants.values()].map(item=>item.key)});
  return view.text;
}

function displayed(s,message) {
  if (message) s.opening={id:message.id,hash:fingerprint(message.content)};
}

function usage(chunk) {
  const entry={};
  for (const name of ["inputTokens","outputTokens","totalTokens","cacheReadTokens",
      "cacheWriteTokens","reasoningTokens"]) {
    if (Number.isSafeInteger(chunk[name]) && chunk[name]>=0) entry[name]=chunk[name];
  }
  return entry;
}

async function* observeStream(s,stream,n,kind) {
  let tokens,finished=false;
  try {
    for await (const chunk of stream) {
      if (chunk.type==="usage") tokens=usage(chunk.usage);
      if (chunk.type==="finish") finished=true;
      yield chunk;
    }
  } finally {
    record(s,"usage",{request:n,kind,finished,tokens:tokens ?? null});
  }
}

function request(s,options,next,api) {
  const n=++s.requests;
  const kind=options.purpose==="compaction" ? "compaction" : "main";
  const deliveries=[];
  let included=false;
  if (kind==="main" && active(s,s.epoch)) {
    for (const m of options.messages) {
      if (s.opening && m.id===s.opening.id && m.source?.kind==="cairn-recall" &&
          fingerprint(m.content)===s.opening.hash) s.exposed=included=true;
      if (m.role!=="tool" || m.isError) continue;
      receiveRead(s,m);
      const p=s.pending.get(m.toolCallId);
      if (!p || p.epoch!==s.epoch || fingerprint(m.content)!==p.hash) continue;
      if (!s.delivered.has(p.cite)) {
        s.delivered.set(p.cite,{slot:p.slot,attempt:p.attempt,request:n});
        deliveries.push({slot:p.slot,attempt:p.attempt});
      }
    }
  }
  record(s,"request",{request:n,kind,included,model:options.model,delivered:deliveries.length});
  for (const entry of deliveries) record(s,"delivered",{request:n,...entry});
  const stream=observeStream(s,next(),n,kind);
  if (!s.assist || !s.plan.final_answer || kind!=="main") return stream;
  const epoch=s.epoch;
  return finalStream(stream,api.BlockAssembler,async raw=>{
    if (!active(s,epoch)) reject("VIEW_DRIFT");
    await seal(s,api,s.signal);
    if (s.closed || s.epoch!==epoch || s.signal.aborted) reject("VIEW_DRIFT");
    const {review,text}=await reviewAnswer(s,raw,api);
    s.answer=review;
    record(s,"answer",review);
    return text;
  });
}

// A valid draft can go stale before the first text delta. Never release a
// structured success based on that draft alone. The independent turn/end
// confirmation remains necessary for changes after the response is shown.
export async function reviewAnswer(s,raw,api) {
  const candidate=bindAnswer(s,raw);
  if (candidate.review.status!=="ACCEPTED") return candidate;
  const {epoch,barrier,draft}=s;
  try {
    await current(s,api,s.signal);
    const live=await s.bridge.send(s,"plan",s.input,s.signal);
    if (!s.signal.aborted && !s.closed && !s.dirty && !s.writes && !s.untrusted &&
        s.stopping && epoch===s.epoch && barrier===s.barrier && draft===s.draft &&
        live.pin_id===s.plan.pin_id && live.plan_id===s.plan.plan_id) {
      return bindAnswer(s,raw);
    }
  } catch { /* fail closed, do not disclose a collector error */ }
  s.untrusted=true;
  return rejected("UNCONFIRMED");
}

function citations(s,message) {
  const blocks=message?.content ?? [];
  const text=blocks.filter(b=>b.type==="text").map(b=>b.text).join("");
  const valid=verifyCitations(s,text,fields=>record(s,"cited",fields));
  if (!blocks.some(b=>b.type==="tool-call")) s.badCitation=!valid;
}

async function current(s,api,signal) {
  const cwd=await api.ensure(s.agent,signal);
  if (cwd!==s.cwd || realpathSync(cwd)!==s.cwd) reject("VIEW_DRIFT");
  s.bridge.check(s);
}

async function run(s,api,item,epoch,signal) {
  const group=item.group;
  if (!active(s,epoch)) reject("UNBOUND_REF");
  await current(s,api,signal);
  signal.throwIfAborted();
  if (!active(s,epoch)) reject("UNBOUND_REF");
  if (s.results.has(group)) {
    // Cached evidence also needs a live recheck, including edits external to dsh.
    const fresh=await s.bridge.send(s,"plan",s.input,signal);
    if (!active(s,epoch) || fresh.plan_id!==s.plan.plan_id) reject("VIEW_DRIFT");
    return s.results.get(group);
  }
  const family=s.plan.adapters[group]==="pytest_minimum" ? "tests" : "metadata";
  const limit=s.remaining[family];
  if (s.starts>=2 || limit<=0) reject("BUDGET_EXHAUSTED");
  const ordinal=++s.starts;
  s.remaining[family]=0;
  const job={...bound(s),group_id:group,attempt_id:nonce(),ordinal,remaining_ms:limit};
  record(s,"reserved",{slot:stamp(s,item),ordinal,family,remaining_ms:limit});
  const result=await s.bridge.send(s,"probe",job,signal);
  if (!active(s,epoch) || signal.aborted) reject("CHECK_INCOMPLETE");
  await current(s,api,signal);
  if (!active(s,epoch) || signal.aborted) reject("CHECK_INCOMPLETE");
  verifyReceipt(s,job,result);
  const a=result.receipt.attempt;
  s.remaining[family]=Math.max(0,limit-a.elapsed_ms);
  s.results.set(group,result);
  record(s,"observed",{ordinal,family,elapsed_ms:a.elapsed_ms,outcome:a.outcome,
    verdicts:Object.values(result.assessments).map(v=>v.status)});
  s.evidence?.record("observation",{epoch,attempt:a,artifact:result.artifact,assessments:result.assessments});
  return result;
}

async function verify(s,api,args,exec) {
  const ref=inputRef(args);
  const item=s?.grants.get(ref);
  if (!item || !s.exposed || !active(s,s.epoch) || exec.agent!==s.agent ||
      exec.parent!==undefined || !exec.callId || exec.signal.aborted) reject("UNBOUND_REF");
  const {epoch}=s;
  const group=item.group;
  record(s,"requested",{slot:stamp(s,item)});
  let call=s.inflight.get(group);
  if (!call) {
    const signal=AbortSignal.any([exec.signal,s.controller.signal]);
    call=s.tail.then(()=>run(s,api,item,epoch,signal));
    s.tail=call.catch(()=>{});
    s.inflight.set(group,call);
  }
  try {
    const result=await call;
    if (!active(s,epoch) || exec.signal.aborted || item!==s.grants.get(ref)) reject("UNBOUND_REF");
    const response=visible(s.plan,ref,item,result);
    const attempt=result.receipt.attempt.ordinal;
    s.pending.set(exec.callId,{cite:ref+"@"+attempt,slot:stamp(s,item),attempt,
      hash:hash(response.result),epoch});
    record(s,"returned",{slot:stamp(s,item),ordinal:attempt,bytes:byteLength(response.result),
      wrapped_bytes:byteLength(JSON.stringify(response))});
    return response;
  } catch (err) {
    const reason=statusCodes.has(err.message) ? err.message : "CHECK_INCOMPLETE";
    if (active(s,epoch) && reason!=="BUDGET_EXHAUSTED") {
      s.results.delete(group);
      if (reason==="VIEW_DRIFT" || reason==="OBSERVATION_MISMATCH") {
        invalidate(s,reason);
        api.reads?.revoke?.(s.agent.session);
        if (reason==="OBSERVATION_MISMATCH") s.untrusted=true;
      }
    }
    record(s,"denied",{reason});
    reject(reason);
  } finally {
    if (s.inflight.get(group)===call) s.inflight.delete(group);
  }
}

async function refresh(s,api,signal,decision) {
  if (s.closed || s.untrusted || s.writes) reject("CHECK_INCOMPLETE");
  s.stopping=false;
  s.draft=undefined;
  s.answer=undefined;
  s.badCitation=false;
  if (decision.messages.some(m=>m.role==="user" && m.source?.kind==="user" && m.id!==s.userId)) {
    invalidate(s,"TASK_CHANGED");
    reject("VIEW_DRIFT");
  }
  await s.tail;
  const {epoch,barrier}=s;
  await current(s,api,signal);
  const body={refresh:true,input:s.input};
  // A previous projection is a hint only. Leave space for the IPC header and
  // fall back to local reconstruction if adding the hint would exceed the cap.
  if (s.plan.basis && byteLength(JSON.stringify({...body,prior:s.plan.basis}))<=128*1024-512) {
    body.prior=s.plan.basis;
  }
  const plan=await s.bridge.send(s,"plan",body,signal);
  signal.throwIfAborted();
  if (s.closed || s.epoch!==epoch || s.barrier!==barrier || s.writes) reject("VIEW_DRIFT");
  checkStable(s.plan,plan);
  const changed=s.plan.pin_id!==plan.pin_id;
  if (!changed && s.suspended) {
    // No command parsing. Resume only after the trusted collector has checked
    // the entire pin, the policy and the plan. Keep grant object identity.
    s.suspended=s.dirty=false;
    api.reads?.suspend?.(s.agent.session,false);
    record(s,"resumed",{changes:s.changes});
  }
  if (!changed && !s.dirty) return decision;
  if (!s.dirty || s.suspended) invalidate(s,"EXTERNAL_CHANGE");
  if (plan.impact) {
    const actions=Object.values(plan.impact.actions);
    record(s,"impact",{mode:plan.impact.kind,files:plan.impact.changed_files,
      fresh:plan.impact.fresh.length,
      counts:Object.fromEntries(["REUSE","REBIND","RECHECK","UNKNOWN","REMOVED"].map(
        name=>[name,actions.filter(x=>x===name).length]))});
  }
  if (changed) {
    api.reads?.revoke?.(s.agent.session);
    s.results.clear();
    if (s.changes>=s.maxChanges) reject("BUDGET_EXHAUSTED");
    ++s.changes;
  } else api.reads?.suspend?.(s.agent.session,false);
  s.input={...s.input,snapshot:plan.pin.code_fingerprint};
  s.plan=plan;
  s.dirty=false;
  const text=issue(s,"",true);
  const message=api.createUserMessage({content:[{type:"text",text}],
    source:{kind:"cairn-recall",form:"refresh"}});
  displayed(s,message);
  return {...decision,messages:[...decision.messages,message]};
}

async function seal(s,api,signal) {
  if (s.closed || s.dirty || s.writes || s.untrusted || signal.aborted) return;
  const {epoch}=s;
  s.stopping=true;
  s.draft=undefined;
  try {
    await s.tail;
    await current(s,api,signal);
    const receipts=[...s.results.values()].map(r=>r.receipt).sort((a,b)=>a.attempt.ordinal-b.attempt.ordinal);
    const draft=await s.bridge.send(s,"seal",{...bound(s),receipts},signal);
    if (epoch!==s.epoch || !s.stopping || s.closed || s.writes || signal.aborted ||
        draft.pin_id!==s.plan.pin_id || !["CHECKED","BLOCKED","INCOMPLETE","NO_REQUIREMENTS"].includes(draft.disposition)) return;
    s.draft=draft;
    record(s,"sealed",{disposition:draft.disposition});
  } catch {
    record(s,"seal_failed");
  }
}


export function createHost(ctx,config,api,bridge) {
  const assist=config.assessment==="assist";
  const ledgers=new WeakMap();
  // The stream API supplies only sessionId. This index never grants execution authority.
  const streams=new Map();

  function close(session,completed=false) {
    const s=ledgers.get(session);
    if (!s) return;
    let confirmed=false;
    try {
      if (completed && s.stopping && s.draft && !s.untrusted && !s.dirty && !s.writes &&
          !s.inflight.size && !s.signal.aborted) confirmed=bridge.confirm(s);
    } catch { /* final view could not be confirmed */ }
    const answer=s.badCitation ? {status:"REJECTED",reason:"CITATION"} : s.answer;
    const rejected=answer?.status==="REJECTED" || (s.plan?.final_answer && !answer);
    s.closed=true;
    s.controller.abort();
    s.worker?.release();
    ledgers.delete(session);
    if (streams.get(session.id)===s) streams.delete(session.id);
    s.grants.clear();
    s.inflight.clear();
    s.pending.clear();
    s.reads.clear();
    s.delivered.clear();
    s.results.clear();
    s.key.fill(0);
    if (assist) api.reads?.revoke?.(session);
    try {
      // A rejected answer must not downgrade a proven blocking counterexample
      // to an unknown result. Keep that independent failure in the terminal.
      const valid=confirmed && (!rejected || s.draft.disposition==="BLOCKED");
      const disposition=assist ? (valid ? s.draft.disposition : "UNCONFIRMED") : "SHADOW";
      record(s,"terminal",{disposition,requests:s.requests,attempts:s.starts,active:0});
      s.evidence?.record("delivery",{disposition,as_of:new Date().toISOString(),epoch:s.epoch,
        review:confirmed ? s.draft : undefined,answer:assist && confirmed ? answer : undefined});
      if (assist) {
        const minimum=confirmed ? s.draft.minimum.map(m=>m.key+"="+m.execution).join(", ") : "";
        const filename=s.evidence?.filename;
        console.error("Cairn verification",disposition,minimum,filename ?? "");
        if (answer) console.error("Cairn answer",confirmed ? answer.status : "UNCONFIRMED",answer.reason ?? "");
      }
    } finally {
      s.file?.close();
      s.evidence?.close();
    }
  }
  ctx.on("agent/disposed",({agent})=>close(agent.session));
  ctx.on("agent/error",({agent,turn})=>{
    if (ledgers.get(agent.session)?.turn===turn) close(agent.session);
  });
  ctx.on("session/event",(session,event)=>{
    const s=ledgers.get(session);
    if (!s) return;
    if (event.type==="turn/end" && s.turn===event.data?.turn) {
      close(session,event.data.reason?.kind==="completed");
    } else if (event.type==="assistant/message" && assist) citations(s,event.data.message);
  });
  ctx.on("llm/stream",(options,next)=>{
    const s=streams.get(options.sessionId);
    return s ? request(s,options,next,api) : next();
  });
  if (assist) {
    ctx.tools.register(api.defineTool({
      name:"cairn_verify",
      description:"Run an approved current check by exact V reference. Supply only ref. Cite a delivered result [C:V…@attempt]. A check covers only its stated scope.",
      // The pinned dsh value DSL only supports a subset of JSON Schema. inputRef enforces length and pattern.
      parameters:{ref:{type:"string",required:true,description:"Current V1..V8 plus hyphen and 16 lowercase hex digits."}},
      output:{
        schema:{type:"object",additionalProperties:false,properties:{result:{type:"string",required:true}}},
        render:(_args,value)=>[{type:"text",text:value.result}],
      },
      async execute(args,exec) {
        return verify(ledgers.get(exec.agent?.session),api,args,exec);
      },
    }));
    ctx.on("tools/execute",async (exec,next)=>{
      const session=exec.agent?.session;
      const s=ledgers.get(session);
      if (!s || readonly.has(exec.name)) return next();
      ++s.writes;
      ++s.barrier;
      // An unknown tool can write, even when it looks like a simple shell read.
      // Freeze all authority while it runs. Editors and probes in flight must
      // still be revoked immediately, even if an edit later turns out to fail.
      if (!editors.has(exec.name) && !s.stopping && !s.inflight.size && (!s.dirty || s.suspended)) {
        s.suspended=s.dirty=true;
        record(s,"suspended");
      } else invalidate(s,"POSSIBLE_WRITE");
      api.reads?.suspend?.(session,true);
      try {
        await s.tail;
        if (s.closed) reject("UNBOUND_REF");
        return await next();
      } finally {
        --s.writes;
      }
    },{prepend:true});
    ctx.on("tools/result",(exec,result)=>{
      const s=ledgers.get(exec.agent?.session);
      if (!s) return;
      if (exec.name==="read") {
        rememberRead(s,exec,result);
      } else if (editors.has(exec.name) &&
                 exec.agent===s.agent && exec.parent===undefined && !result.isError) {
        s.edited=true;
      } else if (exec.name==="cairn_verify") {
        const p=s.pending.get(exec.callId);
        if (p && (result.isError || fingerprint(result.content)!==p.hash)) s.pending.delete(exec.callId);
      } else if (exec.name==="bash" && /(?:^|\W)pytest(?:\W|$)/.test(exec.arguments?.command ?? "") &&
                 (result.isError || result.value?.exitCode!==0)) {
        for (const [id] of s.results) {
          if (s.plan.adapters[id]==="pytest_minimum") s.results.delete(id);
        }
        record(s,"unmanaged_failure");
      }
    });
    ctx.on("agent/pre-step",async ({agent,turn,step,signal},next)=>{
      const decision=await next();
      const s=ledgers.get(agent.session);
      if (!s || step===1 || signal.aborted || decision.kind==="reject") return decision;
      try {
        if (s.turn!==turn || s.agent!==agent) reject("VIEW_DRIFT");
        return await refresh(s,api,signal,decision);
      } catch (err) {
        const reason=statusCodes.has(err?.message) ? err.message : "CHECK_INCOMPLETE";
        record(s,"refresh_failed",{reason,changes:s.changes,limit:s.maxChanges});
        close(agent.session);
        if (reason==="BUDGET_EXHAUSTED") reject("Cairn BUDGET_EXHAUSTED. Start a new turn to continue checking.");
        reject("Cairn "+reason+". Restart the task with a stable, approved workspace.");
      }
    },{prepend:true});
    ctx.on("agent/turn-stopping",async ({agent,turn,signal})=>{
      const s=ledgers.get(agent.session);
      if (s && s.turn===turn && s.agent===agent && !s.stopping) await seal(s,api,signal);
    });
  }

  async function begin({agent,turn,signal,cwd,memory,task,text,user,warm}) {
    close(agent.session);
    if (streams.has(agent.session.id)) reject("VIEW_DRIFT");
    const input={head:memory.head,snapshot:memory.snapshot,revision:memory.revision,task,
      scope:config.scope,minimum:config.minimum};
    const s={cwd,tag:nonce(),key:randomBytes(32),epoch:0,turn,agent,userId:user.id,signal,
      assist,reads:new Map(),initialSnapshot:memory.snapshot,
      input,bridge,warm,closed:false,dirty:false,suspended:false,barrier:0,stopping:false,
      changes:0,maxChanges:config.maxChanges ?? 4,writes:0,starts:0,requests:0,
      remaining:{metadata:3000,tests:30000},tail:Promise.resolve(),controller:new AbortController(),
      pending:new Map(),delivered:new Map(),grants:new Map(),inflight:new Map(),results:new Map()};
    ledgers.set(agent.session,s);
    streams.set(agent.session.id,s);
    try {
      if (config.traceDir) s.file=startFile(config.traceDir,cwd,"assessment");
      if (config.evidenceDir) s.evidence=startFile(config.evidenceDir,cwd,"review");
      const t=performance.now();
      const plan=await bridge.send(s,"plan",input,signal);
      signal.throwIfAborted();
      if (s.closed || s.epoch!==0) reject("VIEW_DRIFT");
      s.plan=plan;
      record(s,"planned",{mode:config.assessment,count:plan.items.length,
        checks:plan.items.map(item=>({predicate:item.predicate,status:item.assessment.status,
          reason:item.assessment.reason})),omitted:plan.omissions.length,
        conflicts:plan.conflicts.length,elapsed_ms:Math.ceil(performance.now()-t)});
      if (assist && s.initialFrame) record(s,"bridge",s.initialFrame);
      return assist ? issue(s,text,false) : text;
    } catch (err) {
      close(agent.session);
      throw err;
    }
  }
  begin.display=(session,message)=>{
    const s=ledgers.get(session);
    if (s && assist) displayed(s,message);
  };
  return begin;
}
