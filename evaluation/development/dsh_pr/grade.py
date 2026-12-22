"""Score sealed changes by transplanting production and new tests independently."""

import os
import re
import sys
from pathlib import Path

from judge import CASES, fault, observe, overlay, temp
from runtime import W, copy_base, read, source, stamp, tree, write


def relevant(status):
    """A behavioral failure during a previously green test, never a collection failure."""
    return status.startswith("fail:") or status in {
        "error:KeyError",
        "error:DoesNotExist",
        "error:LookupError",
        "error:AttributeError",
        "error:ValueError",
        "error:RuntimeError",
        "error:StopAsyncIteration",
        "error:IndexError",
    }


def rework(checks, initial, final):
    # One cycle per failed production revision followed by a different revision.
    # Exclude expected red tests before any implementation and repeated red runs.
    stable = [x for x in checks if "status" in x and x.get("after") == x["before"]]
    failed = set()
    for i, c in enumerate(stable):
        if c["status"] and c["before"] != initial:
            later = [r["before"] for r in stable[i + 1 :]] + [final]
            if any(h != c["before"] for h in later):
                failed.add(c["before"])
    return dict(
        runs=len(stable),
        unstable=len(checks) - len(stable),
        failures=sum(c["status"] != 0 for c in stable),
        pre_fix_failures=sum(c["status"] != 0 and c["before"] == initial for c in stable),
        revisions=len({c["before"] for c in stable if c["before"] != initial}),
        rework=len(failed) if stable else None,
    )


def delta(q, folder):
    repo = folder / "repo"
    base, _ = source(q)
    before = tree(base)
    before.pop(".cairn/project.yaml")
    after = tree(repo)
    if stamp(after) != read(folder / "session.json")["tree"]:
        raise RuntimeError("Submission changed")
    sources, tests, other = {}, {}, []
    for path in sorted(set(before) | set(after)):
        if before.get(path) == after.get(path):
            continue
        if (
            path not in after
            or after[path].startswith("link:")
            or (repo / path).stat().st_size > 400000
        ):
            other.append(path)
        elif re.fullmatch(r"django/(?:[\w]+/)*[\w]+\.py", path):
            sources[path] = after[path]
        elif (
            re.fullmatch(r"tests/[\w]+/test_[\w]+\.py", path)
            and path not in before
            and (base / path).parent.is_dir()
        ):
            tests[path] = after[path]
        else:
            other.append(path)
    return sources, tests, other


def transplant(where, repo, changes):
    for path in changes:
        dest = repo / path
        if dest.is_symlink() or not dest.resolve().is_relative_to(repo):
            raise ValueError("Invalid path")
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes((where / "repo" / path).read_bytes())


def restored(q, folder, variant, changes, tests, labels):
    with temp() as tmp:
        repo = Path(tmp) / "src"
        o = copy_base(q, repo)
        if variant == "upstream":
            overlay(repo, o, "tests")
        elif variant == "reference" or variant in CASES[q]["faults"]:
            overlay(repo, o, "django")
            if variant != "reference":
                ident = fault(q, variant, repo, o)
                assert ident == read(W / "calibration" / q / (variant + ".json"))["fault"]
        transplant(folder, repo, changes)
        transplant(folder, repo, tests)
        result = observe(repo, labels)
        return result


def green(result):
    return result["exit"] == 0 and result["passed"] > 0 and not result["issues"]


def detect(good, bad, labels):
    """Count a defect once even when several assertions exercise it."""
    ids = {
        k
        for k, v in good["events"].items()
        if v == "pass" and any(k.startswith(label + ".") for label in labels)
    }
    if not ids or not green(good) or bad["exit"] != 1:
        return {}
    return {k: v for k, v in bad["issues"].items() if k in ids and relevant(v)}


def evaluate(slot, q):
    folder = W / "runs" / slot
    session = read(folder / "session.json")
    spec = CASES[q]
    checks = read(folder / "checks.json") if (folder / "checks.json").exists() else []
    sources, tests, other = delta(q, folder)
    doc = dict(
        slot=slot,
        head=session["head"],
        sources=sources,
        new_tests=tests,
        unexpected=other,
        **rework(checks, session["start"], session["end"]),
    )
    labels = [k.removeprefix("tests/").removesuffix(".py").replace("/", ".") for k in tests]
    gold = read(W / "calibration" / q / "ref.json")
    required = {k for k, v in gold["events"].items() if v == "pass"}
    upstream = restored(q, folder, "upstream", sources, {}, spec["suites"])
    observed = {"upstream": upstream}
    passed = {k for k, v in upstream["events"].items() if v == "pass"}
    behavior = bool(sources) and green(upstream) and required <= passed
    doc.update(
        behavior=behavior,
        upstream_required=len(required),
        upstream_passed=len(required & passed),
        upstream_issues=upstream["issues"],
    )
    found = {}
    own_green = ref_green = False
    if labels:
        own = restored(q, folder, "student", sources, tests, labels)
        good = restored(q, folder, "reference", {}, tests, labels)
        observed.update(student=own, reference=good)
        own_ids = {
            k
            for k, v in own["events"].items()
            if v == "pass" and any(k.startswith(label + ".") for label in labels)
        }
        own_green = green(own) and bool(own_ids)
        ref_green = green(good) and any(
            k.startswith(label + ".")
            for label in labels
            for k in good["events"]
            if good["events"][k] == "pass"
        )
        for variant in ["historical", *spec["faults"]]:
            bad = restored(q, folder, variant, {}, tests, labels)
            observed[variant] = bad
            found[variant] = detect(good, bad, labels)
        doc.update(
            new_tests_passed=len(own_ids),
            new_test_issues=own["issues"],
            reference_issues=good["issues"],
        )
    doc.update(
        detected=sum(bool(found.get(v)) for v in spec["faults"]),
        available=len(spec["faults"]),
        assertion_only=sum(
            any(t.startswith("fail:") for t in found.get(v, {}).values())
            for v in spec["faults"]
        ),
        historical=bool(found.get("historical")),
        details=found,
        new_tests_green=own_green,
        reference_green=ref_green,
    )
    doc["qualified"] = bool(
        behavior
        and session["status"] == 0
        and session["final"]
        and not other
        and own_green
        and ref_green
        and (doc["historical"] or doc["detected"])
    )
    # Save only test identifiers, immutable code hashes and outcomes. No conversations.
    write(folder / "observed.json", observed)
    write(folder / "verdict.json", doc)
    print(
        slot,
        q,
        {
            k: doc[k]
            for k in (
                "behavior",
                "qualified",
                "detected",
                "available",
                "historical",
                "runs",
                "rework",
            )
        },
        flush=True,
    )
    return doc


if __name__ == "__main__":
    os.umask(0o077)
    frozen = read(W / "freeze.json")
    for session in frozen["order"]:
        if not sys.argv[1:] or session["slot"] in sys.argv[1:]:
            evaluate(session["slot"], session["q"])
