"""Paired Django session measurements. Inputs are tool metadata and test events only."""

from collections import Counter


def checked(check):
    return (
        "status" in check
        and check.get("code") == check.get("code_end")
        and check.get("tests") == check.get("tests_end")
        and check.get("code") is not None
        and check.get("tests") is not None
    )


def actionable(events, retired):
    return {
        key: value
        for key, value in events.items()
        if key not in retired
        and value
        not in ("pass", "skip", "expected", "error:ImportError", "error:ModuleNotFoundError")
        and not key.startswith(("unittest.loader.", "unittest.suite."))
    }


def observations(checks, required, retired, session, new_ids):
    """Reconcile IDs on the actual submission. Never splice passes from different trees."""
    minimum = set(required) - set(retired)
    assert minimum
    valid = [r for r in checks if checked(r)]
    failed = {}
    seen = set()
    repeated = 0
    invalid = retired_only = 0
    final = {}
    ever = set()
    problems = {}
    for i, row in enumerate(valid):
        events = row["events"]
        if not events or all(k.startswith("unittest.loader.") for k in events):
            invalid += 1
            continue
        key = row["code"], row["tests"], tuple(row["labels"])
        repeated += int(key in seen)
        seen.add(key)
        ever.update(events)
        errors = actionable(events, retired)
        if row["status"] and not errors:
            if any(k in events and events[k].startswith("fail:") for k in retired):
                retired_only += 1
            else:
                invalid += 1
        if errors and row["status"] == 1:
            problems.update(errors)
            if row["code"] != session["code_start"]:
                later = [r["code"] for r in valid[i + 1 :]] + [session["code_end"]]
                if any(v != row["code"] for v in later):
                    failed.setdefault(row["code"], row["at_call"])
        if (row["code"], row["tests"]) == (session["code_end"], session["tests_end"]):
            final.update(events)
    # Missing self-check evidence cannot be converted to a zero rework count.
    countable = any(
        actionable(r["events"], retired) or any(v == "pass" for v in r["events"].values())
        for r in valid
    )
    passed = {k for k, v in final.items() if v == "pass"}
    return {
        "required": len(minimum),
        "ever_observed": len(minimum & ever),
        "observed_at_delivery": len(minimum & final.keys()),
        "passed_at_delivery": len(minimum & passed),
        "minimum_met": minimum <= passed,
        "new_test_ids": len(new_ids),
        "new_observed": len(new_ids & ever),
        "new_passed_at_delivery": len(new_ids & passed),
        "new_complete": bool(new_ids) and new_ids <= passed,
        "invalid_or_unclassified": invalid,
        "retired_only": retired_only,
        "stable_checks": len(valid),
        "unstable_or_partial": len(checks) - len(valid),
        "exact_repeats": repeated,
        "distinct_failed_tests": len(problems),
        "failure_types": dict(Counter(problems.values())),
        "corrected_rework": len(failed) if countable else None,
        "corrected_failure_calls": list(failed.values()),
    }


def self_test():
    session = dict(code_start="start", code_end="final", tests_end="t")
    ids = {"base.test", "base.retired"}
    retired = ["base.retired"]
    added = {"extra.test"}

    def row(code, tests="t", status=0, **outcomes):
        return dict(
            code=code,
            code_end=code,
            tests=tests,
            tests_end=tests,
            status=status,
            labels=["base"],
            events=outcomes,
            at_call=1,
        )

    def summary(*rows):
        return observations(rows, ids, retired, session, added)

    first = row("v1", status=1, **{"base.test": "fail:AssertionError"})
    skip = row("final", status=1, **{"base.retired": "fail:AssertionError"})
    new = row("final", **{"extra.test": "pass"})
    ok = row("final", **{"base.test": "pass"})
    assert not summary()["minimum_met"] and summary()["corrected_rework"] is None
    assert not summary(row("v1", **{"base.test": "pass"}), new)["minimum_met"]
    assert not summary(row("final", "other", **{"base.test": "pass"}))["minimum_met"]
    assert not summary(ok, first | {"code": "final", "code_end": "final"})["minimum_met"]
    assert not summary(ok | {"tests_end": "changed"})["minimum_met"]
    assert summary(first, first, skip, ok, new)["corrected_rework"] == 1
    assert summary(skip, ok, new)["minimum_met"] and summary(skip, ok, new)["new_complete"]
    assert summary(skip, ok)["retired_only"] == 1
    assert summary(skip, ok)["corrected_rework"] == 0
    assert summary(row("v1", status=1), ok)["corrected_rework"] == 0
    assert (
        summary(row("v1", status=1, **{"base.test": "error:ImportError"}), ok)[
            "corrected_rework"
        ]
        == 0
    )
    assert (
        summary(
            row("v1", status=1, **{"unittest.loader._FailedTest.module": "error:ValueError"})
        )["corrected_rework"]
        is None
    )
    assert (
        summary(row("start", status=1, **{"base.test": "fail:AssertionError"}), ok)[
            "corrected_rework"
        ]
        == 0
    )
    assert (
        summary(first | {"tests": "old", "tests_end": "old"}, first, ok)["corrected_rework"]
        == 1
    )
    assert (
        summary(row("final", "t0", status=1, **{"extra.test": "fail:AssertionError"}), new)[
            "corrected_rework"
        ]
        == 0
    )


if __name__ == "__main__":
    self_test()
    print("Coverage, revision, missing-evidence, retired-only and deduplication checks passed.")
