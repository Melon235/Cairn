/** Reuse the sealed eight-request gate, redaction, usage and official endpoint checks. */
import "../pilot/transport.mjs";

// The transport has already validated, recorded and fully buffered the SSE
// response. Capture the terminal text before the host can transform it. The
// raw field exists only in the temporary sandbox and is hashed at settlement.
export function draft(sse) {
  const text=[];
  let stop;
  for (const line of sse.split(/\r?\n/)) {
    if (!line.startsWith("data:")) continue;
    const e=JSON.parse(line.slice(5));
    if (e.type==="message_delta" && e.delta?.stop_reason) stop=e.delta.stop_reason;
    if (e.type==="content_block_start" && e.content_block?.type==="text") text.push(e.content_block.text);
    if (e.type==="content_block_delta" && e.delta?.type==="text_delta") text.push(e.delta.text);
  }
  return stop==="tool_use" ? undefined : text.join("").trim();
}
const control=globalThis[Symbol.for("cairn.synthetic.measurement")];
if (control) {
  const guarded=globalThis.fetch;
  globalThis.fetch=async (...args)=>{
    const response=await guarded(...args);
    const value=draft(await response.clone().text());
    if (value!==undefined) control.record("draft",{value});
    return response;
  };
}
