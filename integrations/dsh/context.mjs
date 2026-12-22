/** Bound eligible native-tool displays. Never replace a tool value or rewrite prior turns. */
import { budgets, compact, digest as hash, expendable, textOnly } from "./history.mjs";

const eligible = new Set(["read", "grep", "glob", "bash"]);
const bytes = text => Buffer.byteLength(text, "utf8");

function page(text, value, cap) {
  const { lines, offset, totalLines } = value ?? {};
  if (!Array.isArray(lines) || !lines.length || !Number.isSafeInteger(offset) ||
      !Number.isSafeInteger(totalLines)) return;
  const header = text.match(/^<path>[^\n]*<\/path>\n<type>file<\/type>\n<content>\n/)?.[0];
  if (!header) return;
  let used = bytes(header) + 150;
  const kept = [];
  for (const line of lines) {
    if (line.number !== offset + kept.length || typeof line.text !== "string") return;
    const row = line.number + ": " + line.text + "\n";
    used += bytes(row);
    if (used > cap) break;
    kept.push(row);
  }
  const prefix = header + kept.join("");
  if (!kept.length || !text.startsWith(prefix)) return;
  const next = offset + kept.length;
  const suffix = "\n[Cairn: " + offset + "-" + (next - 1) + " of " + totalLines +
    " lines. Continue with read offset=" + next + " and limit.]\n</content>";
  if (bytes(prefix + suffix) <= cap) return prefix + suffix;
}

function clip(text, budget, tail = false) {
  const data = Buffer.from(text);
  if (data.length <= budget) return text;
  let index = tail ? data.length - budget : budget;
  while ((data[index] & 0xc0) === 0x80) index += tail ? 1 : -1;
  return (tail ? data.subarray(index) : data.subarray(0, index)).toString("utf8");
}

async function preview(ctx, exec, text, cap) {
  // A transient session-owned spill is dsh's own recovery path, never the trace file.
  const store = ctx.get?.("spillStore");
  const owner = exec.agent?.session.header?.id;
  if (!store || !owner) return;
  try {
    const ref = await store.saveText({
      owner: { sessionId: owner },
      source: { kind: "tool", toolName: exec.name, callId: exec.callId, label: "result" },
      suggestedName: exec.name + ".txt",
      content: text,
    });
    if (!ref?.locator || !ref.retrievalHint) return;
    const notice = "\n[Cairn: preview of " + bytes(text) + " bytes. Full display: " +
      ref.locator + ". " + ref.retrievalHint + "]\n";
    const free = cap - bytes(notice);
    if (free < 512) return;
    const head = clip(text, Math.floor(free * 0.3));
    const tail = clip(text, Math.floor(free * 0.5), true);
    const middle = text.slice(head.length, text.length - tail.length);
    const important = [];
    let left = free - bytes(head) - bytes(tail);
    for (const match of middle.matchAll(/^.*(?:FAILED|ERROR\b|AssertionError|Traceback|not found|no tests ran).*$/gim)) {
      if (left <= 1) break;
      const line = clip(match[0], left - 1) + "\n";
      important.push(line);
      left -= bytes(line);
    }
    return {text:head + notice + important.join("") + tail, recovery:ref};
  } catch {
    return; // Unrecoverable truncation would be worse than a visible overrun.
  }
}

function remember(map, key, value, capacity = 128) {
  if (map.size >= capacity && !map.has(key)) map.delete(map.keys().next().value);
  map.set(key, value);
}

export function limitDisplays(ctx, toolBytes = 8192, config = {}, freezeMessage) {
  const {stepBytes, historyBytes} = budgets(config);
  if (!Number.isSafeInteger(toolBytes) || toolBytes < 2048 || toolBytes > 65536) {
    throw new Error("toolBytes must be 2048..65536");
  }
  const sessions = new Map();
  const metrics = new WeakMap();
  function get(session) {
    let state = sessions.get(session.id);
    if (!state || state.session !== session) {
      state = { session, reads:new Map(), visible:new Map(), skipped:new Set(),
        displays:new Map(), batch:new Set() };
      sessions.set(session.id, state);
    }
    return state;
  }
  ctx.on("session/event", (session, event) => {
    if (event.type === "turn/end") sessions.delete(session.id);
    if (event.type !== "assistant/message" || !stepBytes) return;
    const state = get(session);
    state.batch = new Set((event.data.message?.content ?? [])
      .filter(b => b.type === "tool-call" && eligible.has(b.name)).map(b => b.id));
  });
  if (historyBytes && freezeMessage) ctx.on("agent/pre-step", async (input, next) => {
    const decision = await next();
    const {agent,step,turn,signal} = input;
    const state = sessions.get(agent.session.id);
    if (state && state.session === agent.session && step > 1 && !signal.aborted && decision.kind !== "reject") {
      state.pressure = await compact(ctx, state, step, turn, signal, historyBytes, freezeMessage);
    }
    return decision;
  }, { prepend:true });
  ctx.on("agent/disposed", ({ agent }) => { sessions.delete(agent.session.id); });
  ctx.on("llm/stream", (request, next) => {
    const state = sessions.get(request.sessionId);
    if (state && !request.purpose) {
      if (state.pressure) {
        metrics.set(request, state.pressure);
        state.pressure = undefined;
      }
      state.visible.clear();
      // An old read may no longer be available after dsh compaction.
      for (const message of request.messages) {
        if (message.role !== "tool") continue;
        const hit = state.reads.get(message.toolCallId);
        const saved = state.displays.get(message.toolCallId);
        const text = (hit || saved) && textOnly(message.content);
        if (!text) continue;
        const shown = hash(text);
        if (hit && shown === hit.rendered) {
          state.visible.set(hit.full, Math.max(hit.window, state.visible.get(hit.full) ?? 0));
        }
        if (saved && shown === saved.hash) saved.sent++;
      }
      for (const full of state.skipped) if (!state.visible.has(full)) state.skipped.delete(full);
    }
    return next();
  });
  ctx.on("tools/post-execute", async (exec, result, next) => {
    const decision = await next();
    const session = exec.agent?.session;
    if (!session || decision.kind !== "accept" || Object.hasOwn(decision, "value") ||
        exec.parent !== undefined || result.isError || !eligible.has(exec.name) ||
        exec.signal?.aborted) return decision;
    const text = textOnly(decision.content ?? result.content);
    if (!text) return decision;
    const before = bytes(text);
    const state = get(session);
    const allow = expendable(exec, result, text);
    const share = stepBytes && state.batch.has(exec.callId) && allow
      ? Math.max(1024, Math.floor(stepBytes / state.batch.size)) : toolBytes;
    const cap = Math.min(toolBytes, share);
    let output, recovery, action = "kept";
    const full = allow && before > 512 ? hash(JSON.stringify([exec.name,
      exec.name === "read" ? null : exec.arguments, text])) : undefined;
    if (full) {
      if (state.visible.get(full) >= cap && !state.skipped.has(full)) {
        output = exec.name === "read"
          ? "[Cairn: identical read already in this context. Repeat once for the window, or narrow offset/limit.]"
          : "[Cairn: identical " + exec.name + " result already in this context. " +
            (exec.name === "bash" ? "Exit 0. " : "") + "Repeat once to show again.]";
        state.skipped.add(full);
        action = "repeat";
      } else {
        state.skipped.delete(full);
        if (exec.name === "read" && before > cap) {
          output = page(text, result.value, cap);
          if (output) action = "page";
        }
      }
    }
    if (before > cap && !output) {
      const saved = await preview(ctx, exec, text, cap);
      output = saved?.text;
      recovery = saved?.recovery;
      action = output ? "preview" : "unavailable";
    }
    if (exec.signal?.aborted) return decision;
    const after = output ? bytes(output) : before;
    if (full && action !== "repeat" && action !== "unavailable") {
      remember(state.reads, exec.callId, {
        full, rendered: hash(output ?? text), window:output ? cap : toolBytes,
      });
    }
    if (historyBytes && allow && exec.callId && after >= 1024 && action !== "unavailable") {
      remember(state.displays, exec.callId, {
        sent:0, hash:hash(output ?? text), size:after, name:exec.name, recovery,
      }, 1024);
    }
    metrics.set(exec, { action, before, after, ...(cap < toolBytes ? {stepShare:cap} : {}) });
    return output ? { ...decision, content: [{ type: "text", text: output }] } : decision;
  }, { prepend: true });
  return metrics;
}

/** Count text at llm/stream, before vendor encoding. Other blocks stay uninspected. */
export function measure(request, tools, previous = {}) {
  const sizes = { system: bytes(request.system ?? ""), schemas: bytes(JSON.stringify(request.tools ?? [])),
    recall: 0, user: 0, assistant: 0, developer: 0, arguments: 0,
    read: 0, write: 0, search: 0, shell: 0, detail: 0, other: 0 };
  let unmeasured = 0;
  for (const message of request.messages) {
    const group = message.role === "tool" ? tools.get(message.toolCallId) ?? "other" :
      message.role === "user" && message.source?.kind === "cairn-recall" ? "recall" :
        ["system", "developer", "assistant", "user"].includes(message.role) ? message.role : "other";
    for (const block of message.content) {
      if (block.type === "text") sizes[group] += bytes(block.text);
      else if (block.type === "tool-call") sizes.arguments += bytes(block.arguments);
      else unmeasured++;
    }
  }
  const delta = {};
  for (const [key, size] of Object.entries(sizes)) {
    const diff = size - (previous[key] ?? 0);
    if (diff) delta[key] = diff;
  }
  return { sizes, delta, unmeasured };
}
