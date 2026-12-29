/** One disconnected edit on a public fixture. Both checks see the working file.
 * No test accepts a path, command, interpreter, user text or application data.
 */
import {createHash} from "node:crypto";
import {readFileSync, realpathSync} from "node:fs";
import {createRequire} from "node:module";
import {createConnection} from "node:net";
import {pathToFileURL} from "node:url";
import {request} from "./ask.mjs";
import {safeFile} from "./fence.mjs";

export const name = "published-edit";
export const inject = ["agents", "workingDirectory", "tools"];

function check(ok) {
  if (!ok) throw new Error("EDIT_EXERCISE_REFUSED");
}

export function checkAction(verb, args, path, digest) {
  if (verb === "read" || verb === "write") {
    check(args && args.file_path === path);
    if (verb === "read") {
      check(Object.keys(args).every(k => ["file_path", "limit", "offset"].includes(k)));
    } else {
      check(Object.keys(args).length === 2 && typeof args.content === "string" &&
        !args.content.includes("\0") && Buffer.byteLength(args.content) <= 32768 &&
        createHash("sha256").update(args.content).digest("hex") === digest);
    }
    return;
  }
  check(verb === "public_test" || verb === "installed_example");
  request(args);
}

function result(socket, tool) {
  return new Promise((resolve, reject) => {
    const stream = createConnection({path: socket});
    let answer = "";
    let ended = false;
    function deny() {
      stream.destroy();
      reject(new Error("NO_PUBLIC_RESULT"));
    }
    stream.setTimeout(60000, deny);
    stream.once("error", deny);
    stream.once("connect", () => stream.write(tool + "\n"));
    stream.on("data", part => {
      answer += part.toString("utf8");
      if (answer.length > 4) deny();
    });
    stream.once("close", () => { if (!ended) deny(); });
    stream.once("end", () => {
      ended = true;
      if (answer !== "PASS" && answer !== "FAIL") return deny();
      resolve(answer);
    });
  });
}

export async function apply(ctx, opts) {
  const {root, file, before, after, socket, extra} = opts;
  check(root === realpathSync(".") && typeof extra === "boolean" && before !== after);
  const tests = extra ? ["public_test", "installed_example"] : ["public_test"];
  const sequence = ["read", ...tests, "write", ...tests];
  const spec = {root, read:[file], write:[file]};
  let ready = false, agent, active, status;
  let n = 0, wrote = false;
  function verify() {
    check(root === realpathSync(".") && safeFile(spec, file, false));
    check(createHash("sha256").update(readFileSync(file)).digest("hex") ===
      (wrote ? after : before));
  }

  ctx.on("agent/created", ({agent:created}) => {
    check(ready && !agent);
    agent = created;
    agent.ctx.tools.restrict({allow:["read", "write", ...tests]});
  });
  ctx.on("llm/stream", (opts, next) => {
    check(ready && agent && !active && opts.sessionId === agent.session.id &&
      opts.provider === "deepseek-official" && opts.model === "deepseek-flash" &&
      (opts.purpose ?? "main") === "main");
    verify();
    return next();
  }, {prepend:true});
  ctx.on("tools/execute", async (exec, next) => {
    check(ready && agent && agent === exec.agent && exec.parent === undefined &&
      !active && n < sequence.length && exec.name === sequence[n]);
    checkAction(exec.name, exec.arguments, file, after);
    active = exec;
    try {
      check(await ctx.workingDirectory.ensure(agent, exec.signal) === root);
      verify();
      if (exec.name === "write") {
        check(!wrote && status === "FAIL" && safeFile(spec, file, true));
        status = undefined;
      }
      const response = await next();
      if (exec.name === "write") wrote = true;
      verify();
      n++;
      return response;
    } finally {
      active = undefined;
    }
  }, {prepend:true});

  const atCli = createRequire(realpathSync(process.argv[1]));
  const {defineTool} = await import(pathToFileURL(atCli.resolve("@deepseek-ai/dsh-tools")));
  for (const tool of tests) {
    ctx.tools.register(defineTool({
      name:tool,
      description:tool === "public_test" ?
        "Run the published source example on this revision. Pass reference current." :
        "Rebuild and run the published installed example. Pass reference current.",
      parameters:{reference:{type:"string", required:true}},
      output:{
        schema:{type:"object", additionalProperties:false,
          properties:{status:{type:"string", required:true}}},
        render:(_args, out) => [{type:"text", text:out.status}],
      },
      async execute(args, exec) {
        check(active && active.name === tool && agent === exec.agent && sequence[n] === tool);
        checkAction(tool, args);
        verify();
        exec.signal.throwIfAborted();
        status = await result(socket, tool);
        exec.signal.throwIfAborted();
        verify();
        return {status};
      },
    }));
  }
  ready = true;
}
