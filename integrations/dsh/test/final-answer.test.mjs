import test from "node:test";
import assert from "node:assert/strict";
import {hash,present} from "../assessment-view.mjs";
import {reviewAnswer} from "../turn-ledger.mjs";
import {bindAnswer, finalStream, parseAnswer, receiveRead, rememberRead,
  verifyCitations} from "../final-answer.mjs";

const entry="pkg/api.py", grant="V1-0123456789abcdef", cite="[C:"+grant+"@1]";
const body=JSON.stringify({entry,answer:"YES",cite:""});
const content=text=>[{type:"text",text}];
function state() {
  const file_sha256=hash("def check():\n    return True\n");
  const source={key:"source",predicate:"defines_symbol",locations:[{path:entry,file_sha256}]};
  const check={key:"gate",predicate:"test_cases_pass",minimum_keys:["public"],group:"g"};
  const value={status:"VERIFIED",freshness:"CURRENT",coverage:{complete:true},evidence:["A"]};
  const a={outcome:"OBSERVED",ordinal:1,plan_id:"plan",pin_id:"view"};
  return {
    epoch:2,agent:{},requests:3,reads:new Map(),entrySeen:true,exposed:true,stopping:true,
    signal:new AbortController().signal,inflight:new Map(),
    plan:{items:[source,check],plan_id:"plan",pin_id:"view",pin:{code_fingerprint:"after"},
      final_answer:{entry_key:"source",scope:"checks",citation:"required",entry}},
    grants:new Map([[grant,check]]),delivered:new Map([[grant+"@1",{slot:2,attempt:1}]]),
    results:new Map([["g",{receipt:{attempt:a},artifact:"A",assessments:{gate:value}}]]),
    draft:{disposition:"CHECKED",pin_id:"view",omissions:[],conflicts:[],
      assessments:{source:{...value},gate:{...value}},minimum:[{key:"public",execution:"FULFILLED"}]}
  };
}

test("only one bounded JSON answer, including escaped aliases and fenced text",()=>{
  const parsed={entry,answer:"YES",cite:""};
  assert.deepEqual(parseAnswer(body),parsed);
  assert.deepEqual(parseAnswer('~~~json\n'+body+'\n~~~'),undefined);
  const fence=String.fromCharCode(96).repeat(3);
  assert.deepEqual(parseAnswer(fence+"json\n"+body+"\n"+fence),parsed);
  assert.deepEqual(parseAnswer(JSON.stringify({entry,answer:"YES"})),parsed);
  for (const value of [null,body+body,"Sure\n"+body,body+" ".repeat(4100),
      '{"entr\\u0079":"x",'+body.slice(1), '{"cite":null,'+body.slice(1),
      '{"answer":true,"entry":"x"}','{"entry":"\\n","answer":"YES"}',
      '{"entry":"x","answer":"YES","more":{}}','{"entry":"x","answer":"YES","__proto__":"x"}',
      JSON.stringify({...parsed,cite:"用".repeat(86)})]) assert.equal(parseAnswer(value),undefined);
});

test("only complete, delivered, current entry reads count",()=>{
  const s=state();
  s.entrySeen=false;
  const cmd={agent:s.agent,callId:"call",arguments:{file_path:entry}};
  const full=content("1: def check():\n2:     return True");
  const message={toolCallId:"call",content:full};
  rememberRead(s,cmd,{content:content("1: def check():")});
  rememberRead(s,{...cmd,parent:{}},{content:full});
  rememberRead(s,cmd,{content:full,isError:true});
  assert.equal(s.reads.size,0);
  rememberRead(s,cmd,{content:full});
  receiveRead(s,{...message,content:content("clipped")});
  assert.equal(s.entrySeen,false);
  receiveRead(s,message);
  s.plan.final_answer.scope="definition";
  assert.equal(JSON.parse(bindAnswer(s,body).text).cite,entry+"#L1-L2");
  s.epoch++;
  assert.equal(bindAnswer(s,body).review.reason,"NO_CURRENT_PROOF");
});

test("M29: the main request must receive every required numbered source in this view",()=>{
  const s=state();
  s.plan.final_answer.read_keys=["left","right"];
  s.entrySeen=false;
  const fact=s.draft.assessments.source;
  for (const key of ["left","right"]) {
    s.draft.assessments[key]={...fact};
    // Identical contents cannot stand in for a different approved path.
    s.plan.items.push({key,predicate:"defines_symbol",
      locations:[{path:"pkg/"+key+".py",file_sha256:hash("def f():\n    return 1\n")}]});
  }
  const receive=(id,output)=>receiveRead(s,{toolCallId:id,content:content(output)});
  const read=(id,path,output)=>{
    const cmd={agent:s.agent,callId:id,arguments:{file_path:path}};
    rememberRead(s,cmd,{content:content(output)});
  };
  const full="1: def f():\n2:     return 1";
  read("outside","pkg/other.py",full);
  assert.equal(s.reads.size,0);
  read("l","pkg/left.py",full);
  receive("l",full);
  assert.equal(s.entrySeen,false);
  const source="1: def check():\n2:     return True";
  read("e",entry,source);
  receive("e",source);
  const missing=()=>bindAnswer(s,body).review;
  read("partial","pkg/right.py","1: def f():");
  receive("partial","1: def f():");
  assert.deepEqual(missing(),{status:"REJECTED",reason:"REQUIRED_READ",missing_reads:[3]});
  read("r","pkg/right.py",full);
  assert.deepEqual(missing().missing_reads,[3]);
  receive("r",full+" clipped");
  assert.deepEqual(missing().missing_reads,[3]);
  receive("r",full);
  assert.equal(bindAnswer(s,body).review.action,"BOUND");
  s.draft.assessments.left.freshness="STALE";
  assert.deepEqual(missing().missing_reads,[2]);
  s.draft.assessments.left.freshness="CURRENT";
  s.plan.items.at(-1).locations[0].file_sha256=hash("changed");
  assert.deepEqual(missing().missing_reads,[3]);
  s.epoch++;
  assert.deepEqual(missing().missing_reads,[1,2,3]);
});

test("entry reminders and required-read hints never displace the check grant",()=>{
  const s=state(), p=s.plan;
  Object.assign(p,{groups:["g"],conflicts:[],omissions:[]});
  for (const item of p.items) {
    Object.assign(item,{subject:item.key,goal:"test",assessment:{status:"VERIFIED"}});
  }
  const plain=present(p,"");
  assert.ok(plain.text.includes('Final entry="pkg/api.py".'));
  p.final_answer.read_keys=Array.from({length:6},(_,i)=>"helper"+i);
  for (const key of p.final_answer.read_keys) {
    p.items.push({...p.items[0],key,subject:key.repeat(10)});
  }
  for (const delta of [false,true]) {
    const view=present(p,delta ? "" : "a".repeat(3584),delta);
    assert.equal(view.grants.size,1);
    assert.match(view.text,/all 7 files fully/);
    assert.ok(view.text.includes('Final entry="pkg/api.py".'));
    if (delta) assert.match(view.text,/Proof due.*cairn_verify/);
    assert.ok(Buffer.byteLength(view.text)<=(delta ? 256 : 4096));
  }
  // A legal 96-byte minimum key must fit even in a refresh.
  p.items[1].subject="x".repeat(96);
  const longest=present(p,"",true);
  assert.equal(longest.grants.size,1);
  assert.ok(longest.text.includes(p.items[1].subject));
  assert.ok(Buffer.byteLength(longest.text)<=256);
  p.final_answer.entry='pkg/x"wrong.py';
  assert.ok(!present(p,"").text.includes("Final entry="));
});

test("the last live view must still match before a structured answer leaves the host", async()=>{
  const api={ensure:async()=>process.cwd()};
  for (const change of ["none","pin","plan","cancel","late_write","revoked","failed","edit"]) {
    const s=state();
    s.cwd=process.cwd();
    s.barrier=0;
    const ctl=new AbortController();
    s.signal=ctl.signal;
    s.bridge={check(){},async send(_s,op){
      assert.equal(op,"plan");
      const plan={...s.plan};
      if (change==="pin") plan.pin_id="changed";
      if (change==="plan") plan.plan_id="changed";
      if (change==="cancel") ctl.abort();
      if (change==="late_write") ++s.barrier;
      if (change==="revoked") s.results.clear();
      if (change==="failed") throw new Error("private diagnostic");
      if (change==="edit") ++s.epoch;
      return plan;
    }};
    const result=await reviewAnswer(s,body,api);
    if (change==="none") assert.equal(JSON.parse(result.text).cite,cite);
    else {
      assert.equal(result.review.status,"REJECTED");
      assert.doesNotMatch(result.text,/YES|private diagnostic/);
    }
  }
});

test("P10: a common runner or a stale receipt cannot satisfy a signed claim",()=>{
  for (const ref of ["[R:checked]",cite.replace("@1","@2"),"pkg/api.py#L2"]) {
    const raw=JSON.stringify({entry,answer:"YES",cite:ref});
    assert.equal(bindAnswer(state(),raw).review.reason,"CITATION");
  }
  const s=state();
  assert.deepEqual(JSON.parse(bindAnswer(s,body).text),{entry,answer:"YES",cite});
  assert.equal(bindAnswer(s,JSON.stringify({entry,answer:"YES",cite})).review.action,"UNCHANGED");
  s.plan.final_answer.scope="repair";
  s.edited=true;
  s.initialSnapshot="after";
  assert.equal(bindAnswer(s,body).review.reason,"NO_CURRENT_PROOF");
});

test("P21/P24: explicitly empty citations are enforced, even for valid references",()=>{
  const s=state();
  s.plan.final_answer.citation="empty";
  for (const value of [cite,cite.replace("@1","@2")]) {
    const answer=bindAnswer(s,JSON.stringify({entry,answer:"YES",cite:value}));
    assert.equal(answer.review.action,"CLEARED");
    assert.equal(answer.text,body);
  }
  assert.equal(bindAnswer(s,body.replace("YES","NO")).review.reason,"CONCLUSION");
  s.delivered.clear();
  assert.equal(bindAnswer(s,body).review.reason,"NO_CURRENT_PROOF");
});

test("a sealed current receipt is mandatory even if the text matches",()=>{
  for (const override of [
    s=>s.draft.pin_id="prior",s=>s.draft.omissions.push("other"),s=>s.draft.conflicts.push({}),
    s=>s.draft.assessments.gate.evidence=["B"],s=>s.closed=true,s=>s.dirty=true,
    s=>s.draft.assessments.source.freshness="STALE",s=>s.draft.assessments.gate.coverage.complete=false,
    s=>s.draft.minimum[0].execution="FAILED",s=>s.exposed=false,s=>s.entrySeen=false,
    s=>s.grants.clear(),s=>s.results.clear(),s=>s.results.get("g").receipt.attempt.ordinal=2,
    s=>s.results.get("g").receipt.attempt.plan_id="different",s=>s.inflight.set("g",{}),
    s=>s.draft.minimum.push({}),s=>s.results.get("g").receipt.attempt.outcome="FAILED"
  ]) {
    const s=state();
    override(s);
    assert.equal(bindAnswer(s,body).review.status,"REJECTED");
  }
});

test("free text: citations are deduplicated; a malformed or revoked one invalidates the set",()=>{
  const s=state(),seen=[];
  assert.equal(verifyCitations(s,cite+" and "+cite,x=>seen.push(x)),true);
  assert.deepEqual(seen,[{at:3,valid:true,slot:2,attempt:1}]);
  assert.equal(verifyCitations(s,cite+" [C:V???",()=>{}),false);
  s.results.clear();
  assert.equal(verifyCitations(s,cite,()=>{}),false);
});

class Blocks {
  items=[];
  push(x) {if (x.type==="block-end") this.items.push(x.block);}
  blocks() {return this.items;}
}
const terminal=(kind="stop")=>({type:"finish",reason:{kind},replayState:"raw-draft"});
const usage={type:"usage",usage:{inputTokens:12,outputTokens:7}};
const raw={type:"block-end",block:{type:"text",text:"raw-draft"}};
async function stream(parts,finalize=()=>assert.fail()) {
  const output=[];
  for await (const chunk of finalStream(parts,Blocks,finalize)) output.push(chunk);
  return output;
}

test("terminal deltas and provider replay never release the unvalidated answer",async ()=>{
  const output=await stream([raw,usage,terminal()],text=>{
    assert.equal(text,"raw-draft");
    return "delivered";
  });
  assert.ok(!JSON.stringify(output).includes("raw-draft"));
  assert.deepEqual(output.at(-2),usage);
  assert.equal(output[1].text,"delivered");
  const calls=[{type:"block-end",block:{type:"tool-call"}},usage,terminal("tool-calls")];
  assert.deepEqual(await stream(calls),calls);
  assert.deepEqual(await stream([raw,usage,terminal("error")]),[usage,terminal("error")]);
  await assert.rejects(stream([raw]),/OUTPUT_INCOMPLETE/);
  await assert.rejects(stream([terminal(),raw,terminal()]),/OUTPUT_INCOMPLETE/);
  await assert.rejects(stream([{...raw,text:"x".repeat(1024*1024)}]),/OUTPUT_LIMIT/);
  await stream([raw,terminal("length")],text=>{assert.equal(text,"");return "rejected";});
});
