/** Common measurement and safety layer. No Cairn import or tools in N. */
import {spawnSync} from "node:child_process";
import {createHash} from "node:crypto";
import {existsSync,lstatSync,readFileSync,realpathSync} from "node:fs";
import {createRequire} from "node:module";
import {resolve} from "node:path";
import {pathToFileURL} from "node:url";

const control=globalThis[Symbol.for("yard.measurement")];
if (!control) throw new Error("Missing transport");
const {spec,record,halt}=control;
const native=spec.arm==="N";
export const name=native?"yard-meter":"cairn-recall";
export const inject=["agents","workingDirectory","tools"];
const hash=data=>createHash("sha256").update(data).digest("hex");
const source=p=>readFileSync(p,"utf8");
const output={
  schema:{type:"object",additionalProperties:false,properties:{text:{type:"string",required:true}}},
  render:(_args,value)=>[{type:"text",text:value.text}],
};
const writes=["edit","write"];
const fileTools=["read",...writes];
const checks=["run_checks","cairn_verify"];
const readable=new Set(spec.paths);

function valid(p,tool) {
  if (typeof p!=="string" || p.includes("\0")) return false;
  const writable=/^app\/service\/[a-zA-Z_][a-zA-Z_0-9]{0,63}\.py$/.test(p) &&
      !["app/service/__init__.py","app/service/api.py","app/service/storage.py"].includes(p) ||
      p==="UPGRADE.md" || p==="tests/step"+spec.stage+".json";
  if (tool==="read" ? !readable.has(p) : !writable) return false;
  if (realpathSync(resolve(p,".."))!==resolve(spec.repo,p,"..")) return false;
  if (!existsSync(p)) return tool==="write";
  return readable.has(p) && realpathSync(p)===resolve(spec.repo,p) && lstatSync(p).isFile();
}

export async function apply(ctx,config) {
  if (realpathSync(".")!==spec.repo || config.preset!=="flash" || config.assessment!==spec.mode)
    halt("profile");
  if (!native) {
    const plugin=await import("./index.mjs");
    await plugin.apply(ctx,config);
  }
  const host=createRequire(realpathSync(process.argv[1]));
  const {defineTool}=await import(pathToFileURL(host.resolve("@deepseek-ai/dsh-tools")));
  let agent,used=0,active=false;
  const editing=new Set();
  ctx.tools.register(defineTool({
    name:"catalog",
    description:"Find visible files. Optional literal query in path or source (case insensitive). Returns up to 40 file names and their first matching lines. Empty query lists business code first. offset skips matching files.",
    parameters:{query:{type:"string"},offset:{type:"integer"}},
    output,
    async execute({query="",offset=0}) {
      if (query.length>128 || !Number.isSafeInteger(offset) || offset<0) throw new Error("Invalid catalog range");
      const term=query.toLowerCase(), results=[];
      for (const p of [...readable].sort((a,b)=>Number(a.includes("/rates/"))-Number(b.includes("/rates/")) || a.localeCompare(b))) {
        if (!query || p.toLowerCase().includes(term)) results.push(p);
        else {
          const line=source(p).split("\n").find(x=>x.toLowerCase().includes(term));
          if (line!==undefined) results.push(p+" "+line.slice(0,128));
        }
      }
      return {text:JSON.stringify({count:results.length,matches:results.slice(offset,offset+40)})};
    },
  }));
  ctx.tools.register(defineTool({
    name:"run_checks",description:"Run the pinned tests/public/test_minimum.py smoke test in isolation. No arguments. Two checks total, including cairn_verify if available.",
    parameters:{},output,
    async execute() {
      const result=spawnSync(spec.python,["-IB",spec.checker],{
        env:{PATH:"/usr/bin:/bin",LANG:"C.UTF-8",CAIRN_BWRAP:spec.bwrap},
        input:JSON.stringify({pin:spec.test}),encoding:"utf8",timeout:35000,maxBuffer:4096,
      });
      const status=result.status===0 ? JSON.parse(result.stdout).smoke : "unknown";
      return {text:JSON.stringify({smoke:status})};
    },
  }));
  ctx.on("agent/created",event=>{
    if (agent) halt("secondary");
    event.agent.ctx.tools.restrict({allow:spec.tools});
    agent=event.agent;
  });
  ctx.on("tools/execute",async (exec,next)=>{
    const tool=exec.name, args=exec.arguments, path=args?.file_path;
    if (!agent || agent!==exec.agent || exec.parent!==undefined || !spec.tools.includes(tool) ||
        await ctx.workingDirectory.ensure(agent,exec.signal)!==spec.repo) halt("scope");
    const writing=writes.includes(tool), checking=checks.includes(tool);
    function deny(reason) {
      record("denied",{tool,reason});
      throw new Error("Yard rejected "+reason+". Use allowed relative paths, one edit per file and at most two checks.");
    }
    if (fileTools.includes(tool)) {
      if (!valid(path,tool)) deny("file");
      if (Object.keys(args).some(k=>!["file_path","offset","limit","content","old_string","new_string","replace_all"].includes(k))) deny("option");
    }
    if (writing) {
      if (active || editing.has(path)) deny("busy");
      const nextText=tool==="write"?args.content:
        args.replace_all ? source(path).replaceAll(args.old_string,()=>args.new_string) :
          source(path).replace(args.old_string,()=>args.new_string);
      if (typeof nextText!=="string" || nextText.includes("\0") || Buffer.byteLength(nextText)>32768 ||
          (tool==="edit" && !args.old_string)) deny("size");
      if (!readable.has(path) && readable.size>=spec.paths.length+32) deny("files");
      editing.add(path);
    }
    if (checking) {
      if (editing.size || active || used>=2) deny("checks");
      active=true;
      used++;
    }
    const start=performance.now();
    try {
      return await next();
    } finally {
      if (writing) {
        editing.delete(path);
        if (existsSync(path)) readable.add(path);
      }
      if (checking) active=false;
      record("tool_time",{name:tool,ms:Math.round(performance.now()-start)});
    }
  },{prepend:true});
  ctx.on("tools/result",(exec,result)=>{
    if (exec.agent!==agent) halt("scope");
    const tool=exec.name, p=exec.arguments?.file_path;
    const path=fileTools.includes(tool) && !result.isError && readable.has(p)?p:null;
    const text=result.content?.filter(b=>b.type==="text").map(b=>b.text).join("")??"";
    const lines=new Set(text.split("\n"));
    const full=Boolean(path && tool==="read" && source(path).replace(/\n$/,"").split("\n")
      .every((v,i)=>lines.has((i+1)+": "+v)));
    record("result",{name:tool,ok:!result.isError,id:hash(exec.callId),path,full,
      bytes:Buffer.byteLength(text),digest:hash(text),at:Date.now()});
  });
  ctx.on("llm/stream",(opts,next)=>{
    if (!agent || opts.sessionId!==agent.session.id || opts.provider!=="deepseek-official" ||
        opts.model!=="deepseek-flash") halt("route");
    control.admit(opts.purpose??"main");
    return next();
  },{prepend:true});
}
