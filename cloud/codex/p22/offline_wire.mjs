/** Schema checks for unbilled fixtures, including abstentions. No network. */
import {readFileSync} from "node:fs";
import {inspect} from "../../../evaluation/development/flash/pilot/transport.mjs";
const {body, tools, task, first, display, expected} = JSON.parse(readFileSync(0,"utf8"));
if (/\/workspace\/|\.git\/config|Bearer |\/run\/secrets|PRIVATE KEY|YARD_SPEC/i.test(body)) {
  throw new Error("Unexpected material");
}
// Reuse the shared request/content schema. P2.2 permits an empty display on
// abstention. Check the first message and the display on every turn here.
const seen=inspect(body,{tools},"main",2);
const messages=JSON.parse(body).messages;
if (Boolean(seen.recall)!==display || seen.recall>4096 ||
    seen.delivered.length!==expected || !messages.length ||
    (first && (!messages.every(m=>m.role==="user" && m.content.every(c=>c.type==="text")) ||
       !messages.some(m=>m.content.some(c=>c.text.includes(task)))))) {
  throw new Error("Unexpected observation");
}
process.stdout.write(JSON.stringify({tools:seen.tools, delivered:seen.delivered.length}));
