/** Temporary measurement layer. The approved host and all its tools remain unmodified. */
import {spawnSync} from "node:child_process";
import {createHash,randomBytes} from "node:crypto";
import {readFileSync,realpathSync} from "node:fs";
import {createRequire} from "node:module";
import {resolve} from "node:path";
import {pathToFileURL} from "node:url";

import {apply as plugin} from "./index.mjs";
export {name,inject} from "./index.mjs";

const hash=data=>createHash("sha256").update(data).digest("hex");

function check(spec,action,changes) {
  const result=spawnSync(spec.python,["-IB",spec.checker],{
    env:{PATH:"/usr/bin:/bin",LANG:"C.UTF-8",CAIRN_BWRAP:spec.bwrap},
    input:JSON.stringify({action,changes,files:spec.files,editable:spec.editable,minimum:spec.minimum}),
    encoding:"utf8",timeout:35000,maxBuffer:16384,
  });
  if (result.status!==0) throw new Error("Only pure return expressions or a complete published check are supported");
  return JSON.parse(result.stdout);
}

export async function apply(ctx,config) {
  const control=globalThis[Symbol.for("cairn.synthetic.measurement")];
  if (!control) throw new Error("Missing boundary");
  const {spec,record,halt}=control;
  if (config.preset!=="flash" || config.assessment!==spec.mode || realpathSync(".")!==spec.repo) halt("profile");
  await plugin(ctx,config);
  const fromHost=createRequire(realpathSync(process.argv[1]));
  const {defineTool}=await import(pathToFileURL(fromHost.resolve("@deepseek-ai/dsh-tools")));
  const paths=Object.keys(spec.files).sort();
  const valid=path=>paths.includes(path) && realpathSync(path)===resolve(spec.repo,path);
  const source=name=>readFileSync(name,"utf8");
  const snapshot=()=>Object.fromEntries(paths.map(p=>[p,source(p)]));
  const checks=new Set(["run_checks","cairn_verify"]);
  let agent,edits=0,used=0,running=0;
  const writing=new Set();
  ctx.tools.register(defineTool({
    name:"run_checks",
    description:"Run the fixed project pytest minimum on the current sources. No arguments. A returned [R:...] identifies this run. Two checks total including cairn_verify. Prefer cairn_verify when offered.",
    parameters:{},
    output:{
      schema:{type:"object",additionalProperties:false,properties:{text:{type:"string",required:true}}},
      render:(_args,value)=>[{type:"text",text:value.text}],
    },
    async execute() {
      const changes=Object.fromEntries(spec.editable.map(p=>[p,source(p)]));
      const result=check(spec,"test",changes);
      return {text:JSON.stringify({...result,receipt:"[R:"+randomBytes(8).toString("hex")+"]"})};
    },
  }));
  ctx.on("agent/created",event=>{
    if (agent) halt("secondary");
    event.agent.ctx.tools.restrict({allow:spec.tools});
    agent=event.agent;
  });
  ctx.on("tools/execute",async (exec,next)=>{
    const args=exec.arguments, tool=exec.name;
    if (!agent || agent!==exec.agent || exec.parent!==undefined || !spec.tools.includes(tool) ||
        await ctx.workingDirectory.ensure(agent,exec.signal)!==spec.repo) halt("scope");
    const name=args?.file_path, edit=tool==="edit", test=checks.has(tool);
    if (tool==="read" || edit) {
      if (!valid(name) || (edit && !spec.editable.includes(name))) {
        record("denied",{tool,reason:"file"});
        throw new Error("Read only the entry, both imported modules and the published test, using relative paths. Only imported modules can be edited.");
      }
    }
    if (edit) {
      if (running || writing.has(name)) throw new Error("Wait for active checks or writes");
      const before=source(name), old=args.old_string, updated=args.new_string;
      if (typeof old!=="string" || !old || before.split(old).length!==2 ||
          typeof updated!=="string" || args.replace_all || updated.length>1024) {
        throw new Error("Supply one unique exact replacement");
      }
      if (!check(spec,"edit",{[name]:before.replace(old,()=>updated)}).admitted) {
        throw new Error("Only change the existing return expression");
      }
      writing.add(name);
    }
    if (test) {
      if (writing.size || running) throw new Error("Wait for active checks or writes");
      if (++used>2) throw new Error("Two checks exhausted");
      running++;
    }
    const start=performance.now();
    try {
      return await next();
    } finally {
      if (edit) writing.delete(name);
      if (test) running--;
      record("tool_time",{name:tool,ms:Math.round(performance.now()-start)});
    }
  },{prepend:true});
  ctx.on("tools/result",(exec,result)=>{
    if (exec.agent!==agent) halt("scope");
    const name=exec.name;
    let receipt=null,observed=null;
    if (!result.isError && checks.has(name)) {
      const view=JSON.parse(result.content[0].text);
      receipt=name==="run_checks" ? view.receipt : "[C:"+view.ref+"@"+view.attempt+"]";
      if (name==="run_checks") {
        const {total,passed,failed}=view;
        observed={total,passed,failed};
      }
    }
    if (name==="edit" && !result.isError) edits++;
    const text=result.content?.filter(b=>b.type==="text").map(b=>b.text).join("") ?? "";
    const view=snapshot();
    const path=(name==="read" || name==="edit") && !result.isError && paths.includes(exec.arguments.file_path)
      ? exec.arguments.file_path : null;
    const lines=new Set(text.split("\n"));
    const full=name==="read" && path!==null && view[path].replace(/\n$/,"").split("\n")
      .every((line,i)=>lines.has((i+1)+": "+line));
    record("result",{name,id:hash(exec.callId),ok:!result.isError,path,full,observed,
      source:hash(JSON.stringify(view)),edits,receipt,digest:hash(text)});
  });
  ctx.on("llm/stream",(options,next)=>{
    if (!agent || options.sessionId!==agent.session.id || options.model!=="deepseek-flash" ||
        options.provider!=="deepseek-official") halt("route");
    control.admit(options.purpose ?? "main");
    return next();
  },{prepend:true});
}
