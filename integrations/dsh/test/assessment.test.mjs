import assert from "node:assert/strict";
import {createHmac} from "node:crypto";
import {readFileSync} from "node:fs";
import test from "node:test";

import {canonical, hash, inputRef, present, verifyReceipt, visible} from "../assessment-view.mjs";
import {createHost} from "../turn-ledger.mjs";
import {render} from "../index.mjs";
import {flashOptions} from "../flash.mjs";
import {view} from "../retrieval.mjs";

const file=name=>JSON.parse(readFileSync(new URL("../../../evaluation/development/flash/"+name,import.meta.url)));
const examples=file("verify.examples.json");
const fixture=file("verify.runtime-cases.json");
const D="a".repeat(64), HEAD="b".repeat(40);
const first=examples[0].data.ref;
const cases=[hash("test_limits[0]"),hash("test_limits[1]"),hash("test_limits[2]")];
const config={assessment:"assist",minimum:[{key:"limits",expected_cases:cases}]};
const memory={head:HEAD,snapshot:D,revision:HEAD,rules:[],wiki:[],evidence:[]};
const makeMessage=fields=>({role:"user",id:Math.random().toString(36).slice(2),...fields});
const plan=(code=D)=>({
  plan_id:hash("plan"+code),pin_id:hash("pin"+code),pin:{runtime_digest:D,head:HEAD,code_fingerprint:code},
  groups:["batch","second"],adapters:{batch:"pytest_minimum",second:"request_fixture"},
  items:[
    {key:"must",predicate:"test_cases_pass",subject:"test_limits",goal:"minimum tests pass",
      group:"batch",minimum_keys:["limits"],requirement:"must_hold",assessment:{status:"UNKNOWN",reason:"NOT_RUN"}},
    {key:"fixture",predicate:"accepts_fixture",subject:"ChangeRequest.model_validate",goal:"accepted for modules-1",
      group:"second",minimum_keys:[],requirement:"answer",assessment:{status:"UNKNOWN",reason:"NOT_RUN"}},
  ],omissions:[],conflicts:[],
});

function success(s,job) {
  const attempt={plan_id:s.plan.plan_id,pin_id:s.plan.pin_id,group_id:job.group_id,attempt_id:job.attempt_id,
    runtime_digest:s.plan.pin.runtime_digest,outcome:"OBSERVED",elapsed_ms:40,ordinal:job.ordinal,
    result:job.group_id==="batch" ? {adapter:"pytest_minimum",collection_ok:true,exit_code:0,
      outcomes:cases.map(c=>({case:c,status:"passed"}))} :
      {adapter:"request_fixture",cases:[{id:"modules-1",accepted:true}]}};
  const response={receipt:{attempt}};
  sign(s,response);
  const n=job.group_id==="batch" ? 3 : 1;
  response.assessments={[job.group_id==="batch" ? "must":"fixture"]:{
    status:"VERIFIED",freshness:"CURRENT",coverage:{checked:n,expected:n,complete:true},
    reason:"ALL_PRESENT",evidence:[response.artifact],
  }};
  return response;
}

function sign(s,response) {
  const body=canonical(response.receipt.attempt);
  response.artifact=hash(body);
  response.receipt.proof=createHmac("sha256",s.key).update("cairn-probe-v1\0"+s.tag+body).digest("hex");
}

async function fixtureHost(options={}) {
  const controller=new AbortController(), signal=controller.signal;
  const session={id:"same-id"}, agent={session};
  const cwd=process.cwd();
  let ledger, tool;
  const api={cwd,starts:0,valid:true,plan:plan(),messages:[],rows:[],active:0,
    createUserMessage:makeMessage,defineTool:def=>def,ensure:async()=>api.cwd,
    reads:{revoke:()=>api.revoked=true,suspend:(_,value)=>api.paused=value}};
  const ctx={on:(name,handler)=>ctx[name]=handler, tools:{register:t=>tool=t}};
  const bridge={
    check(){ if (!api.valid) throw new Error("VIEW_DRIFT"); },
    async send(s,op,data,signal) {
      ledger=s;
      if (op==="plan") {
        api.lastPlanInput=data;
        if (api.onPlan) await api.onPlan();
        return api.plan;
      }
      if (op==="seal") return {pin_id:s.plan.pin_id,disposition:data.receipts.length===2 ? "CHECKED":"INCOMPLETE",minimum:[]};
      api.starts++;
      api.active++;
      try {
        assert.equal(api.active,1);
        if (api.wait) await api.wait(signal);
        return success(s,data);
      } finally { api.active--; }
    },
    confirm:()=>api.valid,
  };
  const begin=createHost(ctx,{...config,...options},api,bridge);
  async function stream(messages=api.messages,purpose) {
    const stream=ctx["llm/stream"]({sessionId:session.id,messages,purpose,model:"deepseek-flash"},async function*(){
      yield {type:"usage",usage:{inputTokens:4,outputTokens:2,cacheReadTokens:3,reasoningTokens:1}};
      yield {type:"finish"};
    });
    for await (const chunk of stream) assert.ok(chunk.type);
  }
  const start=async(turn=1)=>{
    const text=await begin({agent,turn,signal,cwd,memory,task:"Check",text:"",user:{id:"human"}});
    const message=makeMessage({source:{kind:"cairn-recall"},content:[{type:"text",text}]});
    begin.display(session,message);
    api.s=ledger;
    ledger.file={close(){},record:(event,row)=>api.rows.push({event,...row})};
    api.messages=[message];
    await stream();
    return [...ledger.grants.keys()];
  };
  const end=(reason="completed",turn=1)=>ctx["session/event"](session,{type:"turn/end",data:{turn,reason:{kind:reason}}});
  const stop=()=>ctx["agent/turn-stopping"]({agent,turn:1,signal});
  const write=(fn=async()=>{})=>ctx["tools/execute"]({agent,name:"edit"},fn);
  const shell=(fn=async()=>{})=>ctx["tools/execute"]({agent,name:"bash",arguments:{command:"pwd"}},fn);
  const cite=ref=>ctx["session/event"](session,{type:"assistant/message",data:{message:{
    content:[{type:"text",text:"[C:"+ref+"]"}]}}});
  const refresh=async()=>{
    const d=await ctx["agent/pre-step"]({agent,turn:1,step:2,signal},async()=>({kind:"accept",messages:[]}));
    api.messages.push(...d.messages);
    await stream();
    return [...ledger.grants.keys()];
  };
  let n=0;
  async function call(ref,override={}) {
    const exec={agent,callId:String(++n),signal,name:"cairn_verify",...override};
    const output=await tool.execute({ref},exec);
    const content=tool.output.render({},output);
    ctx["tools/result"](exec,{content});
    return {role:"tool",toolCallId:exec.callId,content};
  }
  Object.assign(api,{ctx,session,agent,signal,call,start,stream,write,shell,refresh,cite,end,stop});
  api.refs=await start();
  return api;
}

test("E04 actual tool input enforces all structural input examples",()=>{
  for (const row of examples.filter(r=>r.kind==="input")) {
    if (row.valid) assert.equal(inputRef(row.data),row.data.ref);
    else assert.throws(()=>inputRef(row.data),/UNBOUND_REF/);
  }
});

for (const scenario of fixture.cases) test("E04 "+scenario.id+" "+scenario.event,async()=>{
  const a=await fixtureHost();
  const s=a.s, example=examples[scenario.example_index].data;
  const ref=example.ref;
  assert.equal(ref,first);
  s.grants.set(first,s.plan.items[0]);
  const expect=new RegExp(scenario.expected_code);
  if (scenario.stage==="input") {
    let override={};
    switch (scenario.id) {
      case "D01": override={agent:{session:{id:a.session.id}}}; break;
      case "D02": await a.start(2); break;
      case "D03": await a.write(); await a.refresh(); break;
      case "D04": a.cwd="/"; break;
      case "D05": a.valid=false; break;
      case "D06": s.starts=2; break;
      default: assert.fail();
    }
    await assert.rejects(a.call(ref,override),expect);
  } else {
    const job={attempt_id:"id",ordinal:example.attempt,group_id:"batch"};
    const candidate=success(s,job);
    const run=candidate.receipt.attempt;
    switch (scenario.id) {
      case "D07":
        run.result.outcomes[0].case=hash("wrong");
        sign(s,candidate);
        candidate.assessments.must.evidence=[candidate.artifact];
        break;
      case "D08": run.attempt_id="part-2"; break;
      case "D09": candidate.assessments.must.evidence=[hash("missing")]; break;
      case "D10": run.pin_id=hash("changed"); break;
      case "D11": run.runtime_digest=hash("other"); break;
      case "D12": job.ordinal=2; job.attempt_id="later-failed"; break;
      default: assert.fail();
    }
    assert.throws(()=>verifyReceipt(s,job,candidate),expect);
  }
  assert.equal(a.starts,scenario.additional_starts);
  if (process.env.CAIRN_TEST_REPORT==="1") console.log(JSON.stringify({
    gate:"E04",id:scenario.id,stage:scenario.stage,denied:scenario.expected_code,
    extra_starts:a.starts}));
  a.end("aborted",a.s.turn);
});

for (const cap of [512,2048,3160]) for (const lang of ["en","zh"]) {
  for (let mask=0;mask<4;mask++) test("E05 prefix "+[cap,lang,mask].join("-"),()=>{
    const rules=[{body:lang==="zh" ? "退款限制不可取消":"Keep refund limit"}];
    const minimum=mask&1 ? [{key:"limits"}]:[];
    const more=mask&2 ? [{id:"other"}]:[];
    const data={rules,minimum,more,fill:""};
    data.fill="x".repeat(cap-Buffer.byteLength(JSON.stringify(data)));
    const text=render({...memory,...data,[view]:data},cap);
    assert.equal(Buffer.byteLength(text),cap+[230,338,316,424][mask]);
    const p=plan();
    for (let i=0;i<6;i++) p.items.push({...p.items[1],key:"k"+i,subject:"x".repeat(96)});
    const full=present(p,text), change=present(p,"",true);
    assert.ok(Buffer.byteLength(full.text)<=4096 && Buffer.byteLength(change.text)<=256);
    assert.ok(full.text.includes(rules[0].body) && full.text.includes(JSON.stringify(minimum)));
    for (const v of [full,change]) {
      assert.equal(v.omitted+v.grants.size,8);
      assert.deepEqual(v.text.match(/V[1-8]-[0-9a-f]{16}/g),[...v.grants.keys()]);
    }
    const item=full.grants.values().next().value;
    const result=visible(p,first,item,success({plan:p,key:"ephemeral",tag:"tag"},
      {group_id:"batch",ordinal:1,attempt_id:"example"}));
    assert.ok(Buffer.byteLength(JSON.stringify(result))<=2048 && Buffer.byteLength(result.result)<=2048);
    assert.equal(flashOptions({preset:"flash",assessment:"assist",verificationPolicy:"/approved"}).memoryBytes,3160);
    if (process.env.CAIRN_TEST_REPORT==="1") console.log(JSON.stringify({
      gate:"E05",cap,lang,mask,first:Buffer.byteLength(full.text),
      change:Buffer.byteLength(change.text),result:Buffer.byteLength(JSON.stringify(result)),
      grants:full.grants.size,omitted:full.omitted}));
  });
}


const orders = ["coalesced","queued","late","cancel_queue","disposed","writers",
  "new_step","late_end","external","drift_after_seal"];
const tick=()=>new Promise(resolve=>setImmediate(resolve));

for (const sequence of orders) for (let iteration=1;iteration<=5;iteration++) {
  test("E12 "+sequence+" "+iteration,async()=>{
    const a=await fixtureHost();
    const [first,second]=a.refs;
    const s=a.s;
    const wait=Promise.withResolvers();
    let normal=false;
    switch (sequence) {
      case "coalesced": {
        const [left,right]=await Promise.all([a.call(first),a.call(first)]);
        assert.deepEqual(left.content,right.content);
        assert.equal(a.starts,1);
        await a.call(first);
        assert.equal(a.starts,1);
        await a.call(second);
        normal=true;
        break;
      }
      case "queued": {
        a.wait=async()=>{ await tick(); };
        await Promise.all([a.call(first),a.call(second)]);
        assert.equal(a.starts,2);
        normal=true;
        break;
      }
      case "late":
      case "cancel_queue":
      case "disposed": {
        a.wait=()=>wait.promise;
        const pending=[assert.rejects(a.call(first),/CHECK_INCOMPLETE|UNBOUND_REF/)];
        if (sequence==="cancel_queue") pending.push(assert.rejects(a.call(second),/UNBOUND_REF/));
        await tick();
        assert.equal(a.active,1);
        if (sequence==="disposed") a.ctx["agent/disposed"]({agent:a.agent});
        else pending.push(a.write(async()=>assert.equal(a.active,0)));
        wait.resolve();
        await Promise.all(pending);
        assert.equal(a.starts,1);
        assert.equal(s.results.size,0);
        break;
      }
      case "writers": {
        const one=a.write(async()=>wait.promise);
        await a.write();
        assert.equal(s.writes,1);
        await assert.rejects(a.call(first),/UNBOUND_REF/);
        wait.resolve();
        await one;
        const [replacement]=await a.refresh();
        assert.notEqual(replacement,first);
        await assert.rejects(a.call(first),/UNBOUND_REF/);
        assert.equal(a.starts,0);
        break;
      }
      case "new_step": {
        await a.call(first);
        await a.call(second);
        await a.stop();
        assert.equal(s.draft.disposition,"CHECKED");
        await a.refresh();
        assert.equal(s.draft,undefined);
        await a.call(first);
        assert.equal(a.starts,2);
        a.end("aborted");
        break;
      }
      case "late_end": {
        await a.call(first);
        await a.start(2);
        a.end("completed",1);
        assert.equal(a.s.closed,false);
        await assert.rejects(a.call(first),/UNBOUND_REF/);
        assert.equal(a.s.starts,0);
        a.end("error",2);
        break;
      }
      case "external": {
        await a.call(first);
        a.plan=plan("c".repeat(64));
        const [newFirst]=await a.refresh();
        assert.equal(a.revoked,true);
        await assert.rejects(a.call(first),/UNBOUND_REF/);
        assert.equal(s.results.size,0);
        await a.call(newFirst);
        assert.equal(a.starts,2);
        await assert.rejects(a.call([...s.grants.keys()][1]),/BUDGET_EXHAUSTED/);
        break;
      }
      case "drift_after_seal":
        await a.call(first);
        await a.call(second);
        await a.stop();
        a.valid=false;
        a.end();
        break;
    }
    await a.stop();
    a.end();
    a.end();
    assert.equal(a.active,0);
    assert.equal(s.grants.size+s.inflight.size+s.pending.size+s.results.size,0);
    assert.ok(s.closed && !s.key.some(Boolean));
    const finals=a.rows.filter(r=>r.event==="terminal");
    assert.equal(finals.length,sequence==="late_end" ? 2 : 1);
    assert.equal(finals.at(-1).disposition==="CHECKED",normal);
    if (process.env.CAIRN_TEST_REPORT==="1") console.log(JSON.stringify({
      gate:"E12",sequence,iteration,starts:a.starts,terminal:finals.length,
      disposition:finals.at(-1).disposition,active:a.active,grants:s.grants.size}));
  });
}

test("E09 only a bounded previous summary can accompany revalidation",async()=>{
  const a=await fixtureHost();
  const basis={boundary:D,code:D,items:{},files:{}};
  a.plan.basis=basis;
  const [old]=a.refs;
  await a.call(old);
  await a.write();
  a.plan=plan(hash("new source"));
  a.plan.impact={kind:"DIFF",actions:{must:"RECHECK",fixture:"REBIND"},changed_files:1,fresh:["must","fixture"]};
  await a.refresh();
  assert.deepEqual(a.lastPlanInput.prior,basis);
  assert.equal(a.s.results.size,0);
  await assert.rejects(a.call(old),/UNBOUND_REF/);
  const impact=a.rows.find(r=>r.event==="impact");
  assert.equal(impact.counts.REBIND,1);
  assert.equal(impact.counts.RECHECK,1);
  assert.equal(impact.fresh,2);
  assert.ok(!JSON.stringify(impact).includes("fixture"));
  a.s.plan.basis={...basis,extra:"x".repeat(128*1024)};
  await a.refresh();
  assert.equal(a.lastPlanInput.prior,undefined);
  a.end();
});

test("E09 extra explanations never displace an existing grant or exceed the refresh budget",()=>{
  for (const n of [4,35,64,92,116]) {
    const p=plan();
    p.items.unshift({key:"guard",subject:"x".repeat(n),assessment:{status:"CONTRADICTED"},goal:"has function"});
    const before=present(p,"",true);
    p.impact={kind:"DIFF",actions:{guard:"RECHECK"}};
    const after=present(p,"",true);
    assert.equal(after.grants.size,before.grants.size);
    assert.equal(after.omitted,before.omitted);
    assert.ok(Buffer.byteLength(after.text)<=256);
    if (n===4) {
      const single=present({...p,items:[p.items[0]],groups:[]},"",true);
      assert.match(single.text,/source changed/);
    }
  }
});

test("the default limit measures real changes and reports budget exhaustion",async()=>{
  const a=await fixtureHost();
  for (let i=0;i<4;i++) {
    await a.write();
    a.plan=plan(hash("edit "+i));
    await a.refresh();
  }
  await a.write();
  a.plan=plan(hash("one too many"));
  await assert.rejects(a.refresh(),/BUDGET_EXHAUSTED/);
  assert.equal(a.rows.at(-2).reason,"BUDGET_EXHAUSTED");
  assert.equal(a.rows.at(-2).changes,4);
  assert.equal(a.s.grants.size,0);
  assert.equal(a.rows.at(-1).disposition,"UNCONFIRMED");
});

test("100 shell reads freeze authority, then reuse the same delivered proof without history growth",async()=>{
  const a=await fixtureHost();
  const [ref,second]=a.refs;
  await a.stream([await a.call(ref)]);
  for (let i=0;i<100;i++) {
    await a.shell();
    assert.equal(a.paused,true);
    await assert.rejects(a.call(ref),/UNBOUND_REF/);
    a.cite(ref+"@1");
    assert.equal(a.rows.at(-1).valid,false);
    assert.deepEqual(await a.refresh(),a.refs);
    assert.equal(a.paused,false);
  }
  assert.equal(a.s.changes,0);
  assert.equal(a.rows.filter(row=>row.event==="resumed").length,100);
  assert.equal(a.messages.length,1);
  a.cite(ref+"@1");
  assert.equal(a.rows.at(-1).valid,true);
  await a.call(ref);
  await a.call(second);
  assert.equal(a.starts,2);
  await a.stop();
  a.end();
  assert.equal(a.rows.at(-1).disposition,"CHECKED");
});

test("the actual pin overrides a read-looking shell command; no-op edits still revoke",async()=>{
  const a=await fixtureHost();
  await a.stream([await a.call(a.refs[0])]);
  await a.shell();
  a.plan=plan(hash("unexpected"));
  const [next]=await a.refresh();
  assert.equal(a.s.changes,1);
  assert.equal(a.s.results.size+a.s.delivered.size,0);
  assert.notEqual(next,a.refs[0]);
  assert.equal(a.revoked,true);
  await a.write();
  await a.shell();
  assert.notEqual((await a.refresh())[0],next);
  assert.equal(a.s.changes,1);
  a.end("aborted");
});

test("a tool racing refresh or an actual identity change cannot restore authority",async()=>{
  for (const kind of ["overlap","policy","plan","pin"]) {
    const a=await fixtureHost();
    await a.shell();
    a.plan=plan();
    if (kind==="overlap") a.onPlan=()=>a.shell();
    if (kind==="policy") a.valid=false;
    if (kind==="plan") a.plan.plan_id=hash("other");
    if (kind==="pin") a.plan.pin.code_fingerprint=hash("other");
    await assert.rejects(a.refresh(),/VIEW_DRIFT/);
    assert.equal(a.s.grants.size,0);
    assert.equal(a.rows.at(-1).disposition,"UNCONFIRMED");
  }
});

test("approved long turns increase only the change budget",async()=>{
  const opt={...config,preset:"flash",verificationPolicy:"/approved"};
  for (const maxChanges of [-1,0,0.5,null,65,"10",Infinity]) {
    assert.throws(()=>flashOptions({...opt,maxChanges}),/maxChanges/);
  }
  assert.throws(()=>flashOptions({...opt,assessment:"shadow",maxChanges:8}),/maxChanges/);
  const a=await fixtureHost(flashOptions({...opt,maxChanges:16}));
  for (let i=1;i<=16;i++) {
    await a.write();
    a.plan=plan(hash("change "+i));
    await a.refresh();
  }
  assert.equal(a.s.changes,16);
  assert.equal(a.s.remaining.tests,30000);
  a.end("aborted");
});

test("a later unmanaged failure displaces successful session evidence",async()=>{
  const a=await fixtureHost();
  await a.call(a.refs[0]);
  await a.write();
  a.ctx["tools/result"]({agent:a.agent,name:"bash",arguments:{command:"python -m pytest tests"}},
    {value:{exitCode:1}});
  const [renewed]=await a.refresh();
  assert.equal(a.s.results.size,0);
  await a.call(renewed);
  assert.equal(a.starts,2);
  a.end("aborted");
});

for (const scenario of ["missing","different_output","different_call","retracted","compaction_only"]) {
  for (let index=0;index<4;index++) test("E15 "+scenario+" "+index,async()=>{
    const a=await fixtureHost();
    const [first,second]=a.refs;
    const send=await a.call(first);
    const gap=await a.call(second);
    await a.stream([send,gap],"compaction");
    await a.stream([send,send]);
    a.cite(first+"@1");
    if (scenario==="different_output") await a.stream([{...gap,content:send.content}]);
    if (scenario==="different_call") await a.stream([{...gap,toolCallId:"wrong"}]);
    if (scenario==="retracted") {
      await a.stream([gap]);
      await a.write();
    }
    a.cite(second+"@2");
    assert.deepEqual(a.rows.filter(r=>r.event==="cited").map(r=>r.valid),[true,false]);
    const requests=a.rows.filter(r=>r.event==="request");
    const usages=a.rows.filter(r=>r.event==="usage");
    assert.deepEqual(requests.map(r=>r.request),usages.map(r=>r.request));
    assert.equal(usages.filter(r=>r.kind==="compaction").length,1);
    assert.equal(usages.reduce((sum,r)=>sum+r.tokens.outputTokens,0),2*requests.length);
    assert.deepEqual(a.rows.filter(r=>r.event==="delivered" && r.slot===1).map(r=>r.request),[3]);
    a.end("aborted");
  });
}
