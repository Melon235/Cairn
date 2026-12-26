// Loaded before the unchanged Yard meter. This process has no provider key,
// external route or fallback fetch. Only a per-position Unix socket is used.
import {readFileSync} from "node:fs";
import {request} from "node:http";
import {ENDPOINT} from "../../../evaluation/development/flash/multifile/metered.mjs";

const spec = JSON.parse(readFileSync(process.env.YARD_SPEC, "utf8"));
const local = spec.transport === "loopback";
if (process.env.DEEPSEEK_API_KEY || process.env.NODE_OPTIONS ||
    (local ? !spec.synthetic : spec.transport !== "official" || spec.synthetic)) {
  throw new Error("Invalid Cloud transport");
}
const route = local ? "http://127.0.0.1:" + spec.port + "/anthropic/v1/messages" : ENDPOINT;
const socketPath = spec.channel;
let number = 0;
globalThis.fetch = async (url, options) => {
  const headers = new Headers(options.headers);
  const ref = headers.get("x-api-key");
  if (String(url) !== route || options.method !== "POST" || options.redirect !== "error" ||
      headers.get("anthropic-version") !== "2023-06-01" ||
      (local ? ref !== "synthetic-loopback-only" : ref !== spec.grant) ||
      !/^[a-f0-9]{64}$/.test(spec.grant) || typeof options.body !== "string" ||
      Buffer.byteLength(options.body) > 131072) throw new Error("Rejected relay");
  return new Promise((resolve, reject) => {
    const req = request({socketPath, path: "/messages", method: "POST", agent: false,
      signal: options.signal, headers: {
        "x-yard-grant": spec.grant, "x-yard-sequence": String(++number),
        "content-length": Buffer.byteLength(options.body)
      }}, res => {
      const chunks = [];
      let size = 0;
      res.on("error", reject);
      res.on("data", part => {
        size += part.length;
        if (size > 4194304) res.destroy(new Error("Oversized response"));
        else chunks.push(part);
      });
      res.on("end", () => resolve(new Response(Buffer.concat(chunks), {
        status: res.statusCode, headers: {"content-type": res.headers["content-type"] || ""}
      })));
    });
    req.on("error", reject);
    req.end(options.body);
  });
};
