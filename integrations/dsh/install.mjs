/** Install a separate, local, headless dsh profile. No package manager or credential copying. */
import { accessSync, constants, copyFileSync, existsSync, mkdirSync, readFileSync, realpathSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, isAbsolute, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { validateRoots } from "./sources.mjs";
import { budgets } from "./history.mjs";
import { policy } from "./retrieval.mjs";
import { validate } from "./reader.mjs";
import { flashFlags, flashOptions, flashProfile, fromFlags } from "./flash.mjs";
import { preparePolicy } from "./assessment.mjs";

export function minimumFrom(file) {
  if (file === undefined) return;
  const rows = JSON.parse(readFileSync(file, "utf8"));
  if (!Array.isArray(rows) || !rows.length || rows.length > 8) {
    throw new Error("Expected 1..8 minimum targets");
  }
  return rows;
}

export function profile(executable, options = {}) {
  const flash = flashOptions(options);
  const { managed = true, scope, traceDir, toolBytes, stepBytes, historyBytes, minimum, atlasLocal, retrieval, readerSocket, memoryBytes, entryLimit, details = true, sourceRoot, testsRoot, checkLabels } = {...options,...flash};
  const mode = policy(retrieval, atlasLocal);
  if (readerSocket !== undefined) validate(readerSocket, mode);
  if (!isAbsolute(executable)) throw new Error("Expected an absolute Cairn executable");
  if (flash?.verificationPolicy) flash.policyDigest = preparePolicy(executable,flash);
  if (memoryBytes !== undefined && (!Number.isInteger(memoryBytes) || memoryBytes < 512 || memoryBytes > 8192)) {
    throw new Error("memoryBytes must be 512..8192");
  }
  if (entryLimit !== undefined && (!Number.isInteger(entryLimit) || entryLimit < 0 || entryLimit > 8)) {
    throw new Error("entryLimit must be 0..8");
  }
  if (toolBytes !== undefined && (!Number.isInteger(toolBytes) || toolBytes < 2048 || toolBytes > 65536)) {
    throw new Error("toolBytes must be 2048..65536");
  }
  const roots = sourceRoot === undefined && testsRoot === undefined ? undefined
    : validateRoots(sourceRoot, testsRoot);
  if (roots && !traceDir) throw new Error("Source tracing requires --trace-dir");
  return [
    ...(managed ? [{id:"credentials", disabled:false}] : []),
    ...(flash ? flashProfile() : [
      {id:"agent-default-model", config:{provider:"deepseek-official",model:"deepseek-flash"}},
      {id:"llm-deepseek", config:{baseURL:"https://api.deepseek.com/anthropic",apiKeyEnv:"DEEPSEEK_API_KEY"}},
      {id:"session-title-llm", disabled:true},
    ]),
    {insert:[{id:"cairn-recall", name:"cairn-dsh", config:{executable, scope, traceDir, toolBytes, ...budgets({stepBytes, historyBytes}), minimum, retrieval:mode, readerSocket, memoryBytes, entryLimit, details, roots, checkLabels,...flash}}]},
  ];
}

export function install(home, name, executable, options = {}) {
  if (!/^[a-z][a-z0-9-]{0,47}$/.test(name) ||
      ["headless", "desktop", "web", "sdk", "sdk-minimal", "acp"].includes(name)) {
    throw new Error("Choose a separate dsh profile name");
  }
  if (!isAbsolute(home)) throw new Error("Expected an absolute dsh home");
  const source = dirname(fileURLToPath(import.meta.url));
  const folder = join(home, "profiles", name);
  const plugin = join(folder, "node_modules", "cairn-dsh");
  const patch = profile(executable, options);
  const manifest = {
    name: "dsh-profile-" + name, private: true, dependencies: {},
    dsh: { profile: { bundles: ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-headless"] } },
  };
  if (existsSync(folder)) throw new Error("Profile exists. Choose a fresh --name.");
  mkdirSync(dirname(folder), {recursive:true, mode:0o700});
  mkdirSync(folder, {mode:0o700});
  mkdirSync(plugin, {recursive:true, mode:0o700});
  for (const file of ["package.json", "index.mjs", "flash.mjs", "assessment.mjs", "assessment-view.mjs", "turn-ledger.mjs", "final-answer.mjs", "trace.mjs", "context.mjs", "verification.mjs", "sources.mjs", "retrieval.mjs", "reader.mjs", "history.mjs"]) {
    copyFileSync(join(source, file), join(plugin, file), constants.COPYFILE_EXCL);
  }
  for (const [file, value] of Object.entries({
    "package.json": manifest, "cordis.yml": [], "cordis.patch.yml": patch,
  })) {
    writeFileSync(join(folder, file), JSON.stringify(value, null, 2) + "\n",
      {flag:"wx",mode:0o600});
  }
  return folder;
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const {values} = parseArgs({options:{
    ...flashFlags,
    home: {type:"string",default:process.env.DSH_HOME || join(homedir(), ".dsh")},
    name: {type:"string",default:"cairn"},
    cairn: {type:"string",default:".venv/bin/cairn"},
    "env-only": {type:"boolean",default:false},
    scope: {type:"string"},
    "trace-dir": {type:"string"},
    "source-root": {type:"string"}, "tests-root": {type:"string"},
    "check-labels": {type:"boolean",default:false},
    "tool-bytes": {type:"string"},
    "step-bytes": {type:"string"}, "history-bytes": {type:"string"},
    minimum: {type:"string"},
    details: {type:"boolean",default:true},
    "no-details": {type:"boolean"},
    retrieval: {type:"string"},
    "reader-socket": {type:"string"},
    "atlas-local": {type:"boolean",default:false},
    "memory-bytes": {type:"string"},
    "entry-limit": {type:"string"},
  }});
  const executable = resolve(values.cairn);
  accessSync(executable, constants.X_OK);
  const scope = values.scope ? JSON.parse(values.scope) : undefined;
  if (scope !== undefined && (!scope || typeof scope !== "object" || Array.isArray(scope) ||
      Object.entries(scope).some(([key, field]) =>
        !["paths", "modules", "concepts"].includes(key) || !Array.isArray(field) ||
        field.length > 128 ||
        field.some(item => typeof item !== "string" || !item.trim())))) {
    throw new Error("Expected a JSON scope with string arrays for paths, modules or concepts");
  }
  console.log(install(resolve(values.home), values.name, executable, {
    ...fromFlags(values),
    managed: !values["env-only"], scope, traceDir: values["trace-dir"],
    sourceRoot:values["source-root"], testsRoot:values["tests-root"], checkLabels:values["check-labels"],
    details: values.details && !values["no-details"], minimum: minimumFrom(values.minimum),
    atlasLocal: values["atlas-local"], retrieval: values.retrieval, readerSocket: values["reader-socket"],
    entryLimit: values["entry-limit"] === undefined ? undefined : Number(values["entry-limit"].trim() || NaN),
    memoryBytes: values["memory-bytes"] === undefined ? undefined : Number(values["memory-bytes"]),
    stepBytes: values["step-bytes"] === undefined ? undefined : Number(values["step-bytes"]),
    historyBytes: values["history-bytes"] === undefined ? undefined : Number(values["history-bytes"]),
    toolBytes: values["tool-bytes"] === undefined ? undefined : Number(values["tool-bytes"]),
  }));
}
