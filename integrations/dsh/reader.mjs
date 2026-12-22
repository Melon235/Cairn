/** A fresh connection per read. The foreground server is explicitly supplied by the owner. */
import { lstatSync, realpathSync } from "node:fs";
import { createConnection } from "node:net";
import { dirname, isAbsolute } from "node:path";

const cap = 131072;
export const turn = Symbol("cairn-reader-turn");

export function validate(address, mode) {
  if (typeof address !== "string" || !isAbsolute(address) || address.includes("\0") ||
      Buffer.byteLength(address) > 107 || !["lexical", "auto", "vector", "atlas-required"].includes(mode)) {
    throw new Error("Expected a private absolute --reader-socket and an explicit policy or auto");
  }
  return address;
}

function privateSocket(address, cwd) {
  const parent = lstatSync(dirname(address));
  const endpoint = lstatSync(address);
  return realpathSync(address) === address && !address.startsWith(realpathSync(cwd) + "/") &&
    parent.isDirectory() && parent.uid === process.getuid() && !(parent.mode & 0o077) &&
    endpoint.isSocket() && endpoint.uid === process.getuid() && (endpoint.mode & 0o777) === 0o600;
}

export async function exchange(address, cwd, command, signal, input, retrieval, grant, Failure) {
  validate(address, retrieval);
  const data = Buffer.from(JSON.stringify({ protocol:1, command, cwd, retrieval, input, turn:grant }));
  if (data.length > cap) throw new Failure();
  signal?.throwIfAborted();
  try {
    if (!privateSocket(address, cwd)) throw new Failure();
    const message = await new Promise((resolve, reject) => {
      const channel = createConnection({ path:address, signal });
      const timer = setTimeout(() => channel.destroy(new Failure()), retrieval === "lexical" ? 60000 : 220000);
      let received = 0;
      const chunks = [];
      channel.once("connect", () => channel.end(data));
      channel.on("data", block => {
        received += block.length;
        if (received > cap) channel.destroy(new Failure());
        else chunks.push(block);
      });
      channel.once("error", reject);
      channel.once("close", () => {
        clearTimeout(timer);
        reject(new Failure());
      });
      channel.once("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    });
    signal?.throwIfAborted();
    const response = JSON.parse(message);
    if (response?.ok !== true) throw new Failure(JSON.stringify(response?.error));
    const result = response.result;
    if (command === "dsh-recall") {
      if (!/^[0-9a-f]{32}$/.test(response.turn) || !result?.retrieval?.reader) throw new Failure();
      Object.defineProperty(result, turn, {value:response.turn});
    }
    return result;
  } catch (error) {
    signal?.throwIfAborted();
    throw error instanceof Failure ? error : new Failure();
  }
}
