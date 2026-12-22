/** Explicit host command. Never loaded into dsh or registered as a model tool. */
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { isAbsolute } from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { readTrace } from "./report.mjs";

const { values } = parseArgs({ options: {
  cairn: { type: "string", default: fileURLToPath(new URL("../../.venv/bin/cairn", import.meta.url)) },
  request: { type: "string" }, trace: { type: "string" },
}});
const env = { HOME: process.env.HOME, PATH: process.env.PATH, LANG:"C.UTF-8", PYTHONDONTWRITEBYTECODE:"1" };
for (const key of ["CAIRN_DSN", "CAIRN_CONFIG", "CAIRN_ARCHIVE_DAYS", "CAIRN_ARCHIVE_CLOSURES", "CAIRN_ARCHIVE_TIMEZONE"]) {
  if (process.env[key]) env[key] = process.env[key];
}

function run(argv, input) {
  const proc = spawnSync(values.cairn, argv, {
    env, input, encoding:"utf8", timeout:120000, maxBuffer:4 * 1024 * 1024,
  });
  if (proc.error || proc.status !== 0) {
    let code;
    try { code = JSON.parse(proc.stderr).error_code; } catch { /* Never print a subprocess log. */ }
    if (/^[A-Z_]{3,64}$/.test(code)) console.error(code);
    throw new Error();
  }
  return JSON.parse(proc.stdout);
}

let submitted = false;
try {
  if (!isAbsolute(values.cairn) || !values.request) throw new Error();
  const body = readFileSync(values.request === "-" ? 0 : values.request);
  if (body.length > 2 * 1024 * 1024) throw new Error();
  const request = JSON.parse(body.toString("utf8"));
  const key = request.idempotency_key, id = request.change_id;
  if (values.trace) {
    const turn = readTrace(values.trace);
    if (turn.head !== request.code_snapshot.head_commit ||
        turn.revision !== request.expected_memory_revision || turn.terminal !== "completed") {
      throw new Error();
    }
  }
  // Only the reviewed request goes to capture. Never infer lesson reviews,
  // approvals, test outcomes or a no-op from a conversation or trace.
  submitted = true;
  const saved = run(["capture", "-"], body);
  const checked = run(["closure", "check", "--key", key, "--change-id", id]);
  if (checked.memory_closure !== "COMMITTED" ||
      ["receipt_id", "change_id", "memory_revision", "knowledge_effect"].some(k => checked[k] !== saved[k])) {
    throw new Error();
  }
  console.log(JSON.stringify(checked));
} catch {
  console.error(submitted
    ? "Unconfirmed capture. Check change-get with the same idempotency key before retrying."
    : "No submission. Check the reviewed --request and optional --trace identity.");
  process.exitCode = 1;
}
