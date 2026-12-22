import assert from "node:assert/strict";
import {mkdtempSync,readFileSync,rmSync,writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import test from "node:test";
import {bound,peak,ENDPOINT} from "./metered.mjs";

const cap=786432000, limit=10_000_000_000, slot="M21-G-retry";
const minimum={slot,previous_nusd:limit-cap,held:cap,open:true,deadline:Date.now()+20000};
const data={model:"deepseek-flash",stream:true,thinking:{type:"disabled"},max_tokens:2048,
  tools:[{name:"read"}],messages:[{role:"user",content:[{type:"text",text:"Cairn project recall. example"}]}]};
const options={method:"POST",redirect:"error",body:JSON.stringify(data),headers:{
  "anthropic-version":"2023-06-01","x-api-key":"synthetic-test","x-deepseek-harness-user-id":"hidden",
}};
const frames=[
  {type:"message_start",message:{model:"deepseek-flash",usage:{input_tokens:80,cache_read_input_tokens:300,output_tokens:0}}},
  {type:"message_delta",usage:{input_tokens:82,output_tokens:7},delta:{stop_reason:"end_turn"}},
  {type:"message_stop"},
];

test("closed, stale, over-budget or inconsistent observations fail closed",()=>{
  assert.equal(bound(minimum,slot,0),limit);
  for (const change of [{open:false},{deadline:0},{previous_nusd:limit-cap+1},{held:1},{slot:"other"}]) {
    assert.throws(()=>bound({...minimum,...change},slot,0));
  }
  assert.throws(()=>bound(minimum,slot,1));
  for (const invalid of [{},{output_tokens:4096},{cache_read_input_tokens:-5},{extra:0}]) {
    const input=Object.keys(invalid).length ? {input_tokens:2,output_tokens:1,...invalid} : invalid;
    assert.throws(()=>peak(input));
  }
  assert.equal(peak({input_tokens:82,output_tokens:7,cache_read_input_tokens:300}),34800);
});

test("one affordable call is reserved before dispatch, the next cannot leave",async t=>{
  const dir=mkdtempSync(join(tmpdir(),"meter-stub-"));
  const original=globalThis.fetch, before=process.env.CAIRN_REQUEST_SPEC;
  const key=process.env.DEEPSEEK_API_KEY;
  t.after(()=>{
    globalThis.fetch=original;
    if (before===undefined) delete process.env.CAIRN_REQUEST_SPEC;
    else process.env.CAIRN_REQUEST_SPEC=before;
    if (key!==undefined) process.env.DEEPSEEK_API_KEY=key;
    delete globalThis[Symbol.for("cairn.synthetic.measurement")];
    rmSync(dir,{recursive:true,force:true});
  });
  delete process.env.DEEPSEEK_API_KEY;
  const events=join(dir,"events"),lease=join(dir,"lease"),meter=join(dir,"meter");
  const spec={slot,tools:["read"],taskStart:"example",transport:"official",events,lease,meter,synthetic:false};
  const config=join(dir,"settings");
  process.env.CAIRN_REQUEST_SPEC=config;
  writeFileSync(config,JSON.stringify(spec));
  writeFileSync(lease,JSON.stringify(minimum));
  let calls=0;
  globalThis.fetch=async (url,opts)=>{
    assert.equal(url,ENDPOINT);
    assert.equal(opts.headers.get("x-deepseek-harness-user-id"),null);
    assert.deepEqual(JSON.parse(readFileSync(meter)),{n:1,reserve:cap,ceiling:limit});
    calls++;
    const body=frames.map(r=>"data: "+JSON.stringify(r)+"\n\n").join("");
    return new Response(body,{headers:{"Content-Type":"text/event-stream"}});
  };
  await import("./metered.mjs?mock");
  const {admit}=globalThis[Symbol.for("cairn.synthetic.measurement")];
  admit("main");
  await globalThis.fetch(ENDPOINT,options);
  admit("main");
  await assert.rejects(globalThis.fetch(ENDPOINT,options));
  assert.equal(calls,1);
  assert.deepEqual(readFileSync(meter,"utf8").trim().split("\n").map(JSON.parse),
    [{n:1,reserve:cap,ceiling:limit},{n:1,charge:34800}]);
  assert.equal(JSON.parse(readFileSync(events,"utf8").trim().split("\n").at(-1)).reason,"budget");
});
