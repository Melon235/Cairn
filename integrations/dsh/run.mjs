/** Run one task with the local dsh installation in a disposable Cairn profile. */
import { spawnSync } from "node:child_process";
import {
  accessSync, constants, existsSync, mkdtempSync, readFileSync, readdirSync,
  realpathSync, rmSync, statSync, writeFileSync,
} from "node:fs";
import { homedir, tmpdir } from "node:os";
import { dirname, isAbsolute, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { install, minimumFrom, profile } from "./install.mjs";
import { fetchMemory, render } from "./index.mjs";
import { host } from "./retrieval.mjs";
import { DSH_VERSION, flashFlags, fromFlags, verifyDump } from "./flash.mjs";

// Prefer an explicit executable. The WSL installation may live only in
// npm's local cache rather than on PATH. Never download or execute npx.
function binaryPath() {
  const root = join(homedir(), ".npm", "_npx");
  const bins = (process.env.PATH || "").split(":").filter(isAbsolute).map(dir => join(dir, "dsh"));
  if (existsSync(root)) {
    for (const item of readdirSync(root)) {
      if (/^[a-f0-9]{16}$/.test(item)) bins.push(join(root, item, "node_modules/.bin/dsh"));
    }
  }
  const matches = new Set();
  for (const candidate of bins) {
    if (!existsSync(candidate)) continue;
    try {
      const path = entry(candidate);
      const meta = statSync(path);
      if ([0, process.getuid()].includes(meta.uid) && !(meta.mode & 0o022)) matches.add(path);
    } catch { /* skip unrecognized or incomplete packages */ }
  }
  if (matches.size !== 1) throw new Error("Set DSH_BIN to the trusted absolute dsh executable");
  return [...matches][0];
}

function entry(binary) {
  if (!binary || !isAbsolute(binary)) throw new Error("Supply --dsh /absolute/path/to/dsh");
  const file = realpathSync(binary);
  const dir = dirname(dirname(file));
  const pkg = JSON.parse(readFileSync(join(dir, "package.json"), "utf8"));
  if (pkg.name !== "@deepseek-ai/dsh" || pkg.version !== DSH_VERSION ||
      realpathSync(join(dir, pkg.bin.dsh)) !== file) {
    throw new Error("Expected installed @deepseek-ai/dsh 0.2.2-rc.1");
  }
  return file;
}

function settings(opts) {
  return {
    ...fromFlags(opts),
    managed: !opts["env-only"], scope: opts.scope, traceDir: opts["trace-dir"], minimum: minimumFrom(opts.minimum),
    atlasLocal: opts["atlas-local"], retrieval: opts.retrieval, readerSocket: opts["reader-socket"], details: opts.details && !opts["no-details"],
    sourceRoot: opts["source-root"], testsRoot: opts["tests-root"], checkLabels: opts["check-labels"],
    entryLimit: opts["entry-limit"] === undefined ? undefined : Number(opts["entry-limit"].trim() || NaN),
    memoryBytes: opts["memory-bytes"] === undefined ? undefined : Number(opts["memory-bytes"]),
    stepBytes: opts["step-bytes"] === undefined ? undefined : Number(opts["step-bytes"]),
    historyBytes: opts["history-bytes"] === undefined ? undefined : Number(opts["history-bytes"]),
    toolBytes: opts["tool-bytes"] === undefined ? undefined : Number(opts["tool-bytes"]),
  };
}

// Exercise precisely the profile's reader without loading dsh, a model, or its credentials.
export async function recallCheck(opts, task) {
  const config = profile(resolve(opts.cairn), settings(opts)).at(-1).insert[0].config;
  const memory = await fetchMemory(config.executable, process.cwd(), task, AbortSignal.timeout(225000),
    config.scope, config.minimum, config);
  const text = render(memory, config.memoryBytes);
  return {
    ranking: memory.ranking, retrieval: memory[host], partial: memory.partial,
    rules: memory.rules.length, evidence: memory.evidence.length, wiki: memory.wiki.length,
    links: memory.links?.length ?? 0, more: memory.more?.length ?? 0,
    displayBytes: Buffer.byteLength(text),
  };
}

// The external policy and expected answers never enter the dsh profile, the
// model's tool catalogue or its messages. Run only after the session exits.
export function releaseCheck(opts, executable, preflight) {
  const policy=opts["release-policy"], pin=opts["release-sha256"];
  if (policy===undefined && pin===undefined) return 0;
  if (!policy || !isAbsolute(policy) || !/^[0-9a-f]{64}$/.test(pin ?? "")) {
    throw new Error("Supply an absolute --release-policy and its approved --release-sha256");
  }
  const args=["dsh-release","--policy",policy,"--policy-sha256",pin];
  if (preflight) args.push("--validate-only");
  const env={LANG:"C.UTF-8",PYTHONDONTWRITEBYTECODE:"1"};
  for (const k of ["PATH","HOME","CAIRN_CONFIG","CAIRN_BWRAP"]) {
    if (process.env[k]) env[k]=process.env[k];
  }
  const out=spawnSync(executable,args,{env,encoding:"utf8",timeout:150000,maxBuffer:262144});
  if (out.error || ![0,2].includes(out.status)) throw new Error("Cairn release unavailable");
  const row=JSON.parse(out.stdout);
  if (row.schema!==1 || row.policy_sha256!==pin) throw new Error("Cairn release identity mismatch");
  if (preflight) {
    if (row.configuration_only!==true || out.status!==0) throw new Error("Cairn release configuration rejected");
    return 0;
  }
  const pass=out.status===0 && row.disposition==="PASSED" && row.product?.status==="PASSED" &&
    Array.isArray(row.modules) && row.modules.length && row.modules.every(m=>m.status==="PASSED");
  console.error("Cairn release",pass ? "PASSED" : row.disposition==="BLOCKED" ? "BLOCKED" : "UNCONFIRMED",
    row.artifact_sha256, row.snapshot);
  return pass ? 0 : 2;
}

export function launch(opts, task) {
  const binary = opts.dsh ? entry(opts.dsh) : binaryPath();
  const executable = resolve(opts.cairn);
  accessSync(executable, constants.X_OK);
  releaseCheck(opts,executable,true);
  const managed = !opts["env-only"];
  const original = process.env.DSH_HOME || join(homedir(), ".dsh");
  const credentials = resolve(original, ".credentials.yaml");
  if (!opts.check && managed && !existsSync(credentials)) {
    throw new Error("Missing dsh managed credentials. Use --env-only for an existing environment binding.");
  }
  const home = mkdtempSync(join(tmpdir(), "cairn-dsh-"));
  try {
    const folder = install(home, "cairn", executable, settings(opts));
    const path = join(folder, "cordis.patch.yml");
    const patch = JSON.parse(readFileSync(path, "utf8"));
    if (managed) {
      patch.find(row => row.id === "credentials").config = { path: credentials, watch: false };
    }
    writeFileSync(path, JSON.stringify(patch));
    const env = { ...process.env, DSH_HOME: home };
    if (opts["reader-socket"]) {
      // Database and index bindings belong exclusively to the separate reader.
      for (const key of Object.keys(env)) if (key.startsWith("CAIRN_")) delete env[key];
    }
    delete env.DEEPSEEK_BASE_URL;
    if (managed) delete env.DEEPSEEK_API_KEY;
    const flags = opts.check ? ["--dump-config"] : ["--permission-mode", "workspace-write", "-"];
    const child = spawnSync(process.execPath, [binary, "--profile", "cairn", ...flags], {
      env, input: task, stdio: ["pipe", opts.check ? "pipe" : "inherit", "inherit"],
      encoding: "utf8",
    });
    if (child.error) throw child.error;
    if (child.status !== 0) return child.status ?? 1;
    if (opts.check) {
      verifyDump(binary,child.stdout);
      if (!["cairn-recall", "cairn-dsh", "deepseek-flash"].every(k => child.stdout.includes(k))) {
        throw new Error("Expected profile entries not found");
      }
      console.log("dsh profile resolves cairn-dsh and deepseek-flash (configuration only)");
    }
    return opts.check ? 0 : releaseCheck(opts,executable,false);
  } finally {
    rmSync(home, { recursive: true, force: true });
  }
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: {
      ...flashFlags,
      dsh: { type: "string", default: process.env.DSH_BIN },
      cairn: { type: "string", default: fileURLToPath(new URL("../../.venv/bin/cairn", import.meta.url)) },
      "env-only": { type: "boolean", default: false },
      scope: { type: "string" },
      "trace-dir": { type: "string" },
      "source-root": { type: "string" }, "tests-root": { type: "string" },
      "check-labels": { type: "boolean", default: false },
      "tool-bytes": { type: "string" },
      "step-bytes": { type: "string" }, "history-bytes": { type: "string" },
      minimum: { type: "string" },
      details: { type: "boolean", default: true },
      "no-details": { type: "boolean" },
      retrieval: { type: "string" },
      "reader-socket": { type: "string" },
      "recall-check": { type: "boolean" },
      "release-policy": { type: "string" }, "release-sha256": { type: "string" },
      "atlas-local": { type: "boolean", default: false },
      "memory-bytes": { type: "string" },
      "entry-limit": { type: "string" },
      check: { type: "boolean", default: false },
    },
  });
  if (!values.check && positionals.length !== 1) {
    throw new Error('Expected one task in quotes, or "-" for standard input');
  }
  if (values.scope) values.scope = JSON.parse(values.scope);
  const task = values.check ? "" : positionals[0] === "-" ? readFileSync(0, "utf8") : positionals[0];
  if (!values.check && !task.trim()) throw new Error("Empty task");
  if (values["recall-check"]) {
    if (values["release-policy"]!==undefined || values["release-sha256"]!==undefined) {
      throw new Error("A recall preflight cannot run a release check");
    }
    if (values.check) throw new Error("Choose --check or --recall-check");
    console.log(JSON.stringify(await recallCheck(values, task)));
  } else process.exitCode = launch(values, task);
}
