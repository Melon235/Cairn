import {test} from "node:test";
import assert from "node:assert/strict";
import {mkdtempSync, rmSync, writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {randomBytes} from "node:crypto";
import {exchange} from "../assessment.mjs";
import {hash} from "../assessment-view.mjs";

// No deployment environment or service. A fake child exercises the real parent
// framing, private descriptors, error handling and cancellation contract.
const script='#!/usr/bin/env node\n'+[
  'const fs=require("node:fs"), rl=require("node:readline");',
  'if (!process.argv.includes("--turn-worker") || fs.readFileSync(3).length!==32) process.exit(2);',
  'let n=0;',
  'rl.createInterface({input:process.stdin}).on("line", raw=>{',
  '  const {body,...header}=JSON.parse(raw);',
  '  const r={...header,ok:true,body:{pid:process.pid,n:++n}};',
  '  if(body.test==="drift") r.request_id="unknown";',
  '  if(body.test==="deny") {r.ok=false; delete r.body; r.error={code:"VIEW_DRIFT"};}',
  '  if(body.test==="large") r.body.blob="L".repeat(131073);',
  '  if(body.test==="crash") process.exit(1);',
  '  if(body.test==="cut") {process.stdout.write("{}"); process.stdin.destroy(); return;}',
  '  if(body.test==="stall") return;',
  '  const value=JSON.stringify(r)+"\\n";',
  '  if(body.test==="split") {process.stdout.write(value.slice(0,3)); setTimeout(()=>process.stdout.write(value.slice(3)),10); return;}',
  '  process.stdout.write(value+(body.test==="double" ? value : ""));',
  '});',
].join("\n");

function fixture(t) {
  const cwd=mkdtempSync(join(tmpdir(),"cairn-turn-"));
  const executable=join(cwd,"host.cjs"), verificationPolicy=join(cwd,"policy");
  writeFileSync(executable,script,{mode:0o700});
  writeFileSync(verificationPolicy,"approved",{mode:0o600});
  const cfg={executable,verificationPolicy,policyDigest:hash("approved")};
  const ledger={cwd,tag:"a".repeat(32),key:randomBytes(32),epoch:0,assist:true};
  const ctl=new AbortController();
  t.after(()=>{
    ledger.worker?.release();
    rmSync(cwd,{recursive:true,force:true});
  });
  return {ledger,ctl,cfg,send:(test)=>exchange(cfg,ledger,"plan",{test},ctl.signal)};
}

test("one private interpreter, serial replies split across chunks, rotated at 64",async t=>{
  const {send,ledger}=fixture(t);
  const first=await send("split");
  ledger.epoch++;
  for (let n=2;n<=64;n++) assert.deepEqual(await send(),{pid:first.pid,n});
  const next=await send();
  assert.equal(next.n,1);
  assert.notEqual(first.pid,next.pid);
});

for (const [name,code] of Object.entries({
  crash:"CHECK_INCOMPLETE",cut:"CHECK_INCOMPLETE",large:"BUDGET_EXHAUSTED",
  double:"BAD_ENVELOPE",drift:"BAD_ENVELOPE",deny:"VIEW_DRIFT"
})) test("discard failed interpreter on "+name, async t=>{
  const {send,ledger}=fixture(t);
  const a=await send();
  await assert.rejects(send(name),{message:code});
  assert.equal(ledger.worker,undefined);
  assert.notEqual((await send()).pid,a.pid);
});

test("abort cannot leak an active interpreter across an edit",async t=>{
  const {send,ledger,ctl}=fixture(t);
  const {pid}=await send();
  const pending=send("stall");
  await assert.rejects(send(),/CHECK_INCOMPLETE/);
  ctl.abort();
  await assert.rejects(pending,/CHECK_INCOMPLETE/);
  assert.equal(ledger.worker,undefined);
  assert.throws(()=>process.kill(pid,0),{code:"ESRCH"});
});

test("an edited policy or an epoch change in flight rejects the pending response",async t=>{
  const {send,ledger,cfg}=fixture(t);
  const first=send("split");
  ledger.epoch++;
  await assert.rejects(first,/CHECK_INCOMPLETE/);
  const second=send("split");
  writeFileSync(cfg.verificationPolicy,"changed");
  await assert.rejects(second,/VIEW_DRIFT/);
  await assert.rejects(send(),/VIEW_DRIFT/);
});
