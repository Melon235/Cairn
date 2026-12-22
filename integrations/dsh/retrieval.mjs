/** Versioned host contract. Counters and local version pins need not enter the prompt. */
export const host = Symbol("cairn-dsh-host");
export const view = Symbol("cairn-dsh-display");
const decisions = new Set(["auto", "lexical", "vector", "atlas-required", "atlas-local"]);
const reasons = new Set(["INDEX_LAG", "INDEX_UNAVAILABLE", "ATLASRAG_MAINTENANCE",
  "INSUFFICIENT_EVIDENCE", "RERANKER_DEGRADED", "ATLAS_NOT_CONFIGURED", "ATLAS_CONFIG_INCOMPLETE",
  "WIKI_UNAVAILABLE"]);
const rankings = {NONE:"LOCAL_BM25", DENSE:"ATLAS_DENSE+LOCAL_BM25", RRF:"ATLAS_RRF+LOCAL_BM25", RERANKER:"ATLAS_BGE+LOCAL_BM25"};

export function policy(retrieval, legacy) {
  if (legacy && retrieval !== undefined) throw new Error("Choose --retrieval or --atlas-local");
  const mode = legacy ? "atlas-local" : retrieval ?? "auto";
  if (!decisions.has(mode)) throw new Error("Expected --retrieval auto, vector, atlas-required or lexical");
  return mode;
}

function stats(value, counts, flags) {
  return value && Object.keys(value).length === counts.length + flags.length &&
    counts.every(key => Number.isSafeInteger(value[key]) && value[key] >= 0) &&
    flags.every(key => typeof value[key] === "boolean");
}

function parentFlow(data, memory) {
  if (data.parent_flow === undefined) return true; // previous format 2
  const states = new Set(["NOT_ELIGIBLE", "QUERY_GUARD", "NO_POSITIVE_SIGNAL", "SEMANTIC_LIMIT",
    "RANK_LIMIT", "PACK_LIMIT", "DUPLICATE", "NO_LOCATOR"]);
  const shown = new Map([...memory.evidence, ...memory.wiki]
    .filter(item => item.atlas_rank).map(item => [item.atlas_rank,
      item.shared_with ? "SHARED" : item.locator_only ? "LOCATOR" : "VISIBLE"]));
  return Array.isArray(data.parent_flow) && data.parent_flow.length === data.parents &&
    data.parent_flow.every((entry, index) => entry && Object.keys(entry).length === 3 &&
      typeof entry.lexical === "boolean" &&
      (data.parent_channels[index].reranked ? ["POSITIVE","NONPOSITIVE"].includes(entry.signal) :
        entry.signal === "UNSCORED") &&
      (shown.has(index + 1) ? shown.get(index + 1) === entry.state : states.has(entry.state)));
}

function metrics(data) {
  const {reader, timings} = data;
  const resident = reader?.gpu_idle_seconds !== undefined;
  const fields = ["ordinal", "wall_ms", "history_reused", ...(resident ? ["gpu_idle_seconds"] : [])];
  if (reader !== undefined && (!stats(reader, fields, ["keep_models"]) ||
      (resident && (!reader.keep_models || reader.gpu_idle_seconds < 1 || reader.gpu_idle_seconds > 60)) ||
      reader.ordinal === 0 || reader.history_reused > 4096 || (reader.ordinal === 1 && reader.history_reused) ||
      (reader.keep_models && data.requested === "lexical"))) return false;
  if (timings === undefined) return !reader || data.ordering === "NONE";
  return data.requested !== "lexical" && stats(timings,
    ["embedding_load_ms", "reranker_load_ms", "search_ms", "ranking_ms", "parents_ms", "worker_ms", "total_ms"],
    ["reused_worker", "embedding_reused", "reranker_reused", ...(resident ? ["gpu_resident"] : [])]) &&
    (!resident || timings.gpu_resident) &&
    (!(timings.embedding_reused || timings.reranker_reused) || (timings.reused_worker && reader?.keep_models)) &&
    (!timings.reused_worker || reader?.ordinal > 1);
}

function route(data) {
  const {requested, ordering, parents, current, reasons, dense_hits, bm25_hits, scored, timings} = data;
  if (ordering === "NONE") {
    return !parents && !dense_hits && !bm25_hits && !current &&
      (requested === "lexical" || (["auto", "atlas-local"].includes(requested) && reasons.length > 0));
  }
  if (!parents || (!current && !reasons.length)) return false;
  if (ordering === "DENSE") {
    return (requested === "auto" || (requested === "vector" && current)) &&
      dense_hits >= parents && !bm25_hits && !scored && !reasons.includes("RERANKER_DEGRADED") &&
      data.parent_channels.every(item => item.dense && !item.bm25 && !item.reranked) &&
      !timings?.reranker_load_ms && !timings?.reranker_reused;
  }
  if (requested === "atlas-required") return current && ordering === "RERANKER" && dense_hits && scored;
  return requested === "atlas-local" && (ordering === "RRF"
    ? !scored && reasons.includes("RERANKER_DEGRADED") : ordering === "RERANKER" && scored);
}

function protection(data, memory, limit) {
  if (data.entry_limit !== limit || (limit !== undefined &&
      (!Number.isInteger(limit) || limit < 0 || limit > 8 || memory.evidence.length > limit ||
       memory.more?.length))) return false;
  const rows = data.lexical_protection;
  if (rows === undefined) return limit === undefined; // older format 2
  const seen = new Set();
  return Array.isArray(rows) && rows.length <= 6 && rows.every(row => {
    if (!row || Object.keys(row).length !== 2 || !["PATH", "SYMBOL"].includes(row.reason) ||
        !Number.isSafeInteger(row.position) || row.position < 0 || row.position > memory.evidence.length ||
        seen.has(row.position)) return false;
    if (!row.position) return true;
    seen.add(row.position);
    return memory.evidence[row.position - 1].kind === "IMPLEMENTATION_FACT";
  });
}

export function unpack(result, requested, entryLimit) {
  const { format, memory, display, retrieval: data } = result ?? {};
  const selected = Array.isArray(memory?.evidence) && Array.isArray(memory?.wiki)
    ? [...memory.evidence, ...memory.wiki].filter(e => Object.hasOwn(e, "atlas_rank"))
      .map(e => e.atlas_rank) : null;
  const valid = format === 2 && data?.requested === requested && decisions.has(requested) &&
    metrics(data) && typeof data.current === "boolean" && Object.hasOwn(rankings, data.ordering) &&
    memory?.ranking === rankings[data.ordering] &&
    Array.isArray(data.reasons) && data.reasons.every(reason => reasons.has(reason)) &&
    JSON.stringify(data.reasons) === JSON.stringify(memory.degraded ?? []) &&
    ["dense_hits","bm25_hits","scored","parents","admitted","task_bytes","query_bytes"].every(key =>
      Number.isSafeInteger(data[key]) && data[key] >= 0) &&
    data.parents <= 5 && data.scored <= data.parents && data.admitted <= data.parents &&
    Array.isArray(data.parent_channels) && data.parent_channels.length === data.parents &&
    data.parent_channels.every(item => item && Object.keys(item).length === 3 &&
      ["dense", "bm25", "reranked"].every(key => typeof item[key] === "boolean")) &&
    data.parent_channels.filter(item => item.reranked).length === data.scored &&
    data.parent_channels.filter(item => item.dense).length <= data.dense_hits &&
    data.parent_channels.filter(item => item.bm25).length <= data.bm25_hits &&
    selected?.length === data.admitted && new Set(selected).size === selected.length &&
    parentFlow(data, memory) && protection(data, memory, entryLimit) &&
    selected.every(rank => Number.isSafeInteger(rank) && rank >= 1 && rank <= data.parents) &&
    (!data.current || (!data.reasons.length && memory.indexed === memory.revision && memory.indexed)) &&
    route(data);
  if (!valid || !display || !["rules", "minimum", "links", "entries", "ranking", "degraded", "partial"]
    .every(key => JSON.stringify(memory[key]) === JSON.stringify(display[key])) ||
    !["evidence", "wiki", "more"].every(key =>
      (memory[key] ?? []).length === (display[key] ?? []).length &&
      (memory[key] ?? []).every((item, i) => {
        const visible = display[key][i];
        return visible.title === item.title && visible.section_id === item.section_id &&
          (key !== "wiki" || (visible.authority === false && visible.body === item.body)) &&
          (key !== "evidence" || (visible.kind === item.kind && visible.text === item.text && visible.locator_only === item.locator_only &&
            visible.shared_with === item.shared_with && visible.shared_revision === item.shared_revision &&
            (item.shared_revision === undefined || (item.shared_with &&
              typeof item.shared_revision === "string" && /^[a-f0-9]{12}$/.test(item.shared_revision))) &&
            (item.shared_with === undefined || (item.locator_only === true &&
              typeof item.shared_with === "string" && /^E[1-9]$/.test(item.shared_with) &&
              Number(item.shared_with.slice(1)) <= i)) &&
            JSON.stringify(visible.static_call) === JSON.stringify(item.static_call) &&
            JSON.stringify(visible.conditions) === JSON.stringify(item.conditions) &&
            JSON.stringify(visible.exceptions) === JSON.stringify(item.exceptions)));
      }))) throw new Error("Cairn host retrieval contract mismatch");
  Object.defineProperty(memory, view, {value:display});
  const { current, ordering, dense_hits, bm25_hits, parents, scored, admitted, reasons: warnings } = data;
  Object.defineProperty(memory, host, {
    value: { requested, current, ordering, dense_hits, bm25_hits, parents, scored, admitted, reasons: warnings,
      parent_channels:data.parent_channels, task_bytes:data.task_bytes, query_bytes:data.query_bytes,
      ...(data.parent_flow ? {parent_flow:data.parent_flow} : {}),
      ...(data.lexical_protection ? {lexical_protection:data.lexical_protection} : {}),
      ...(entryLimit === undefined ? {} : {entry_limit:entryLimit}),
      ...(data.reader ? {reader:data.reader} : {}), ...(data.timings ? {timings:data.timings} : {}) },
  });
  return memory;
}
