/** Bound replay of old successful tool displays using dsh's own append-only surface protocol. */
import { createHash } from "node:crypto";

export const digest = text => createHash("sha256").update(text).digest("hex");
export const textOnly = content => content?.length === 1 && content[0].type === "text"
  ? content[0].text : undefined;
const bytes = text => Buffer.byteLength(text, "utf8");

export function budgets({stepBytes = 16384, historyBytes = 49152} = {}) {
  for (const [key, value, min, max] of [
    ["stepBytes", stepBytes, 2048, 262144], ["historyBytes", historyBytes, 4096, 1048576],
  ]) {
    if (!Number.isSafeInteger(value) || (value !== 0 && (value < min || value > max))) {
      throw new Error(key + " must be 0 or " + min + ".." + max);
    }
  }
  return {stepBytes, historyBytes};
}

export function expendable(exec, result, text) {
  if (exec.name !== "bash") return ["read","glob","grep"].includes(exec.name);
  // Unknown commands, test evidence, diagnostics and edits stay pinned.
  const command = exec.arguments?.command;
  const value = result.value;
  if (value?.exitCode !== 0 || value.aborted || value.signal || value.timedOut ||
      typeof command !== "string" || /[\r\n;&|<>`$]/.test(command)) return false;
  const basic = /^(?:(?:cat|head|tail|nl|wc|ls|grep|rg)\s|git (?:show|log|grep|ls-files|status)\s)/;
  const lines = /^sed -n (['"]?)\d+(?:,\d+)?p\1 [\w./-]+$/;
  return (basic.test(command) || lines.test(command)) &&
    !/\b(?:failed|error|warning|traceback|assertionerror|tests? ran|tests? passed)\b/i.test(text);
}

async function archive(ctx, session, entry, message) {
  const store = ctx.get?.("spillStore");
  const sessionId = session.header?.id;
  if (!store || !sessionId) return;
  try {
    const ref = entry.recovery ?? await store.saveText({
      owner: {sessionId},
      source: {kind:"tool",toolName:entry.name,callId:message.toolCallId,label:"result"},
      suggestedName: entry.name + "-history.txt",
      content: textOnly(message.content),
    });
    if (!ref?.locator || !ref.retrievalHint) return;
    entry.recovery = ref;
    const text = textOnly(message.content);
    const header = entry.name === "read" ? text.match(/^<path>[^\n]{1,240}<\/path>\n/)?.[0] : "";
    const notice = (header ?? "") + "[Cairn: older " + entry.name +
      " result. Full display: " + ref.locator + ". " + ref.retrievalHint + "]";
    if (bytes(notice) < entry.size / 2) return notice;
  } catch { /* Retain the original when recovery is unavailable. */ }
}

export async function compact(ctx, state, step, turn, signal, limit, freezeMessage) {
  const {session, displays} = state;
  if (!limit || !displays.size || !session.surface?.nodes) return;
  const rows = [];
  let total = 0;
  for (const seq of session.surface.nodes) {
    const event = session.eventAt(seq);
    if (event?.type !== "tool/result" || event.data.turn !== turn || event.data.error) continue;
    const id = event.data.message?.toolCallId;
    const entry = displays.get(id);
    if (!entry) continue;
    const original = session.deriveEventMessage(event);
    const text = textOnly(original?.content);
    if (!text || original.role !== "tool" || original.isError || original.source?.callId !== id ||
        original.toolCallId !== id || digest(text) !== entry.hash) continue;
    total += entry.size;
    // Never shrink results of the last two steps or something not yet sent twice.
    if (!entry.notice && event.data.step < step - 2 && entry.sent >= 2) rows.push({seq,event,original,entry});
  }
  if (total <= limit) return;
  const stats = {before:total, after:total, replaced:0, unavailable:0, limit};
  const meter = ctx.get?.("tokenMeter");
  if (!meter?.estimateMessage || !freezeMessage) {
    stats.unavailable = rows.length;
    return stats;
  }
  // Use hysteresis so an old prompt prefix does not change at every small append.
  for (const {seq,event,original,entry} of rows) {
    if (stats.after <= Math.floor(limit * 0.65) || signal.aborted) break;
    const text = await archive(ctx, session, entry, original);
    if (!text) { stats.unavailable++; continue; }
    if (signal.aborted || !session.surface.nodes.includes(seq)) break;
    // Same ordered event pair as the native dsh tool-result pruner. All
    // prior events, tool ids, metadata, results and assistant blocks survive.
    const message = freezeMessage({...original,content:[{type:"text",text}]});
    session.append("compaction/prune", {
      shadowedRange:{start:seq,end:seq}, shadowedSeqs:[seq],
      shadowedTokenCount:meter.estimateMessage(original),
    });
    session.append("tool/result", {...event.data,message}, {
      surfaceOp:{op:"replace",startSeq:seq,endSeq:seq}, sourceEventSeqs:[seq],
    });
    // The recovery notice still costs bytes on every later request. Include
    // it in subsequent pressure measurements, but never prune it a second time.
    displays.set(original.toolCallId, {notice:true, sent:0, size:bytes(text), hash:digest(text)});
    stats.after -= entry.size - bytes(text);
    stats.replaced++;
  }
  return stats;
}
