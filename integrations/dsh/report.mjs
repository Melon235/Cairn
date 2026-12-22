/** Offline aggregation of one private trace. Path overlap and citations are separate signals. */
import { readFileSync, realpathSync, lstatSync } from "node:fs";
import { fileURLToPath } from "node:url";

function add(totals, values) {
  for (const [key, n] of Object.entries(values)) {
    if (!Number.isSafeInteger(n) || n < 0) throw new Error("Invalid counter");
    totals[key] = (totals[key] ?? 0) + n;
  }
}

export function summarize(rows) {
  const initial = rows[0];
  if (initial?.event !== "recall" || rows.some((r, i) => r.schema !== 1 || r.seq !== i + 1 ||
      (i !== 0 && r.event === "recall") || (i + 1 !== rows.length && r.event === "end"))) {
    throw new Error("Expected one contiguous trace");
  }
  const items = new Map(initial.items.map(({ref, version, section, kind, atlasRank, intents, references, locatorOnly}) =>
    [ref, { ref, version, section, kind, atlasRank, intents, references, locatorOnly,
      atlasChannels: initial.retrieval?.parent_channels?.[atlasRank - 1],
      atlasFlow: initial.retrieval?.parent_flow?.[atlasRank - 1], reads: [], writes: [],
      details: [], detailRequests: [], tests: [], moduleOverlaps: [], citations: [] }]));
  const context = { requests: 0, included: 0, includedRequests: [], bytesAcrossRequests: Object.create(null),
    largestGrowth: null, usageRows: 0, tokens: Object.create(null), usageCoverage: Object.create(null),
    unmeasuredBlocks: 0, exactTotalTokens: null };
  const totals = new Set(), selections = new Set(), failedCases = new Set();
  const verification = { byStatus: Object.create(null), byScope: Object.create(null),
    unchangedReruns: 0, byOrigin: Object.create(null), unknownFailureIds: 0, minimumCount: Object.keys(initial.minimum).length };
  const displays = { before: 0, after: 0, actions: Object.create(null), shared:0,
    history: {pressure:0,replaced:0,removedBytes:0,unavailable:0,stillOver:0} };
  const checks = [], followups = [], failures = new Map();
  const lastSelection = new Map();
  let lastWrite = 0;
  for (const row of rows) {
    const req = row.request;
    if (row.event === "request") {
      if (req !== ++context.requests) throw new Error("Missing request");
      if (row.included) {
        context.included++;
        context.includedRequests.push(req);
      }
      for (const ref of row.details ?? []) items.get(ref).detailRequests.push(req);
      if (row.pressure) {
        const {before,after,replaced,unavailable,limit} = row.pressure;
        add(displays.history, {pressure:1,replaced,removedBytes:before-after,unavailable,stillOver:Number(after>limit)});
      }
      add(context.bytesAcrossRequests, row.sizes);
      context.unmeasuredBlocks += row.unmeasured;
      const growth = Object.values(row.delta).reduce((a,b) => a + b, 0);
      if (req > 1 && growth > (context.largestGrowth?.bytes ?? 0)) {
        context.largestGrowth = { request: req, bytes: growth, bySource: row.delta };
      }
    }
    if (row.event === "assistant") {
      for (const ref of row.cited) items.get(ref).citations.push(req);
      if (Object.keys(row.tokens).length) context.usageRows++;
      add(context.tokens, row.tokens);
      for (const key of Object.keys(row.tokens)) add(context.usageCoverage, { [key]: 1 });
      if (row.tokens.totalTokens !== undefined && req >= 1 && req <= context.requests) totals.add(req);
    }
    if (row.event !== "tool") continue;
    if (row.display) {
      const { action, before, after } = row.display;
      add(displays, { before, after });
      if (row.display.stepShare) displays.shared++;
      add(displays.actions, { [action]: 1 });
    }
    if (row.kind === "write" && ["completed", "partial"].includes(row.outcome)) lastWrite = req;
    for (const hit of row.links) {
      const target = items.get(hit.ref);
      if (row.kind === "detail") target.details.push(req);
      if (row.kind === "read") target.reads.push({ request: req, source: hit.source });
      if (row.kind === "write") target.writes.push({ request: req, source: hit.source });
    }
    const check = row.check;
    if (!check) continue;
    const { status, scope, selection, links } = check;
    add(verification.byStatus, { [status]: 1 });
    add(verification.byScope, { [scope]: 1 });
    if (selection) selections.add(selection);
    if (status === "ASSERTION_FAILED") {
      if (!check.failures?.length) verification.unknownFailureIds++;
      for (const id of check.failures ?? []) failedCases.add(id);
    }
    for (const ref of check.moduleOverlaps ?? []) items.get(ref)?.moduleOverlaps.push(req);
    const { sources } = check;
    add(verification.byOrigin, { [sources?.selectionOrigin ?? "unknown"]: 1 });
    checks.push({ request: req, status, scope, runner: check.runner, count: check.count, sources,
      refs: links.map(l => l.ref), failedIds: check.failures?.length });
    for (const {ref, check: index} of links) {
      items.get(ref)?.tests.push({ request: req, index, status });
    }
    if (!selection) continue;
    const prior = lastSelection.get(selection);
    if (sources?.stable && prior?.stable && sources.production === prior.production &&
        sources.tests === prior.tests) verification.unchangedReruns++;
    lastSelection.set(selection, sources);
    const failed = failures.get(selection);
    if (failed) {
      const comparable = sources?.stable && failed.sources?.stable;
      const productionChanged = comparable ? sources.production !== failed.sources.production : null;
      const testsChanged = comparable ? sources.tests !== failed.sources.tests : null;
      const write = lastWrite > failed.request && lastWrite < req ? lastWrite : null;
      if (write || productionChanged || testsChanged) {
        followups.push({ failure: failed.request, write, rerun: req, status, productionChanged, testsChanged });
      }
    }
    if (status === "ASSERTION_FAILED") failures.set(selection, {request:req, sources});
    else failures.delete(selection);
  }
  const end = rows.at(-1);
  const closed = end.event === "end" && end.complete === true;
  displays.heaviest = end.event === "end" ? end.heaviest ?? null : null;
  if (closed && totals.size && totals.size === context.requests &&
      context.usageCoverage.totalTokens === context.requests && context.usageRows === context.requests) {
    context.exactTotalTokens = context.tokens.totalTokens;
  }
  verification.distinctSelections = selections.size;
  verification.distinctFailedNodeIds = failedCases.size;
  verification.minimumPassSignals = closed
    ? Object.values(end.minimum).filter(s => s === "PASS_SIGNAL").length : null;
  return {
    head: initial.head, revision: initial.revision, ranking: initial.ranking,
    retrieval: initial.retrieval, degraded: initial.degraded, partial: initial.partial,
    terminal: closed ? end.terminal : "incomplete", minimum: closed ? end.minimum : null,
    items: [...items.values()], context, displays, verification, checks, followups,
  };
}

export function readTrace(path) {
  const meta = path && lstatSync(path);
  if (!meta?.isFile() || meta.uid !== process.getuid() || (meta.mode & 0o077) || meta.size > 16 * 1024 * 1024) {
    throw new Error("Expected one private JSONL trace up to 16 MiB");
  }
  const rows = readFileSync(path, "utf8").trim().split("\n").map(JSON.parse);
  return summarize(rows);
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const result = readTrace(process.argv[2]);
  if (process.argv[3] === "--lookup") {
    const items = result.items.map(({ref, version, section}) => ({ ref, version, section }));
    console.log(JSON.stringify({head:result.head, revision:result.revision, items}));
  } else {
    if (process.argv.length !== 3) throw new Error("Expected a private trace and optional --lookup");
    console.log(JSON.stringify(result, null, 2));
  }
}
