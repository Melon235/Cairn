import assert from "node:assert/strict";
import test from "node:test";
import { addLabels, baseline, observeCheck } from "../verification.mjs";
import { render } from "../index.mjs";

const selector = "tests/test_example.py::test_one";
const target = { runner: "pytest", path: "tests/test_example.py", symbol: "test_one", action: "RUN" };
const memory = { head: "a".repeat(40), revision: "b".repeat(40), minimum: [target], wiki: [],
  evidence: [{ tests: [target] }], rules: [] };
function state(data = memory) {
  return { cwd: "/checkout", exposed: true, ...baseline(data) };
}
function run(s, command, exitCode = 0, text = "1 passed", extra = {}) {
  return observeCheck(s, "shell", { arguments: { command } },
    { value: { exitCode, stdout: { text }, ...extra } });
}

test("a fixed minimum survives absent retrieval, exploratory tests and selector mistakes", () => {
  const empty = { ...memory, evidence: [] };
  assert.match(render(empty), /minimum.*baseline/);
  const s = state(empty);
  assert.equal(run(s, "pytest tests/test_other.py::test_two").scope, "exploratory");
  assert.equal(run(s, "pytest tests/test_example.py").scope, "exploratory");
  assert.equal(run(s, "python -m pytest " + selector, 0, "1 passed", { cwd: "/other" }).scope,
    "exploratory");
  for (const command of ["echo pytest " + selector, "pytest " + selector + "; true",
    "pytest --collect-only " + selector, "pytest " + selector + " | cat"]) {
    assert.equal(run(s, command), undefined);
  }
  assert.equal(s.minimum.M1, "NOT_RUN");
});

test("separate invalid commands, assertion failures, blocked or incomplete runs and pass signals", () => {
  const s = state();
  const cmd = ".venv/bin/python -m pytest -q " + selector;
  for (const [code, output, status] of [
    [5, "no tests ran", "INVALID_COMMAND"],
    [4, "ERROR: not found", "INVALID_COMMAND"],
    [1, "AssertionError: wrong", "ASSERTION_FAILED"],
    [1, "Missing dependency", "EXECUTION_FAILED"],
    [0, "1 passed, 1 skipped", "INCOMPLETE"],
    [0, "", "INCOMPLETE"],
    [0, "1 passed", "PASS_SIGNAL"],
  ]) {
    const row = run(s, cmd, code, output);
    assert.equal(row.status, status);
    assert.equal(row.scope, "minimum");
    assert.deepEqual(row.links, [{ref: "M1"}, {ref: "E1", check: 1}]);
    assert.equal(s.minimum.M1, status);
    assert.doesNotMatch(JSON.stringify(row), /test_example|\\.venv|AssertionError|wrong|dependency/);
  }
  observeCheck(s, "write", {}, {});
  assert.equal(s.minimum.M1, "RECHECK");
  run(s, cmd);
  run(s, "script input");
  assert.equal(s.minimum.M1, "RECHECK");
  assert.equal(run(s, cmd, null, "", { timedOut: true }).status, "BLOCKED");
  run(s, cmd + " tests/test_extra.py", 0, "2 passed");
  assert.equal(s.minimum.M1, "INCOMPLETE");
});

test("stale or incomplete inventory is never discharged and advice stays advisory", () => {
  const cmd = "pytest " + selector;
  const s = state({ ...memory, minimum: [
    { ...target, action: "REVIEW_SOURCE" }, { ...target, expected_count: 2 },
  ] });
  run(s, cmd);
  assert.deepEqual(s.minimum, { M1: "REVIEW_SOURCE", M2: "INCOMPLETE" });
  const advice = state({ ...memory, minimum: [] });
  assert.equal(run(advice, cmd).scope, "suggested");
  assert.deepEqual(advice.minimum, {});
});

test("exact dotted unittest selectors preserve assertion and label failures", () => {
  const t = { ...target, runner:"unittest", symbol:"InvoiceTests.test_total" };
  const s = state({ ...memory, minimum:[t], evidence:[{ tests:[t] }] });
  const cmd = "python -m unittest -q tests.test_example.InvoiceTests.test_total";
  assert.equal(run(s, cmd, 1, "AssertionError: 5 != 4").status, "ASSERTION_FAILED");
  assert.equal(run(s, cmd, 1, "Failed to import test module: tests").status, "INVALID_COMMAND");
  assert.equal(run(s, cmd, 0, "Ran 1 test\nOK (skipped=1)").status, "INCOMPLETE");
  assert.equal(run(s, cmd.replace(".test_total", ""), 0, "Ran 1 test\nOK").scope, "exploratory");
  const observed = run(s, cmd, 0, "Ran 1 test\nOK");
  assert.equal(s.minimum.M1, "PASS_SIGNAL");
  assert.deepEqual(observed.links, [{ref:"M1"}, {ref:"E1", check:1}]);
});

test("opt-in dotted check labels separate module overlap, exact method and invalid selectors", () => {
  const test = { ...target, runner:"unittest", path:"tests/invoices/test_credit.py", symbol:"Cap.test_zero" };
  const s = state({ ...memory, minimum:[test], evidence:[{tests:[test]}] });
  const cmd = "check invoices.test_credit.Cap.test_zero";
  assert.equal(run(s, cmd), undefined);
  Object.assign(s, {checkLabels:true, modules:[{ref:"E1", path:test.path}], alias:() => "anonymous"});
  for (const arg of ["invoices", "invoices.test_credit.Cap"]) {
    const suite = run(s, "check " + arg, 0, "Ran 18 tests\nOK\n");
    assert.equal(suite.scope,"exploratory");
    assert.deepEqual(suite.moduleOverlaps, ["E1"]);
    assert.equal(s.minimum.M1, "NOT_RUN");
  }
  assert.deepEqual(run(s, "check invoices_extra").moduleOverlaps, []);
  assert.equal(run(s, cmd + " && true"), undefined);
  assert.equal(run(s, "check --verbosity 1"), undefined);
  assert.equal(run(s, "check", 1, "Usage: check <Django test label>").status, "INVALID_COMMAND");
  assert.equal(run(s, cmd, 1, "ERROR: Case (unittest.loader._FailedTest.Case)").status, "INVALID_COMMAND");
  const failed = run(s, cmd, 1, "", {stderr:{text:"FAIL: test_zero (invoices.test_credit.Cap.test_zero)\nFailure"}});
  assert.deepEqual(failed.failures, ["anonymous"]);
  assert.equal(failed.status, "ASSERTION_FAILED");
  assert.equal(failed.scope, "minimum");
  assert.equal(run(s, cmd, 0, "Ran 1 test\nOK\n").status, "PASS_SIGNAL");
  assert.equal(s.minimum.M1, "PASS_SIGNAL");
});

test("check labels are derived only for bounded, unambiguous host locators", () => {
  const method = { ...target, runner:"unittest", symbol:"Billing.test_total" };
  const data = { minimum:[method], evidence:[{tests:[target, { ...method, symbol:"x;trick" },
    { ...method, path:"different/test_example.py" }, {...method, action:"REVIEW_SOURCE"}]}] };
  const originalSize = Buffer.byteLength(JSON.stringify(data));
  assert.equal(addLabels(structuredClone(data), "tests", originalSize).minimum[0].check_label, undefined);
  assert.equal(addLabels(data).minimum[0].check_label, "test_example.Billing.test_total");
  assert.ok(data.evidence[0].tests.every(t => !t.check_label));
});
