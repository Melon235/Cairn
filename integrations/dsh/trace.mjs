/** Opt-in, turn-local metadata. No text, commands, paths, tool payloads or session ids on disk. */
import { createHash, createHmac, randomBytes, randomUUID } from "node:crypto";
import { closeSync, openSync, realpathSync, statSync, writeFileSync } from "node:fs";
import { isAbsolute, join, relative, resolve, sep } from "node:path";

import { host, view } from "./retrieval.mjs";
import { measure } from "./context.mjs";
import { reviewPins, trackSources } from "./sources.mjs";
import { baseline, observeCheck, simple } from "./verification.mjs";

const digest = /^[a-f0-9]{64}$/;
const kinds = new Set(["BUSINESS_RULE", "ENGINEERING_CONVENTION", "IMPLEMENTATION_FACT",
  "ARCHITECTURE_DECISION", "DOMAIN_CONCEPT", "LESSON"]);
const metrics = ["inputTokens", "outputTokens", "totalTokens", "cacheReadTokens", "cacheWriteTokens"];
const groups = { R: "rules", E: "evidence", W: "wiki", D: "more" };

function fingerprint(content) {
  if (content?.length !== 1 || content[0].type !== "text" || typeof content[0].text !== "string") return;
  return createHash("sha256").update(content[0].text).digest("hex");
}

function inProject(cwd, path) {
  const rel = relative(cwd, path);
  return !isAbsolute(rel) && rel !== ".." && !rel.startsWith(".." + sep);
}

export function startFile(dir, cwd, prefix = "cairn") {
  if (!isAbsolute(dir)) throw new Error("Absolute trace directory required");
  const path = realpathSync(dir);
  const stats = statSync(path);
  if (path !== resolve(dir) || inProject(realpathSync(cwd), path) || !stats.isDirectory() ||
      stats.uid !== process.getuid() || (stats.mode & 0o077)) {
    throw new Error("Use a private trace directory outside the project");
  }
  const filename = prefix + "-" + randomUUID() + ".jsonl";
  const fd = openSync(join(path, filename), "wx", 0o600);
  let seq = 0, closed = false;
  return {
    filename,
    record(event, data) {
      if (closed) return;
      writeFileSync(fd, JSON.stringify({ schema: 1, seq: ++seq, event, ...data }) + "\n");
    },
    close() {
      if (!closed) closeSync(fd);
      closed = true;
    },
  };
}

function index(memory, cwd) {
  const entries = [], byPath = new Map(), modules = [];
  const salt = randomBytes(32);
  const alias = (type, value) => createHmac("sha256", salt).update(type).update("\0")
    .update(value).digest("hex").slice(0, 24);
  for (const [prefix, key] of Object.entries(groups)) {
    for (const [position, item] of (memory[key] ?? []).entries()) {
      const ref = prefix + (position + 1);
      const version = prefix === "W" ? item.page_version : item.version;
      if (typeof version !== "string" || !digest.test(version)) throw new Error("Missing version");
      // Exact version plus ordinal identifies the evidence without publishing a title or a path.
      const kind = prefix === "W" || item.kind === "WIKI" ? "WIKI" : kinds.has(item.kind) ? item.kind : "OTHER";
      const files = [];
      if (prefix === "E") {
        for (const test of item.tests ?? []) modules.push({ref, path:test.path});
        if (kind === "IMPLEMENTATION_FACT") {
          for (const [, paths] of (item.text ?? "").matchAll(/^[a-f0-9]{12} .* \| tests touched: (.+)$/gm)) {
            for (const path of paths.split(", ")) modules.push({ref,path});
          }
        }
      }
      const intents = (item.intents ?? []).filter(n => Number.isInteger(n) && n > 0 && n <= 6);
      const atlasRank = Number.isSafeInteger(item.atlas_rank) ? item.atlas_rank : undefined;
      // Section names may contain private labels. Resolve only against this exact published version.
      const section = typeof item.section_id === "string" ? createHash("sha256")
        .update(version).update("\0").update(item.section_id).digest("hex") : undefined;
      const references = (item.references ?? []).map(source =>
        entries.find(e => e.version === source.record_version)?.ref).filter(Boolean);
      entries.push({ ref, kind, version, section, files, intents, atlasRank, references, locatorOnly:item.locator_only || undefined });
      for (const [i, path] of (item.sources ?? []).entries()) {
        if (typeof path !== "string") continue;
        const file = resolve(cwd, path);
        if (!inProject(cwd, file)) continue;
        files.push(alias("file", file));
        if (!byPath.has(file)) byPath.set(file, []);
        byPath.get(file).push({ ref, source: i + 1 });
      }
    }
  }
  return { entries, byPath, alias, modules, ...baseline(memory) };
}

function operation(exec, result) {
  const args = exec.arguments ?? {};
  const value = result.value ?? {};
  const outcome = result.isError ? "error" : "completed";
  switch (exec.name) {
    case "read":
    case "write":
    case "edit":
      return { kind: exec.name === "read" ? "read" : "write",
        paths: [value.path ?? args.file_path], outcome };
    case "str_replace_editor":
      return { kind: args.command === "view" ? "read" : "write", paths: [args.path], outcome };
    case "apply_patch": {
      const ops = value.operations ?? [];
      return { kind: "write", paths: ops.filter(op => op.status === "completed")
        .flatMap(op => [op.path, op.destination]),
        outcome: !result.isError && (value.cancelled || ops.some(op => op.status !== "completed"))
          ? "partial" : outcome };
    }
    case "cairn_read":
      return { kind: "detail", paths: [], outcome };
    case "grep":
    case "glob":
      return { kind: "search", paths: [], outcome };
    case "bash":
      // Shell success is not proof of a read, edit, passing test or bug detection.
      return { kind: "shell", paths: [], outcome: result.isError ? "error" :
        value.timedOut || value.aborted || value.signal ? "interrupted" :
          !Number.isInteger(value.exitCode) ? "unknown" : value.exitCode === 0 ? "zero" : "nonzero" };
    default:
      return { kind: "other", paths: [], outcome };
  }
}

function observeTool(state, exec, result, display) {
  const { kind, paths, outcome } = operation(exec, result);
  const links = [], files = new Set();
  if (state.exposed && outcome !== "error") {
    if (kind === "detail") {
      const item = state.entries.find(i => i.ref === exec.arguments?.ref);
      if (item) {
        const rendered = fingerprint(result.content);
        if (rendered && exec.parent === undefined) {
          state.pending.set(exec.callId, { ref: item.ref, rendered });
        }
        links.push({ ref: item.ref });
      }
    }
    for (const path of new Set(paths)) {
      if (typeof path !== "string") continue;
      const absolute = resolve(state.cwd, path);
      if (!inProject(state.cwd, absolute)) continue;
      files.add(state.alias("file", absolute));
      links.push(...state.byPath.get(absolute) ?? []);
    }
  }
  if (kind === "write" && !result.isError) {
    for (const {ref, test} of state.tests) {
      if (state.minimum[ref] && paths.some(p => typeof p === "string" &&
          resolve(state.cwd, p) === resolve(state.cwd, test.path))) state.minimum[ref] = "REVIEW_SOURCE";
    }
  }
  const check = observeCheck(state, kind, exec, result);
  if (exec.parent === undefined) {
    state.tools.set(exec.callId, kind);
    if (exec.callId) state.carry.set(exec.callId, {
      operation: state.carry.size + 1, kind, emitted: state.request, requests: 0, bytes: 0,
    });
  }
  const shown = (result.content ?? []).reduce((n, block) =>
    n + (block.type === "text" ? Buffer.byteLength(block.text) : 0), 0);
  state.record("tool", { request: state.request, kind, outcome, files: [...files], links, display, shown, check });
}

function observeAssistant(state, { message, usage }) {
  const cited = new Set();
  if (state.exposed) {
    for (const block of message?.content ?? []) {
      if (block.type !== "text") continue;
      for (const [, ref] of block.text.matchAll(/\[C:([REWD][1-9]\d{0,2})\]/g)) {
        if (state.entries.some(e => e.ref === ref) && (ref[0] !== "D" || state.opened.has(ref))) cited.add(ref);
      }
    }
  }
  const tokens = {};
  for (const key of metrics) {
    if (Number.isSafeInteger(usage?.[key]) && usage[key] >= 0) tokens[key] = usage[key];
  }
  state.record("assistant", { request: state.request, cited: [...cited], tokens });
}

/** Lifecycle and message identity come from the installed dsh, never from tool text. */
export function observe(ctx, dir, metrics, config = {}) {
  if (dir === undefined) return;
  const sessions = new Map();
  function finish(session, complete, reason) {
    const state = sessions.get(session.id);
    if (!state || state.session !== session) return;
    sessions.delete(session.id);
    const terminal = ["completed", "aborted", "error", "blocked", "max-tokens"].includes(reason)
      ? reason : "unknown";
    // Attribute repeated carriage to a specific display without exporting a call ID.
    const heaviest = [...state.carry.values()].filter(item => item.requests)
      .sort((a, b) => b.bytes - a.bytes || a.operation - b.operation).slice(0, 5);
    reviewPins(state);
    if (state.track && Object.values(state.minimum).includes("PASS_SIGNAL")) {
      const final = state.track.current();
      for (const [ref, status] of Object.entries(state.minimum)) {
        const observed = state.passedAt.get(ref);
        if (status === "PASS_SIGNAL" && (!observed?.stable ||
            final.production !== observed.production || final.tests !== observed.tests)) {
          state.minimum[ref] = "RECHECK";
        }
      }
    }
    try { state.record("end", { complete, terminal, minimum: state.minimum, heaviest }); }
    finally { state.close(); }
  }
  ctx.on("agent/disposed", ({ agent }) => finish(agent.session, false));
  ctx.on("session/event", (session, event) => {
    const state = sessions.get(session.id);
    if (state?.session !== session) return;
    if (event.type === "assistant/message") observeAssistant(state, event.data);
    if (event.type === "turn/end") finish(session, true, event.data?.reason?.kind);
  });
  ctx.on("tools/execute", async (exec, next) => {
    const session = exec.agent?.session;
    const state = sessions.get(session?.id);
    if (!state || state.session !== session || exec.name !== "bash") return next();
    const parsed = simple(exec.arguments?.command, state.checkLabels);
    if (!parsed) return next();
    reviewPins(state);
    const finishCheck = state.track?.start(parsed);
    try { return await next(); }
    finally {
      if (finishCheck) state.snapshots.set(exec.callId, finishCheck());
      reviewPins(state);
    }
  });
  ctx.on("tools/result", (exec, result) => {
    const session = exec.agent?.session;
    const state = sessions.get(session?.id);
    if (state && state.session === session) observeTool(state, exec, result, metrics?.get(exec));
  });
  ctx.on("llm/stream", (options, next) => {
    const state = sessions.get(options.sessionId);
    if (state && !options.purpose) {
      const included = !!state.id && !!state.rendered && options.messages.some(m =>
        m.id === state.id && m.source?.kind === "cairn-recall" && fingerprint(m.content) === state.rendered);
      state.exposed ||= included;
      const details = new Set();
      for (const message of options.messages) {
        if (message.role !== "tool") continue;
        const display = state.carry.get(message.toolCallId);
        if (display && display.last !== state.request + 1) {
          const size = message.content.reduce((n, block) =>
            n + (block.type === "text" ? Buffer.byteLength(block.text) : 0), 0);
          display.requests++;
          display.bytes += size;
          display.first ??= state.request + 1;
          display.last = state.request + 1;
        }
        const detail = state.pending.get(message.toolCallId);
        if (detail && fingerprint(message.content) === detail.rendered) {
          details.add(detail.ref);
          state.opened.add(detail.ref);
        }
      }
      const context = measure(options, state.tools, state.previous);
      state.previous = context.sizes;
      state.record("request", { request: ++state.request, included, details: [...details], pressure: metrics?.get(options), ...context });
    }
    return next();
  });
  return (session, cwd, memory, message) => {
    finish(session, false);
    const indexed = index(memory, cwd);
    const file = startFile(dir, cwd);
    try {
      const ranking = ["LOCAL_BM25", "ATLAS_DENSE+LOCAL_BM25", "ATLAS_BGE+LOCAL_BM25", "ATLAS_RRF+LOCAL_BM25"].includes(memory.ranking)
        ? memory.ranking : "unknown";
      file.record("recall", {
        head: memory.head, revision: memory.revision, items: indexed.entries, minimum: indexed.minimum,
        ranking, retrieval: memory[host], partial: memory.partial === true, degraded: !!memory.degraded?.length,
        bytes: Buffer.byteLength(JSON.stringify(memory[view] ?? memory)),
        readerBytes: Buffer.byteLength(JSON.stringify(memory)),
        indexed: /^[a-f0-9]{40}$/.test(memory.indexed) ? memory.indexed : undefined,
      });
      sessions.set(session.id, { ...file, ...indexed, cwd, id: message?.id, request: 0,
        tools: new Map(), carry: new Map(), opened: new Set(), pending: new Map(),
        rendered: fingerprint(message?.content),
        checkLabels: config.checkLabels === true, testsRoot: config.roots?.tests, snapshots: new Map(),
        track: config.roots && trackSources(cwd, config.roots, indexed.alias),
        exposed: false, session });
    } catch (error) {
      file.close();
      throw error;
    }
  };
}
