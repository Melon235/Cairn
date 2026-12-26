import assert from "node:assert/strict";
import test from "node:test";
import { assertLexical, flashProfile, guardStream, MODEL, PROVIDER, verifyEntries } from "../flash.mjs";
import { profile } from "../install.mjs";
import { fetchMemory } from "../index.mjs";

const main = {model: MODEL, provider: PROVIDER};
const compact = {...main,purpose:"compaction"};
const active = {preset:"flash",assessment:"off"};
const plugin = opts => profile("/bin/true", {...active,...opts}).at(-1).insert[0];
const rows = () => [...flashProfile().map(row => ({...row, name:"@deepseek-ai/dsh-" +
  (row.id === "llm-deepseek" ? "llm-deepseek-api-key" : row.id)})), plugin()];
const allowed = new Map(rows().map(x=>[x.id,x.name]));

test("omitting preset still pins provider, catalogue, compaction and every route guard",()=>{
  assert.deepEqual(profile("/cli"),profile("/cli",active));
  const installed=profile("/cli").at(-1).insert[0].config;
  assert.deepEqual([installed.preset,installed.assessment,installed.retrieval],["flash","off","lexical"]);
  for (const opt of [{preset:null},{preset:""},{retrieval:"auto"},{retrieval:"vector"},{atlasLocal:true}]) {
    assert.throws(()=>profile("/cli",opt),/POLICY_UNSUPPORTED/);
    assert.throws(()=>fetchMemory("/cli","/","q",undefined,undefined,undefined,opt),/POLICY_UNSUPPORTED/);
  }
});

test("Flash profile rejects non-lexical choices before starting a child", () => {
  assert.equal(plugin().config.retrieval, "lexical");
  assert.equal(plugin().config.memoryBytes, 3672);
  assert.equal(plugin({memoryBytes:512}).config.memoryBytes,512);
  for (const opts of [{details:false},{preset:"wrong"},{atlasLocal:true},{assessment:"other"},
    ...["auto","atlas-local","atlas-required","vector"].map(retrieval=>({retrieval}))]) {
    assert.throws(()=>plugin(opts),/POLICY_UNSUPPORTED/);
    assert.throws(()=>fetchMemory("/bin/false","/","x",undefined,undefined,undefined,
      {...active,...opts}), /POLICY_UNSUPPORTED/);
  }
});

test("every denied selection stops before next, including auxiliary requests", () => {
  const calls = [];
  const check = args => guardStream(args,()=>calls.push(args),()=>verifyEntries(rows(),allowed));
  for (const target of [main,compact]) {
    for (const change of [{model:"deepseek-v4-pro"},{provider:"other"},{model:""},
      {provider:undefined},{purpose:"title"},{model:"deepseek-v4-flash"}]) {
      assert.throws(()=>check({...target,...change}), /FLASH_ROUTE_DENIED/);
    }
  }
  assert.equal(calls.length,0);
  check(main);
  check(compact);
  assert.deepEqual(calls,[main,compact]);
});

test("resolved provider, endpoint, compaction and host directory must still match", () => {
  for (const alter of [
    m=>m[1].config.baseURL="https://example.invalid",
    m=>m[1].name="different",
    m=>m[1].config.models.push({id:"other"}),
    m=>m[2].config.summarizationModel="other",
    m=>m[2].config.modelPolicies=[{}],
    m=>m.find(x=>x.id==="llm-retry").disabled=false,
    m=>m.at(-1).config.retrieval="auto",
    m=>m.push({id:"vendor",name:"@deepseek-ai/extra"}),
    m=>m.push(m[0]),
  ]) {
    const entries=rows();
    alter(entries);
    assert.throws(()=>verifyEntries(entries,allowed),/FLASH_ROUTE_DENIED/);
  }
});

test("Flash disables the host's separate session log and package inventory upload fields",()=>{
  for (const id of ["session-log-deepseek","plugin-package-inventory-deepseek"]) {
    const entries=rows();
    const extension=entries.find(row=>row.id===id);
    assert.equal(extension?.disabled,true);
    extension.disabled=false;
    assert.throws(()=>verifyEntries(entries,allowed),/FLASH_ROUTE_DENIED/);
  }
});

test("Flash accepts local cold lexical results, refuses nonzero counters or warm models", () => {
  const stats = {requested:"lexical",ordering:"NONE",current:false,dense_hits:0,
    bm25_hits:0,parents:0,scored:0,admitted:0,parent_channels:[]};
  const memory = {ranking:"LOCAL_BM25", evidence:[],wiki:[]};
  assert.equal(assertLexical(memory,stats),memory);
  for (const change of [{ordering:"DENSE"},{dense_hits:1},{timings:{}},{reader:{keep_models:true}},
    {scored:1},{requested:"auto"},{admitted:1},{current:true}]) {
    assert.throws(()=>assertLexical(memory,{...stats,...change}),/FLASH_ROUTE_DENIED/);
  }
});
