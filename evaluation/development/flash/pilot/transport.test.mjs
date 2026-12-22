import assert from "node:assert/strict";
import {mkdtempSync,readFileSync,rmSync,writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import test from "node:test";
import {inspect,parseUsage} from "./transport.mjs";

const wire="https://api.deepseek.com/anthropic/v1/messages";
const spec={tools:["read"],taskStart:"example"};
const data={model:"deepseek-flash",stream:true,thinking:{type:"disabled"},max_tokens:2048,
  tools:[{name:"read"}],messages:[{role:"user",content:[{type:"text",text:"Cairn project recall. example"}]}]};
const body=JSON.stringify(data);
const frames=[
  {type:"message_start",message:{model:"deepseek-flash",usage:{input_tokens:80,cache_read_input_tokens:300,output_tokens:0}}},
  {type:"message_delta",usage:{input_tokens:82,output_tokens:7},delta:{stop_reason:"end_turn"}},
  {type:"message_stop"},
];
const sse=(f=frames)=>f.map(row=>"data: "+JSON.stringify(row)+"\n\n").join("");

test("observe cumulative final usage once, reject a truncated or unexpected stream",()=>{
  const r=parseUsage(sse());
  assert.deepEqual(r.usage,{input_tokens:82,cache_read_input_tokens:300,output_tokens:7});
  for (const invalid of [frames.slice(1),frames.slice(0,2),[frames[0],frames[2]],
      [...frames,...frames],[frames[0],{type:"error"},...frames.slice(1)]]) {
    assert.throws(()=>parseUsage(sse(invalid)));
  }
  assert.throws(()=>parseUsage(sse().replace("deepseek-flash","other")));
  assert.throws(()=>parseUsage(sse().replace('"output_tokens":7','"output_tokens":3000')));
  assert.throws(()=>parseUsage(sse().replace('"input_tokens":82','"input_tokens":5')));
  const cached=sse().replace(/"input_tokens":8[02]/g,'"input_tokens":0');
  assert.equal(parseUsage(cached).usage.cache_read_input_tokens,300);
  assert.throws(()=>parseUsage(cached.replace('"cache_read_input_tokens":300','"cache_read_input_tokens":0')));
});

test("deny unexpected destinations, tools, model settings and non-synthetic context",()=>{
  assert.ok(inspect(body,spec,"main",1).recall);
  for (const change of [{thinking:{type:"enabled"}},{model:"other"},{stream:false},
    {max_tokens:2049},{tools:[{name:"bash"}]},{messages:[]},{metadata:{user_id:"unexpected"}},
    {dsh_session_log:{}},{dsh_plugin_packages:{}},
    {messages:[...data.messages,{role:"assistant",content:[{type:"tool_use",name:"shell"}]}]},
    {messages:[...data.messages,{role:"user",content:[{type:"tool_result",content:[{type:"image"}]}]}]},
    {system:"/home/example/work"},{system:"postgresql://example/db"}]) {
    assert.throws(()=>inspect(JSON.stringify({...data,...change}),spec,"main",1));
  }
  assert.throws(()=>inspect(body,spec,"compaction",2));
});

test("a closed or exhausted reservation cannot authorize one more fetch",async t=>{
  const dir=mkdtempSync(join(tmpdir(),"pilot-stub-"));
  const original=globalThis.fetch;
  const old=process.env.CAIRN_SYNTHETIC_SPEC, binding=process.env.DEEPSEEK_API_KEY;
  t.after(()=>{
    globalThis.fetch=original;
    if (old===undefined) delete process.env.CAIRN_SYNTHETIC_SPEC;
    else process.env.CAIRN_SYNTHETIC_SPEC=old;
    if (binding!==undefined) process.env.DEEPSEEK_API_KEY=binding;
    delete globalThis[Symbol.for("cairn.synthetic.measurement")];
    rmSync(dir,{recursive:true,force:true});
  });
  delete process.env.DEEPSEEK_API_KEY;
  const events=join(dir,"observed"),lease=join(dir,"lease");
  const config=join(dir,"settings");
  process.env.CAIRN_SYNTHETIC_SPEC=config;
  writeFileSync(config,JSON.stringify({...spec,transport:"official",slot:"P01-G",events,lease}));
  const options={method:"POST",redirect:"error",body,headers:{
    "anthropic-version":"2023-06-01","x-api-key":"synthetic-test","x-deepseek-harness-user-id":"hidden",
  }};
  let calls=0;
  for (const reason of ["closed","expired","route","exhausted"]) {
    globalThis.fetch=async (url,opts)=>{
      assert.equal(url,wire);
      assert.equal(opts.headers.get("x-deepseek-harness-user-id"),null);
      calls++;
      return new Response(sse(),{headers:{"Content-Type":"text/event-stream"}});
    };
    const state={slot:"P01-G",open:reason!=="closed",held:6291456000,deadline:Date.now()+(reason==="expired"?-1:10000)};
    writeFileSync(lease,JSON.stringify(state));
    await import("./transport.mjs?scenario="+reason);
    const ctl=globalThis[Symbol.for("cairn.synthetic.measurement")];
    if (reason==="exhausted") {
      for (let i=0;i<8;i++) {
        ctl.admit("main");
        const res=await globalThis.fetch(wire,options);
        assert.equal(res.status,200);
      }
    }
    ctl.admit("main");
    await assert.rejects(globalThis.fetch(reason==="route"?wire+"/other":wire,options));
    assert.equal(calls,reason==="exhausted"?8:0);
  }
  const evidence=readFileSync(events,"utf8");
  assert.equal(evidence.includes("synthetic-test"),false);
  assert.equal(evidence.includes("hidden"),false);
});
