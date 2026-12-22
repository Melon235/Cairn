/** Conservative shell observations. No command execution, durable arguments or pass certification. */
import { resolve } from "node:path";

export function baseline(memory) {
  const tests = [];
  const minimum = {};
  for (const [index, test] of (memory.minimum ?? []).entries()) {
    const ref = "M" + (index + 1);
    tests.push({ ref, test });
    minimum[ref] = test.action === "RUN" ? "NOT_RUN" : "REVIEW_SOURCE";
  }
  for (const [index, item] of memory.evidence.entries()) {
    const ref = "E" + (index + 1);
    for (const [n, test] of (item.tests ?? []).entries()) {
      tests.push({ ref, check: n + 1, test });
    }
  }
  return { tests, minimum, passedAt:new Map() };
}

export function simple(command, labels = false) {
  if (typeof command !== "string" || command.length > 4096 ||
      !/^[A-Za-z0-9_./ :\-]+$/.test(command)) return;
  const args = command.trim().split(/ +/);
  const launcher = args.shift().replace(/^(?:\.\/)?\.venv\/bin\//, "");
  let runner;
  if (labels && launcher === "check") {
    if (args.length > 64 || args.some(label => !/^[\w]+(?:\.[\w]+)*$/.test(label))) return;
    return { runner: "django", selectors: args };
  }
  if (launcher === "pytest") runner = "pytest";
  if (/^python(?:3(?:\.\d+)?)?$/.test(launcher) && args.shift() === "-m") {
    runner = args.shift();
    if (!["unittest", "pytest"].includes(runner)) return;
  }
  if (launcher === "node" && args.shift() === "--test") runner = "node_test";
  if (!runner) return;
  const selectors = [];
  for (const arg of args) {
    if (["-q", "-v", "-vv", "-x", "--quiet", "--verbose"].includes(arg)) continue;
    if (arg.startsWith("-")) return;
    selectors.push(arg.replace(/^\.\//, ""));
  }
  return { runner, selectors };
}

function djangoModule(path, root) {
  if (!path?.startsWith(root + "/") || !path.endsWith(".py")) return;
  return path.slice(root.length + 1, -3).replaceAll("/", ".");
}

function checkLabel(target, root) {
  if (target.runner !== "unittest") return;
  const module = djangoModule(target.path, root);
  if (!module || module.split(".").at(-1) === "__init__" ||
      !/^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$/.test(module) ||
      !/^[A-Za-z_]\w*\.test_\w+$/.test(target.symbol)) return;
  return module + "." + target.symbol;
}

// Add only safe data, never executable commands. The host must explicitly
// provide the dotted-label runner. Drop a hint before exceeding the JSON cap.
export function addLabels(memory, root = "tests", limit = 3800) {
  for (const test of [...memory.minimum ?? [], ...memory.evidence.flatMap(item => item.tests ?? [])]) {
    const label = checkLabel(test, root);
    if (!label || test.action === "REVIEW_SOURCE") continue;
    test.check_label = label;
    if (Buffer.byteLength(JSON.stringify(memory)) > limit) delete test.check_label;
  }
  return memory;
}

function match(target, runner, selectors, root) {
  const { path, symbol } = target;
  if (runner === "django" && target.runner === "unittest") {
    const label = checkLabel(target, root);
    return !!label && selectors.includes(label);
  }
  if (target.runner !== runner) return false;
  if (runner === "pytest") return selectors.includes(path + "::" + symbol.replaceAll(".", "::"));
  if (runner === "unittest") {
    return selectors.includes(path.replace(/\.py$/, "").replaceAll("/", ".") + "." + symbol);
  }
  // A file selector in node --test cannot establish which named test ran.
  return false;
}

function outcome(result, runner) {
  const v = result.value;
  if (result.isError || !v || v.signal || v.timedOut || v.aborted || v.stopped ||
      v.sandbox?.denied || !Number.isInteger(v.exitCode)) return { status: "BLOCKED" };
  if (v.stdout?.truncated || v.stderr?.truncated) return { status: "INCOMPLETE" };
  const text = (v.stdout?.text ?? "") + "\n" + (v.stderr?.text ?? "");
  if ((runner === "django" && /Usage: check |unittest\.loader\._FailedTest|Found 0 test\(s\)/.test(text)) ||
      (runner === "pytest" && [4, 5].includes(v.exitCode)) ||
      [126, 127].includes(v.exitCode) ||
      /no tests ran|no tests collected|file or directory not found|command not found|unrecognized arguments|Failed to import test module/i.test(text)) {
    return { status: "INVALID_COMMAND" };
  }
  if (v.exitCode !== 0) {
    if (v.exitCode === 1 && /AssertionError|^E\s+assert |^FAIL: |\bERR_ASSERTION\b/m.test(text)) {
      return { status: "ASSERTION_FAILED" };
    }
    return { status: "EXECUTION_FAILED" };
  }
  const count = runner === "pytest" ? text.match(/\b(\d+) passed\b/) :
    ["unittest","django"].includes(runner) ? text.match(/\bRan (\d+) tests?\b/) : text.match(/# pass (\d+)/);
  if (!count || !Number.isSafeInteger(Number(count[1])) || !Number(count[1]) ||
      /\b[1-9]\d* (?:skipped|xfailed|xpassed|deselected)|skipped=[1-9]|# skipped [1-9]/i.test(text)) {
    return { status: "INCOMPLETE" };
  }
  return { status: "PASS_SIGNAL", count: Number(count[1]) };
}

export function observeCheck(state, kind, exec, result) {
  if (!["shell", "write"].includes(kind)) return;
  const parsed = kind === "shell" && simple(exec.arguments?.command, state.checkLabels);
  if (!parsed) {
    // Unclassified shell actions may mutate the checkout. Never combine partial passes.
    for (const ref of Object.keys(state.minimum)) {
      if (state.minimum[ref] === "PASS_SIGNAL") state.minimum[ref] = "RECHECK";
    }
    return;
  }
  const { runner, selectors } = parsed;
  const cwd = result.value?.cwd ?? exec.arguments?.workdir ?? ".";
  const observed = outcome(result, runner);
  const sources = state.snapshots?.get(exec.callId);
  state.snapshots?.delete(exec.callId);
  const links = [], overlaps = new Set();
  const root = state.testsRoot ?? "tests";
  if (state.exposed && resolve(state.cwd, cwd) === state.cwd) {
    if (runner === "django") {
      for (const {ref, path} of state.modules ?? []) {
        const module = djangoModule(path, root);
        if (module && selectors.some(s => s === module || s.startsWith(module + ".") ||
            module.startsWith(s + "."))) overlaps.add(ref);
      }
    }
    for (const { ref, test, check } of state.tests) {
      if (!match(test, runner, selectors, root)) continue;
      links.push(check === undefined ? { ref } : { ref, check });
      if (state.minimum[ref] && state.minimum[ref] !== "REVIEW_SOURCE") {
        state.minimum[ref] = sources?.stable === false || selectors.length !== 1 ||
          (observed.status === "PASS_SIGNAL" && test.expected_count && observed.count !== test.expected_count)
          ? "INCOMPLETE" : observed.status;
        if (state.minimum[ref] === "PASS_SIGNAL") state.passedAt.set(ref, sources);
      }
    }
  }
  const scope = links.some(l => l.ref[0] === "M") ? "minimum" :
    links.length ? "suggested" : "exploratory";
  const details = {};
  if (state.alias) {
    details.selection = state.alias("selection", JSON.stringify([runner, resolve(state.cwd, cwd), selectors]));
    if (observed.status === "ASSERTION_FAILED") {
      const failures = new Set();
      const output = (result.value.stdout?.text ?? "") + "\n" + (result.value.stderr?.text ?? "");
      const pattern = runner === "pytest" ? /^FAILED\s+(\S+::\S+)/gm : /^FAIL: (.+)$/gm;
      for (const [, id] of output.matchAll(pattern)) {
        failures.add(state.alias("failure", id));
        if (failures.size === 32) break;
      }
      details.failures = [...failures];
    }
  }
  return { runner, scope, ...observed, links, moduleOverlaps:[...overlaps], sources, ...details };
}
