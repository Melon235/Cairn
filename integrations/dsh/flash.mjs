/** Pinned settings for the supported headless host. No credential or model client here. */
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { isDeepStrictEqual } from "node:util";

export const MODEL = "deepseek-flash";
export const PROVIDER = "deepseek-official";
export const ENDPOINT = "https://api.deepseek.com/anthropic";
export const DSH_VERSION = "0.2.2-rc.1";
const disabled = [
  "session-title-llm", "llm-retry", "llm-pi-ai", "llm-deepseek-account",
  "tool-web", "tool-subagent", "tool-subagent-control", "tool-subagent-fork",
  "tool-workflow", "tool-goal", "plugin-manager", "settings", "config-editor",
  // The Messages adapter adds these request fields independently of OpenTelemetry.
  // Keep session events, cwd and the host's package inventory out of model requests.
  "session-telemetry-otel", "session-log-deepseek", "plugin-package-inventory-deepseek", "hmr",
];

function deny() { throw new Error("Cairn FLASH_ROUTE_DENIED"); }

export function flashProfile() {
  return [
    {id:"agent-default-model", config:{provider:PROVIDER, model:MODEL}},
    {id:"llm-deepseek", config:{
      baseURL:ENDPOINT, apiKeyEnv:"DEEPSEEK_API_KEY",
      // A single-entry catalogue also avoids dynamic provider model discovery.
      models:[{id:MODEL, contextWindow:1048576}],
    }},
    {id:"compaction-basic", config:{
      summarizationProvider:PROVIDER, summarizationModel:MODEL,
      maxOverflowRetries:0, compactionRetries:0,
    }},
    ...disabled.map(id => ({id,disabled:true})),
  ];
}

export function flashOptions(options) {
  const {preset, assessment, verificationPolicy, evidenceDir, maxChanges} = options;
  if (maxChanges!==undefined && (assessment!=="assist" || !Number.isSafeInteger(maxChanges) ||
      maxChanges<1 || maxChanges>64)) throw new Error("maxChanges requires assist and an integer from 1 to 64");
  if (preset === undefined && assessment === undefined && verificationPolicy === undefined && evidenceDir === undefined) return;
  const active = assessment === "shadow" || assessment === "assist";
  if (preset !== "flash" || options.atlasLocal || ![undefined,"lexical"].includes(options.retrieval) ||
      options.details === false || (!active && ![undefined,"off"].includes(assessment)) ||
      (evidenceDir !== undefined && assessment !== "assist") ||
      (active ? (!verificationPolicy || options.readerSocket !== undefined) : verificationPolicy !== undefined)) {
    throw new Error("Cairn POLICY_UNSUPPORTED: Flash requires lexical recall and pinned details");
  }
  const memoryBytes = options.memoryBytes ?? 3800;
  if (!Number.isSafeInteger(memoryBytes) || memoryBytes < 512 || memoryBytes > 8192) {
    throw new Error("memoryBytes must be 512..8192");
  }
  return {preset, assessment:assessment ?? "off", retrieval:"lexical", details:true,
    ...(maxChanges!==undefined ? {maxChanges} : {}),
    ...(active ? {verificationPolicy} : {}),
    ...(evidenceDir !== undefined ? {evidenceDir} : {}),
    memoryBytes:Math.min(memoryBytes, 4096 - 424 - (assessment === "assist" ? 512 : 0))};
}

export const flashFlags = {
  preset:{type:"string"}, assessment:{type:"string"}, "verification-policy":{type:"string"}, "evidence-dir":{type:"string"},
  "max-changes":{type:"string"},
};

export function fromFlags(values) {
  return {preset:values.preset, assessment:values.assessment,
    maxChanges:values["max-changes"]===undefined ? undefined : Number(values["max-changes"]),
    verificationPolicy:values["verification-policy"], evidenceDir:values["evidence-dir"]};
}

export function assertSelection(options) {
  if (options?.model !== MODEL || options.provider !== PROVIDER ||
      (options.purpose !== undefined && options.purpose !== "compaction")) deny();
}

export function assertLexical(memory, stats) {
  if (memory?.ranking !== "LOCAL_BM25" || stats?.requested !== "lexical" ||
      stats.ordering !== "NONE" || stats.current !== false ||
      ["dense_hits","bm25_hits","scored","parents","admitted"].some(k => stats[k] !== 0) ||
      stats.reader?.keep_models || stats.timings !== undefined || stats.parent_channels?.length ||
      [...memory.evidence,...memory.wiki].some(x => Object.hasOwn(x,"atlas_rank"))) deny();
  return memory;
}

// Check resolved entries, including plugin identity. Never evaluate the !!js expressions in a dump.
export function verifyEntries(rows, allowed) {
  const configs = new Map();
  for (const row of rows) {
    if (configs.has(row.id)) deny();
    configs.set(row.id,row);
  }
  for (const expected of flashProfile()) {
    const actual = configs.get(expected.id);
    if (expected.disabled) {
      if (actual?.disabled !== true) deny();
      continue;
    }
    const suffix = expected.id === "llm-deepseek" ? "llm-deepseek-api-key" : expected.id;
    if (!actual || actual.disabled === true || actual.name !== "@deepseek-ai/dsh-" + suffix) deny();
    for (const [key,value] of Object.entries(expected.config)) {
      if (!isDeepStrictEqual(actual.config?.[key],value)) deny();
    }
    if (actual.config?.modelPolicies?.length) deny();
  }
  const plugin = configs.get("cairn-recall");
  if (plugin?.name !== "cairn-dsh" || plugin.disabled === true ||
      plugin.config?.preset !== "flash" || plugin.config.retrieval !== "lexical" ||
      plugin.config.details !== true) deny();
  for (const row of rows) {
    if (row.disabled === true || row === plugin) continue;
    if (row.id === "include" && row.name === "cordis:include") continue;
    if (allowed.get(row.id) !== row.name) deny();
  }
}

function hostEntries(binary) {
  const host = createRequire(binary);
  const yaml = host("yaml");
  const allowed = new Map();
  for (const name of ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-headless"]) {
    if (host(name + "/package.json").version !== DSH_VERSION) deny();
    const doc = yaml.parseDocument(readFileSync(host.resolve(name + "/cordis.patch.yml"), "utf8"));
    if (doc.errors.length) deny();
    for (const patch of doc.toJS()) {
      for (const row of patch.insert ?? []) allowed.set(row.id,row.name);
    }
  }
  return allowed;
}

export function verifyDump(binary, dump) {
  const yaml = createRequire(binary)("yaml");
  const doc = yaml.parseDocument(dump);
  if (doc.errors.length) deny();
  verifyEntries(doc.toJS(),hostEntries(binary));
}

export function guardStream(options, next, check) {
  assertSelection(options);
  check();
  return next();
}

export function guardFlash(ctx, config, binary) {
  // Recheck the active profile on each request, including compression without an agent step.
  const version = JSON.parse(readFileSync(join(dirname(dirname(binary)), "package.json"),"utf8"));
  let allowed;
  const check = () => {
    if (version.name !== "@deepseek-ai/dsh" || version.version !== DSH_VERSION) deny();
    flashOptions(config);
    allowed ??= hostEntries(binary);
    verifyEntries([...ctx.fiber.entry.loader.entries()].map(entry => entry.options),allowed);
  };
  ctx.on("llm/stream", (options,next) => guardStream(options,next,check), {prepend:true});
  ctx.on("agent/pre-step", (input,next) => {
    assertSelection(input.modelSelection);
    check();
    return next();
  }, {prepend:true});
}
