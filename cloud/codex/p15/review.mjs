// Independent validation in a clean subprocess, never in the credential holder.
import {readFileSync} from "node:fs";
import {inspectTrial} from "../../../evaluation/development/flash/construction/trial/meter.mjs";
import {parseUsage} from "../../../evaluation/development/flash/pilot/transport.mjs";
const item = JSON.parse(readFileSync(0, "utf8"));
const report = item.kind === "request" ?
  inspectTrial(item.body, item.spec, item.n) : parseUsage(item.body);
process.stdout.write(JSON.stringify(report));
