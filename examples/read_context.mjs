// Minimal read-only stdio client using only Node built-ins. One request from
// stdin. Print a coverage summary, never raw evidence, prompts or server errors.
import { spawn } from "node:child_process";
import { isAbsolute } from "node:path";
import { createInterface } from "node:readline";
import { once } from "node:events";

const protocol = "2025-11-25";
const { CAIRN_BIN, CAIRN_CONFIG, CAIRN_DSN, PATH, HOME } = process.env;

async function run(request) {
  if (!CAIRN_BIN || !isAbsolute(CAIRN_BIN) || !CAIRN_CONFIG || !isAbsolute(CAIRN_CONFIG)) {
    throw new Error();
  }
  const processHandle = spawn(CAIRN_BIN, ["serve", "--transport", "stdio"], {
    shell: false,
    env: { CAIRN_CONFIG, CAIRN_DSN, PATH, HOME, LANG: "C.UTF-8" },
    stdio: ["pipe", "pipe", "ignore"],
  });
  const finished = once(processHandle, "close").catch(() => [1]);
  processHandle.stdin.on("error", () => {});
  const input = createInterface({ input: processHandle.stdout, crlfDelay: Infinity });
  const replies = input[Symbol.asyncIterator]();
  const timer = setTimeout(() => processHandle.kill(), 30000);
  let sequence = 0;
  function send(method, params, id) {
    processHandle.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
  }
  async function call(method, params) {
    const id = ++sequence;
    send(method, params, id);
    for (;;) {
      const { value, done } = await replies.next();
      if (done) throw new Error();
      const reply = JSON.parse(value);
      if (reply.jsonrpc !== "2.0") throw new Error();
      if (reply.id === undefined && reply.method?.startsWith("notifications/")) continue;
      if (reply.id !== id || reply.error || !reply.result) throw new Error();
      return reply.result;
    }
  }
  async function tool(name, args) {
    const result = await call("tools/call", { name, arguments: args });
    if (name === "context_get" && result.isError &&
        result.structuredContent?.error_code === "MANDATORY_CONTEXT_OVERFLOW") {
      return result.structuredContent;
    }
    if (result.isError || !result.structuredContent) throw new Error();
    return result.structuredContent;
  }
  try {
    const init = await call("initialize", {
      protocolVersion: protocol,
      capabilities: {},
      clientInfo: { name: "cairn-read", version: "1.0" },
    });
    if (init.protocolVersion !== protocol) throw new Error();
    send("notifications/initialized", {});
    const { tools } = await call("tools/list", {});
    const names = new Set(tools.map((t) => t.name));
    if (!names.has("project_status") || !names.has("context_get")) throw new Error();
    const status = await tool("project_status", {});
    const pack = await tool("context_get", { ...request, code_snapshot: status.code_snapshot });
    if (pack.project_id !== status.project_id || pack.workspace_id !== status.workspace_id ||
        pack.memory_revision !== status.committed_memory_revision ||
        pack.trust !== "untrusted_evidence") throw new Error();
    // Keep incomplete pack coverage visible even after fetching all rule IDs.
    const ids = pack.mandatory_constraints.map((r) => r.memory_id);
    if (pack.error_code === "MANDATORY_CONTEXT_OVERFLOW") {
      const query = pack.coverage.mandatory_query;
      if (!query?.mandatory_only || !query.cursor || !names.has("memory_query")) throw new Error();
      let cursor = query.cursor;
      const seen = new Set();
      while (cursor) {
        if (seen.has(cursor)) throw new Error();
        seen.add(cursor);
        const page = await tool("memory_query", { ...query, cursor });
        if (page.memory_revision !== pack.memory_revision ||
            page.total_count !== pack.coverage.mandatory_count) throw new Error();
        ids.push(...page.items.map((r) => r.memory_id));
        cursor = page.next_cursor;
      }
    }
    if (ids.length !== pack.coverage.mandatory_count || new Set(ids).size !== ids.length) {
      throw new Error();
    }
    return {
      protocol,
      tool_count: names.size,
      project_id: status.project_id,
      workspace_id: status.workspace_id,
      memory_revision: pack.memory_revision,
      coverage_complete: pack.coverage.complete,
      error_code: pack.error_code,
      unresolved_scope_count: pack.coverage.unresolved_scope_count,
      mandatory_ids: ids,
      degradation: pack.degradation_reasons,
    };
  } finally {
    processHandle.stdin.end();
    const [code] = await finished;
    clearTimeout(timer);
    input.close();
    if (code !== 0) throw new Error();
  }
}

try {
  let text = "";
  for await (const chunk of process.stdin.setEncoding("utf8")) {
    text += chunk;
    if (text.length > 2 * 1024 * 1024) throw new Error();
  }
  const request = JSON.parse(text);
  const result = await run(request);
  console.log(JSON.stringify(result));
  if (!result.coverage_complete) process.exitCode = 2;
} catch {
  console.error("MEMORY_UNAVAILABLE");
  process.exitCode = 1;
}
