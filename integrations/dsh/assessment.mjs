/** Private host bridge. Only the host can supply pins, the policy and its digest. */
import {spawn, spawnSync} from "node:child_process";
import {createHash, randomBytes} from "node:crypto";
import {readFileSync, statSync} from "node:fs";
import {isAbsolute} from "node:path";
import {createHost} from "./turn-ledger.mjs";

const MAX_IPC = 128 * 1024;
const hash = /^[a-f0-9]{64}$/;
const nonce = () => randomBytes(16).toString("hex");
const safe = new Set(["BAD_ENVELOPE","RUN_NOT_ALLOWED","VIEW_DRIFT","BUDGET_EXHAUSTED",
  "UNBOUND_REF","OBSERVATION_MISMATCH","CHECK_INCOMPLETE"]);

function fail(code="BAD_ENVELOPE") {
  throw new Error(safe.has(code) ? code : "BAD_ENVELOPE");
}

function environment(config) {
  const env = {PATH:process.env.PATH, HOME:process.env.HOME, LANG:"C.UTF-8", PYTHONDONTWRITEBYTECODE:"1",
    CAIRN_VERIFICATION_POLICY:config.verificationPolicy};
  for (const key of ["CAIRN_CONFIG", "CAIRN_DSN", "CAIRN_BWRAP"]) if (process.env[key]) env[key] = process.env[key];
  return env;
}

function identity(path) {
  const meta = statSync(path);
  if (!meta.isFile() || meta.size>MAX_IPC || meta.uid!==process.getuid() || meta.mode&0o077) fail("RUN_NOT_ALLOWED");
  return createHash("sha256").update(readFileSync(path)).digest("hex");
}

export function preparePolicy(executable, config) {
  const path=config.verificationPolicy;
  if (!isAbsolute(path)) fail("RUN_NOT_ALLOWED");
  const expected=identity(path);
  const result=spawnSync(executable,["dsh-assess","--host-json","--validate-policy"],{
    input:"",env:environment(config),encoding:"utf8",timeout:10000,maxBuffer:MAX_IPC,
  });
  if (result.status!==0 || JSON.parse(result.stdout)?.policy_digest!==expected) fail("RUN_NOT_ALLOWED");
  return expected;
}

function prepare(config, ledger, op, body) {
  if (!isAbsolute(config.executable) || identity(config.verificationPolicy)!==config.policyDigest) fail("VIEW_DRIFT");
  const header={schema:1,op,turn_tag:ledger.tag,request_id:nonce(),epoch:ledger.epoch,policy_digest:config.policyDigest};
  const data=JSON.stringify({...header,body});
  if (Buffer.byteLength(data)>MAX_IPC) fail("BUDGET_EXHAUSTED");
  return {header,data};
}

function unpack(header,out) {
  const response=JSON.parse(out);
  if (!Object.entries(header).every(([k,v])=>response?.[k]===v)) fail();
  if (response.ok===false && !Object.hasOwn(response,"body")) fail(response.error?.code);
  if (response.ok!==true || !response.body || Object.hasOwn(response,"error")) fail();
  return response.body;
}

// Reuse only the interpreter inside one turn. Each frame still rebuilds the
// live plan and binding. No listening socket, shared process or result cache.
function interpreter(config,cwd) {
  return spawn(config.executable,["dsh-assess","--host-json","--turn-worker"],{
    cwd,env:{...environment(config),CAIRN_HOST_FD:"3"},stdio:["pipe","pipe","ignore","pipe"],
  });
}

// Overlap imports with recall. Before admission no key or task bytes leave the parent.
function warm(config,cwd,signal) {
  signal.throwIfAborted();
  if (!isAbsolute(config.executable) || identity(config.verificationPolicy)!==config.policyDigest) fail("VIEW_DRIFT");
  const child=interpreter(config,cwd);
  let used=false,failed=false;
  const cancel=()=>{ if (!used) child.kill("SIGKILL"); };
  child.once("error",()=>{failed=true;});
  signal.addEventListener("abort",cancel,{once:true});
  return {
    take() {
      signal.throwIfAborted();
      if (failed || used || child.exitCode!==null || child.signalCode!==null) fail("CHECK_INCOMPLETE");
      used=true;
      return child;
    },
    release() {
      signal.removeEventListener("abort",cancel);
      cancel();
    },
  };
}

function worker(config,ledger) {
  const child=ledger.warm?.take() ?? interpreter(config,ledger.cwd);
  ledger.warm=undefined;
  let pending,kill,idle,dead=false,frames=0;

  function stop(code="CHECK_INCOMPLETE") {
    if (dead) return;
    dead=true;
    clearTimeout(idle);
    if (ledger.worker===handle) ledger.worker=undefined;
    if (pending) {
      // Reap cancelled probes before allowing the next edit.
      pending.failure=code;
      child.kill("SIGTERM");
    }
    child.stdin.end();
    kill=setTimeout(()=>child.kill("SIGKILL"),1750);
  }

  function finish() {
    clearTimeout(pending.timer);
    pending.signal.removeEventListener("abort",pending.cancel);
    pending=undefined;
  }

  function onData(chunk) {
    if (dead) return;
    if (!pending) return stop("BAD_ENVELOPE");
    const p=pending;
    p.bytes+=chunk.byteLength;
    if (p.bytes>MAX_IPC+1) return stop("BUDGET_EXHAUSTED");
    p.chunks.push(chunk);
    const end=chunk.indexOf(10);
    if (end===-1) return;
    if (end!==chunk.length-1) return stop("BAD_ENVELOPE");
    if (p.signal.aborted || ledger.closed || ledger.epoch!==p.header.epoch) return stop();
    try {
      if (identity(config.verificationPolicy)!==config.policyDigest) fail("VIEW_DRIFT");
      const result=unpack(p.header,Buffer.concat(p.chunks).toString("utf8"));
      finish();
      if (frames>=64 || ledger.assist===false) stop();
      else idle=setTimeout(()=>stop(),120000).unref();
      p.resolve(result);
    } catch (err) {
      stop(safe.has(err.message) ? err.message : "BAD_ENVELOPE");
    }
  }

  const handle={
    release:()=>stop(),
    send(header,data,timeout,signal) {
      if (pending || dead) fail("CHECK_INCOMPLETE");
      clearTimeout(idle);
      return new Promise((resolve,reject)=>{
        const cancel=()=>stop();
        pending={header,signal,resolve,reject,bytes:0,chunks:[],cancel,timer:setTimeout(cancel,timeout)};
        signal.addEventListener("abort",cancel,{once:true});
        if (signal.aborted) return stop();
        if (++frames===1) child.stdio[3].end(ledger.key);
        child.stdin.write(data+"\n");
      });
    },
  };
  for (const ch of [child,child.stdin,child.stdout,child.stdio[3]]) ch.on("error",()=>stop());
  child.stdout.on("data",onData);
  child.on("close",()=>{
    dead=true;
    clearTimeout(kill);
    clearTimeout(idle);
    if (ledger.worker===handle) ledger.worker=undefined;
    if (pending) {
      pending.reject(new Error(pending.failure || "CHECK_INCOMPLETE"));
      finish();
    }
  });
  return handle;
}

export async function exchange(config, ledger, op, body, signal) {
  signal.throwIfAborted();
  const {header,data}=prepare(config,ledger,op,body);
  const start=performance.now(), reuse=!!ledger.worker;
  ledger.worker ??= worker(config,ledger);
  const timeout=op==="probe" ? body.remaining_ms+5000 : 10000;
  try {
    return await ledger.worker.send(header,data,timeout,signal);
  } finally {
    const frame={op,epoch:header.epoch,reuse,elapsed_ms:Math.round(performance.now()-start)};
    // Existing shadow and assist consumers expect the plan in the first record.
    if (!ledger.plan) ledger.initialFrame=frame;
    else ledger.file?.record("bridge",frame);
  }
}

export function verifiedPlan(plan, input, config) {
  const pin=plan?.pin;
  if (!hash.test(plan?.plan_id) || !hash.test(plan?.pin_id) || pin?.head!==input.head ||
      pin.code_fingerprint!==input.snapshot || pin.memory_revision!==input.revision ||
      pin.policy_digest!==config.policyDigest || !Array.isArray(plan.groups) ||
      plan.groups.length>2 || !Array.isArray(plan.items) || plan.items.length>8 ||
      !Array.isArray(plan.omissions) || !Array.isArray(plan.conflicts) ||
      new Set(plan.items.map(x=>x.key)).size!==plan.items.length ||
      !plan.groups.every(id=>["mcp_inventory","request_fixture","pytest_minimum"].includes(plan.adapters?.[id]))) fail();
  if (plan.basis && (plan.basis.code!==pin.code_fingerprint || !hash.test(plan.basis.boundary) ||
      Object.keys(plan.basis.items).length!==plan.items.length ||
      !plan.items.every(i=>Object.hasOwn(plan.basis.items,i.key)))) fail();
  return plan;
}

function confirm(config,ledger) {
  // turn/end is synchronous. Verify the draft against the live view once more, without a probe.
  const {header,data}=prepare(config,ledger,"plan",ledger.input);
  const result=spawnSync(config.executable,["dsh-assess","--host-json"],{
    cwd:ledger.cwd,input:data,env:environment(config),encoding:"utf8",timeout:5000,maxBuffer:MAX_IPC,
  });
  if (result.status!==0) return false;
  const plan=verifiedPlan(unpack(header,result.stdout),ledger.input,config);
  return plan.pin_id===ledger.plan.pin_id && plan.plan_id===ledger.plan.plan_id;
}

export function assessmentHost(ctx, config, api) {
  const begin=createHost(ctx,config,api,{
    check:ledger=>{ if (identity(config.verificationPolicy)!==config.policyDigest || ledger.closed) fail("VIEW_DRIFT"); },
    async send(ledger,op,body,signal) {
      const result=await exchange(config,ledger,op,body,signal);
      if (op!=="plan") return result;
      const input=body.refresh ? {...body.input,snapshot:result.pin?.code_fingerprint} : body;
      return verifiedPlan(result,input,config);
    },
    confirm(ledger) {
      const start=performance.now();
      try { return confirm(config,ledger); }
      finally {
        ledger.file?.record("bridge",{op:"confirm",epoch:ledger.epoch,reuse:false,
          elapsed_ms:Math.round(performance.now()-start)});
      }
    },
  });
  begin.warm=(cwd,signal)=>warm(config,cwd,signal);
  return begin;
}
