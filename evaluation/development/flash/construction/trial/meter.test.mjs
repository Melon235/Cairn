/** Transport refusals and reservation order. No network, credentials or profile. */
import assert from "node:assert/strict";
import {mkdtempSync,readFileSync,rmSync,writeFileSync,existsSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import test from "node:test";
import {inspectTrial,inQuota} from "./meter.mjs";
import {ENDPOINT} from "../../multifile/metered.mjs";

const model="deepseek-flash", prompt="Synthetic ticket", contract="a".repeat(64);
const tools=["read","write","edit","catalog","run_checks"];
const N={arm:"N",prompt,tools}, G={arm:"G",prompt,tools:[...tools,"cairn_read"]};
const B={...G,arm:"B",tools:[...G.tools,"cairn_verify"]};
const body=(spec,extra={})=>JSON.stringify({
  model,stream:true,max_tokens:2048,thinking:{type:"disabled"},
  messages:[{role:"user",content:[{type:"text",text:prompt},
    ...(spec.arm==="N"?[]:[{type:"text",text:"Cairn project recall. app/service/domain.py"}])]}],
  tools:spec.tools.map(name=>({name})),...extra
});
const opts={method:"POST",redirect:"error",body:body(N),headers:{
  "anthropic-version":"2023-06-01","x-api-key":"synthetic-unit-test","x-host":"drop"
}};
const frames=[
  {type:"message_start",message:{model,usage:{input_tokens:100,output_tokens:0}}},
  {type:"message_delta",usage:{output_tokens:20},delta:{stop_reason:"end_turn"}},
  {type:"message_stop"},
].map(value=>"data: "+JSON.stringify(value)+"\n\n").join("");

test("distinct treatment, provider, privacy, message and quota gates",()=>{
  assert.equal(inspectTrial(body(N),N,1).recall,0);
  for (const s of [G,B]) assert.deepEqual(inspectTrial(body(s),s,1).visible,["app/service/domain.py"]);
  assert.throws(()=>inspectTrial(body(N),G,1));
  assert.throws(()=>inspectTrial(body(B),N,1));
  assert.throws(()=>inspectTrial(body(G),{...G,prompt:"future"},1));
  for (const extra of [{model:"other"},{max_tokens:2049},{tools:[{name:"bash"}]},
      {system:"/home/private"},{system:"postgresql://some-host"},{system:"/mnt/private"},
      {dsh_plugin_packages:[]},{dsh_session_log:[]},{thinking:{type:"enabled"}}])
    assert.throws(()=>inspectTrial(body(B,extra),B,1));
  assert.ok(inQuota(23,22528));
  assert.ok(!inQuota(24,0) && !inQuota(15,22529));
});

const cap=786432000,limit=10_000_000_000;
for (const action of ["last","unanswered","redirect","over","foreign","fail","key"]) {
  test("sealed fetch "+action,async t=>{
    const dir=mkdtempSync(join(tmpdir(),"yard-meter-"));
    const original=globalThis.fetch;
    const specFile=join(dir,"settings");
    const spec={...N,meter:join(dir,"meter"),events:join(dir,"events"),lease:join(dir,"lease"),
                contract,frozen:contract,synthetic:false,slot:"test",transport:"official",port:null};
    writeFileSync(specFile,JSON.stringify(spec));
    writeFileSync(spec.lease,JSON.stringify({contract,transport:spec.transport,open:true,slot:spec.slot,
      held:cap,previous_nusd:limit-cap+Number(action==="over"),deadline:Date.now()+30000}));
    process.env.YARD_SPEC=specFile;
    let calls=0;
    t.after(()=>{
      globalThis.fetch=original;
      delete process.env.YARD_SPEC;
      delete globalThis[Symbol.for("yard.measurement")];
      rmSync(dir,{recursive:true,force:true});
    });
    globalThis.fetch=async (url,options)=>{
      calls++;
      assert.equal(url,ENDPOINT);
      assert.equal(options.headers.get("x-host"),null);
      assert.deepEqual(JSON.parse(readFileSync(spec.meter)),{n:1,reserve:cap,ceiling:limit});
      if (action==="unanswered") throw new Error("closed");
      return new Response(frames,{status:action==="fail"?503:200,headers:{"content-type":"text/event-stream"}});
    };
    await import("./meter.mjs?test="+action);
    const ctrl=globalThis[Symbol.for("yard.measurement")];
    ctrl.admit("main");
    if (action==="last") {
      const result=await globalThis.fetch(ENDPOINT,opts);
      assert.equal(await result.text(),frames);
      assert.equal(JSON.parse(readFileSync(spec.meter,"utf8").trim().split("\n")[1]).charge,54000);
      ctrl.admit("main");
      await assert.rejects(globalThis.fetch(ENDPOINT,opts));
      assert.equal(calls,1);
      return;
    }
    const input=action==="redirect"?{...opts,redirect:"follow"}:
      action==="key"?{...opts,headers:{...opts.headers,"x-api-key":"synthetic-loopback-only"}}:opts;
    await assert.rejects(globalThis.fetch(action==="foreign"?"https://example.invalid":ENDPOINT,input));
    const sent=["unanswered","fail"].includes(action);
    assert.equal(calls,Number(sent));
    assert.equal(existsSync(spec.meter),sent);
    if (sent) {
      const e=readFileSync(spec.events,"utf8").trim().split("\n").map(JSON.parse);
      assert.deepEqual(e.map(x=>x.type),["request","unsettled","halt"]);
      assert.equal(e[1].status,action==="fail"?503:0);
    }
    assert.throws(()=>ctrl.admit("main"));
  });
}
