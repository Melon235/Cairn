/** One optional public source-test request in a standalone disconnected dsh turn.
 * There is no general command handler. The controller supplies a pinned snapshot.
 */
import {createRequire} from "node:module";
import {realpathSync} from "node:fs";
import {createConnection} from "node:net";
import {pathToFileURL} from "node:url";

export const name = "published-example";
export const inject = ["agents", "workingDirectory", "tools"];

function check(ok) {
  if (!ok) throw new Error("PUBLIC_EXAMPLE_REFUSED");
}

export function request(args) {
  check(args && typeof args === "object" && !Array.isArray(args) &&
    Object.keys(args).length === 1 && Object.hasOwn(args, "reference") &&
    args.reference === "current");
  return "current\n";
}

function query(socket, args) {
  const line = request(args);
  return new Promise((resolve, reject) => {
    const peer = createConnection({path:socket});
    let data = "";
    const fail = () => {
      peer.destroy();
      reject(new Error("PUBLIC_EXAMPLE_REFUSED"));
    };
    peer.setTimeout(30000, fail);
    peer.once("error", fail);
    peer.once("connect", () => peer.write(line));
    peer.on("data", part => {
      data += part.toString("utf8");
      if (data.length > 4) fail();
    });
    peer.once("end", () => {
      if (data !== "PASS" && data !== "FAIL") return fail();
      resolve(data);
    });
  });
}

export async function apply(ctx, {root, socket}) {
  let ready = false;
  let agent, executing;
  let used = false;
  // Install the deny path before resolving any plugin dependencies.
  ctx.on("agent/created", ({agent: created}) => {
    check(ready && !agent);
    agent = created;
    agent.ctx.tools.restrict({allow:["public_test"]});
  });
  ctx.on("llm/stream", (opts, next) => {
    check(ready && agent && opts.sessionId === agent.session.id &&
      opts.provider === "deepseek-official" && opts.model === "deepseek-flash" &&
      (opts.purpose ?? "main") === "main");
    return next();
  }, {prepend:true});
  ctx.on("tools/execute", async (exec, next) => {
    check(ready && !used && !executing && agent && exec.agent === agent &&
      exec.name === "public_test" && exec.parent === undefined);
    request(exec.arguments);
    used = true;
    executing = exec;
    try {
      check(await ctx.workingDirectory.ensure(agent, exec.signal) === root);
      return await next();
    } finally {
      executing = undefined;
    }
  }, {prepend:true});
  check(root === realpathSync("."));
  const atCli = createRequire(realpathSync(process.argv[1]));
  const {defineTool} = await import(pathToFileURL(atCli.resolve("@deepseek-ai/dsh-tools")));
  ctx.tools.register(defineTool({
    name:"public_test",
    description:"Run the published source example on the current snapshot once. Pass reference current.",
    parameters:{reference:{type:"string", required:true}},
    output:{
      schema:{type:"object", additionalProperties:false,
        properties:{status:{type:"string", required:true}}},
      render:(_args, result) => [{type:"text", text:result.status}],
    },
    async execute(args, exec) {
      check(used && executing && agent && agent === exec.agent &&
        root === realpathSync("."));
      exec.signal.throwIfAborted();
      const status = await query(socket, args);
      exec.signal.throwIfAborted();
      return {status};
    },
  }));
  ready = true;
}
