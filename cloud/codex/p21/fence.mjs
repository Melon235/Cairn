/** Common tool policy for the disconnected CLI. No memory import or credential lookup. */
import {lstatSync, realpathSync} from "node:fs";
import {resolve} from "node:path";

export const name = "rehearsal-guard";
export const inject = ["agents", "workingDirectory", "tools"];

function check(value) {
  if (!value) throw new Error("Outside the offline exercise");
}

export function safeFile(spec, path, write) {
  const files = write ? spec.write : spec.read;
  if (!files.includes(path) || realpathSync(resolve(path, "..")) !== resolve(spec.root, path, "..")) {
    return false;
  }
  const meta = lstatSync(path, {throwIfNoEntry: false});
  if (!meta) return write;
  return meta.isFile() && meta.nlink === 1 && realpathSync(path) === resolve(spec.root, path);
}

export async function apply(ctx, spec) {
  check(realpathSync(".") === spec.root);
  let agent;
  let active = false;
  let checked = 0;
  const writes = new Set();
  ctx.on("agent/created", event => {
    check(!agent);
    agent = event.agent;
    agent.ctx.tools.restrict({allow: spec.tools});
  });
  ctx.on("tools/execute", async (exec, next) => {
    const {name, arguments: args} = exec;
    check(agent && exec.agent === agent && exec.parent === undefined &&
      !active && spec.tools.includes(name));
    active = true;
    try {
      check(await ctx.workingDirectory.ensure(agent, exec.signal) === spec.root);
      if (name === "read" || name === "write") {
        const file = args.file_path;
        check(safeFile(spec, file, name === "write"));
        if (name === "write") {
          check(typeof args.content === "string" && !args.content.includes("\0") &&
            Buffer.byteLength(args.content) <= 32768 && !writes.has(file) &&
            file === spec.write[writes.size] && checked === 0 &&
            Object.keys(args).every(k => ["file_path","content"].includes(k)));
          writes.add(file);
        } else {
          check(!writes.size && Object.keys(args).every(k => ["file_path","limit","offset"].includes(k)));
        }
      } else if (name === "cairn_read") {
        check(!writes.size && Object.keys(args).length === 1 && /^E[1-8]$/.test(args.ref));
      } else {
        check(name === "cairn_verify" && writes.size === 2 && !checked &&
          Object.keys(args).length === 1 && /^V[1-8]-[a-f0-9]{16}$/.test(args.ref));
        checked++;
      }
      return await next();
    } finally {
      active = false;
    }
  }, {prepend:true});
  ctx.on("llm/stream", (options, next) => {
    check(agent && options.sessionId === agent.session.id &&
      options.provider === "deepseek-official" && options.model === "deepseek-flash" &&
      (options.purpose ?? "main") === "main");
    return next();
  }, {prepend:true});
}
