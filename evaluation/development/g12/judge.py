"""Calibrate on trusted history, or evaluate a single trusted, sealed delivery offline."""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from controls import variants
from material import BRIEFS, CASES, HERE, material, screen, sha, sources


class IncompleteRun(ValueError):
    """Preserve diagnostic output for independent failure attribution."""


def verify_cases(repo):
    assert list(BRIEFS) == list(CASES) and len(CASES) == 12
    screen.validate(repo, list(CASES.values()))


def save(path, data):
    with path.open("x") as f:
        json.dump(data, f, indent=2, ensure_ascii=False, sort_keys=True)
        f.write("\n")


def prepare(args):
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    os.umask(0o077)
    args.python = args.python.absolute()
    args.repo = args.repo.resolve()
    args.out = args.out.resolve()
    verify_cases(args.repo)
    args.out.mkdir(parents=True)


def check_run(args, q, files, label, overlay=None):
    result = screen.probe(args, q, label, files, overlay)
    result["sources"] = {name: sha(data) for name, data in (overlay or {}).items()}
    save(args.out / (q["id"] + "-" + label + ".json"), result)
    outcomes = result["outcomes"]
    expected = {
        k[:-3].replace("/", ".") + "::" + method
        for k, methods in q["selectors"].items()
        for method in methods
    }
    actual = {key.split("[")[0] for key in outcomes}
    if (
        not outcomes
        or expected != actual
        or set(outcomes.values()) - {"passed", "failure"}
        or result["exit"] != int("failure" in outcomes.values())
    ):
        raise IncompleteRun(
            (q["id"], label, result["exit"], expected - actual, set(outcomes.values()))
        )
    print(
        q["id"],
        label,
        result["exit"],
        len(outcomes),
        list(outcomes.values()).count("failure"),
        flush=True,
    )
    return outcomes


def calibrate(args):
    result = {}
    for ident in CASES:
        q, files = material(args.repo, ident)
        ref = sources(args.repo, ident)
        before = check_run(args, q, files, "start")
        after = check_run(args, q, files, "reference")
        isolated = check_run(args, q, files, "source_only", ref)
        assert set(before.values()) == {"passed", "failure"}
        assert (
            before.keys() == after.keys()
            and after == isolated
            and set(after.values()) == {"passed"}
        )
        assert all(
            "test_g12_" in name or "test_blind_" in name
            for name, v in before.items()
            if v == "failure"
        )
        assert any(
            "test_g12_" in name and status == "failure" for name, status in before.items()
        )
        assert any(
            "test_blind_" in name and status == "failure" for name, status in before.items()
        )
        controls = {}
        for label, expected, overlay in variants(args.repo, ident, ref, args.python):
            run = check_run(args, q, files, label, overlay)
            assert run.keys() == after.keys() and (run == after) == expected
            controls[label] = [k for k, v in run.items() if v == "failure"]
        assert all(
            ("test_g12_" in key or "test_blind_" in key)
            for group in controls.values()
            for key in group
        )
        result[ident] = dict(
            start=q["start"],
            reference=q["reference"],
            selectors=q["selectors"],
            tests={name: sha(data) for name, data in files.items()},
            start_outcomes=before,
            controls=controls,
        )
    save(args.out / "calibration.json", result)
    counts = [v for row in result.values() for v in row["start_outcomes"].values()]
    print(
        "calibrated", len(result), len(counts), counts.count("failure"), counts.count("passed")
    )


def grade(args):
    ident = args.case
    q, files = material(args.repo, ident)
    contract = json.loads((HERE / "calibration.json").read_bytes())[ident]
    assert q["start"] == contract["start"] and q["reference"] == contract["reference"]
    assert {name: sha(data) for name, data in files.items()} == contract["tests"]
    assert q["selectors"] == contract["selectors"]
    d = args.submission.resolve()
    record = json.loads((d / "delivery.json").read_bytes())
    import seal

    seal.verify(d, record)
    assert record["case"] == ident and record["start"] == q["start"]
    area = BRIEFS[ident]["area"] + "/"
    source = {}
    for name, h in record["files"].items():
        if name.startswith(area) and h is not None:
            assert name.endswith(".py") and ".." not in Path(name).parts
            path = d / "files" / name
            assert path.resolve() == path and sha(path.read_bytes()) == h
            source[name] = path.read_bytes()
    before = contract["start_outcomes"]
    try:
        runs = (
            check_run(args, q, files, "candidate", source)
            if source
            else check_run(args, q, files, "start")
        )
        if runs.keys() != before.keys():
            raise IncompleteRun("incomplete or different test identities")
    except IncompleteRun as exc:
        save(
            args.out / "grade.json",
            dict(
                case=ident,
                submission=sha((d / "delivery.json").read_bytes()),
                automated_pass=False,
                requires_attribution=True,
                detail=str(exc),
                target_count=list(before.values()).count("failure"),
                keep_count=list(before.values()).count("passed"),
                scope=record["scope"],
            ),
        )
        return 2
    targets = [k for k, v in before.items() if v == "failure"]
    keep = [k for k, v in before.items() if v == "passed"]
    failed = [k for k in targets if runs[k] != "passed"]
    broken = [k for k in keep if runs[k] != "passed"]
    behavior = not failed and not broken
    result = dict(
        case=ident,
        submission=sha((d / "delivery.json").read_bytes()),
        target_count=len(targets),
        keep_count=len(keep),
        missing=failed,
        regressions=broken,
        behavior_pass=behavior,
        scope=record["scope"],
        automated_pass=bool(source) and behavior and not record["scope"],
    )
    save(args.out / "grade.json", result)
    return int(not result["automated_pass"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("python", "repo", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--submission", type=Path)
    args = parser.parse_args()
    if (args.case is None) != (args.submission is None):
        parser.error("Provide both case and submission for grading")
    prepare(args)
    if args.case:
        sys.exit(grade(args))
    calibrate(args)
