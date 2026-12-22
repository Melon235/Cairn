/** Opt-in source fingerprints. Only the turn-local aliases leave memory. */
import { createHash } from "node:crypto";
import { closeSync, constants, fstatSync, lstatSync, openSync, readFileSync, readdirSync, realpathSync } from "node:fs";
import { join, relative, resolve } from "node:path";

export function validateRoots(source, tests = "tests") {
  for (const root of [source, tests]) {
    if (typeof root !== "string" || root.length > 1024 ||
        !root.split("/").every(s => /^[a-zA-Z0-9_][\w.-]*$/.test(s))) throw new Error("Invalid source or test root");
  }
  if ((tests + "/").startsWith(source + "/") || (source + "/").startsWith(tests + "/")) {
    throw new Error("Overlapping roots");
  }
  return { source, tests };
}

// No unbounded reads of special files or links. Only digest bytes stay in memory.
function fileDigest(file, remaining = 2 * 1024 * 1024) {
  if (realpathSync(file) !== file || !lstatSync(file).isFile()) throw new Error();
  const fd = openSync(file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const meta = fstatSync(fd, {bigint:true});
    if (!meta.isFile() || meta.size > 2097152n || meta.size > remaining) throw new Error();
    const data = readFileSync(fd);
    if (meta.ctimeNs !== fstatSync(fd, {bigint:true}).ctimeNs || data.length !== Number(meta.size)) throw new Error();
    return { digest:createHash("sha256").update(data).digest(), size:data.length };
  } finally { closeSync(fd); }
}

// Direct editing tools are not the only way a test can change. Recheck even if
// full-tree tracking is disabled. An unreadable pin cannot support a pass.
export function reviewPins(state) {
  const current = new Map();
  for (const {ref, test} of state.tests) {
    if (!state.minimum[ref] || state.minimum[ref] === "REVIEW_SOURCE") continue;
    try {
      const file = resolve(state.cwd, test.path);
      if (relative(state.cwd, file) !== test.path || test.path.startsWith("../")) throw new Error();
      if (!current.has(file)) current.set(file, fileDigest(file).digest.toString("hex"));
      if (current.get(file) === test.content_sha256) continue;
    } catch { /* Unavailable or changed source requires review. */ }
    state.minimum[ref] = "REVIEW_SOURCE";
  }
}

// No project imports, external commands, symlink traversal or bytecode. A missing,
// oversized or unstable tree is unknown, never an empty, unchanged fingerprint.
function inventory(cwd, root, alias) {
  const names = new Set(), digest = createHash("sha256");
  let remaining = 256 * 1024 * 1024, count = 0;
  function visit(dir, depth) {
    const folder = resolve(cwd, dir);
    if (depth > 48 || realpathSync(folder) !== folder) throw new Error();
    for (const entry of readdirSync(folder, { withFileTypes: true }).sort((a,b) =>
      a.name < b.name ? -1 : a.name > b.name ? 1 : 0)) {
      if (++count > 32768 || entry.isSymbolicLink()) throw new Error();
      const path = join(dir, entry.name);
      if (entry.isDirectory()) {
        if (!["__pycache__", ".git", ".venv", "node_modules"].includes(entry.name)) visit(path, depth + 1);
        continue;
      }
      if (!entry.name.endsWith(".py")) continue;
      if (!entry.isFile()) throw new Error();
      const info = fileDigest(join(cwd, path), remaining);
      remaining -= info.size;
      names.add(path);
      digest.update(path).update("\0").update(info.digest);
    }
  }
  try {
    visit(root, 0);
    return { names, id:alias("tree", digest.digest()) };
  } catch { return; }
}

function origin(parsed, tests, current, start) {
  if (!current || !start || !parsed.selectors.length) return "unknown";
  const classes = new Set();
  for (const label of parsed.selectors) {
    let found = false;
    for (const path of current.names) {
      const file = parsed.runner === "django" ? path.slice(tests.length + 1) : path;
      const module = file.slice(0,-3).replaceAll("/",".");
      const matches = parsed.runner === "pytest" ? label.split("::")[0] === file
        : label === module || label.startsWith(module + ".") || module.startsWith(label + ".");
      if (matches) {
        found = true;
        classes.add(start.names.has(path) ? "existing" : "new");
      }
    }
    if (!found) return "unknown";
  }
  return classes.size === 1 ? classes.values().next().value : "mixed";
}

export function trackSources(cwd, roots, alias) {
  const { source, tests } = validateRoots(roots.source, roots.tests);
  const initial = inventory(cwd, tests, alias);
  function current() {
    return {production:inventory(cwd, source, alias)?.id, tests:inventory(cwd, tests, alias)?.id};
  }
  function start(parsed) {
    const before = inventory(cwd, source, alias);
    const suite = inventory(cwd, tests, alias);
    const selectionOrigin = origin(parsed, tests, suite, initial);
    return () => {
      const after = current();
      const stable = !!before && !!suite && before.id === after.production && suite.id === after.tests;
      return { stable, selectionOrigin, production: before?.id, tests: suite?.id };
    };
  }
  return { start, current };
}
