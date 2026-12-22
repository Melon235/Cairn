"""Post-hoc only. Reconcile coverage and run the union of existing suites without new tests."""

import sys
from collections import Counter

from common import HERE, QUESTIONS, W, guard
from grade import restored
from runtime import read, sha, stamp, write

PROOF = W / "proof"
OUT = W / "supplement"
PUBLIC = HERE / "supplement.json"


def selections(folder, minimum):
    state = read(folder / "session.json")
    changes = read(folder / "verdict.json")
    new = tuple(k[6:-3].replace("/", ".") + "." for k in changes["new_tests"])
    checks = read(folder / "checks.json")
    labels = set()
    events = {}
    steps = []
    old = set()
    for c in checks:
        stable = all(c.get(k) and c[k] == c.get(k + "_end") for k in ("code", "tests"))
        if not stable:
            continue
        ok = {k for k, v in c["events"].items() if v == "pass" and not k.startswith(new)}
        old.update(ok)
        labels.update(s for s in c["labels"] if any(t.startswith(s + ".") for t in ok))
        final = all(c[k] == state[k + "_end"] for k in ("code", "tests"))
        if final:
            events.update(c["events"])
        steps.append(
            dict(
                request=c["at_call"],
                final=final,
                exit=c["status"],
                statuses=dict(Counter(c["events"].values())),
            )
        )
    passed = {k for k, v in events.items() if v == "pass"}
    prior = {k for k in passed if not k.startswith(new)}
    return (
        labels,
        prior - minimum,
        dict(
            final_preexisting=len(prior),
            new_passed=len(passed - prior),
            existing_ever_passed=len(old),
            extra_existing=len(prior - minimum),
            steps=steps,
        ),
    )


def reconcile(q, run):
    frozen = read(HERE / "frozen.json")
    case = frozen["tasks"][q]
    retired = set(case["retired"])
    floor = {
        k
        for k, v in read(PROOF / "calibration" / q / "base.json")["events"].items()
        if v == "pass" and k not in retired
    }
    assert stamp(sorted(floor)) == case["minimum_sha256"]
    jobs = {j["arm"]: j["slot"] for j in frozen["order"] if j["q"] == q}
    labels = set(case["suites"])
    extra = {}
    out = {}
    for arm, slot in jobs.items():
        seen, extra[arm], out[arm] = selections(PROOF / "runs" / slot, floor)
        labels.update(seen)
    roots = sorted(
        s for s in labels if not any(s.startswith(prefix + ".") for prefix in labels)
    )
    extras = extra["A"] | extra["B"]
    for arm, slot in jobs.items():
        target = OUT / (slot + ".json")
        if run:
            assert not target.exists()
            src = PROOF / "runs" / slot
            response = restored(
                q, src, "student", read(src / "verdict.json")["sources"], {}, roots
            )
            assert response["events"]
            write(target, response)
        response = read(target)
        passed = {k for k, v in response["events"].items() if v == "pass"}
        out[arm].update(
            union_existing_passed=len(passed - retired),
            peer_extra_missing=sorted((extras - extra[arm]) - passed),
            union_active_issues={
                k: v for k, v in response["issues"].items() if k not in retired
            },
            union_retired_issues=sorted(retired & response["issues"].keys()),
            union_exit=response["exit"],
            events_sha256=sha(target.read_bytes()),
        )
    return dict(
        arms=out,
        labels=roots,
        common_extra=len(extra["A"] & extra["B"]),
        only_a=len(extra["A"] - extra["B"]),
        only_b=len(extra["B"] - extra["A"]),
    )


def main():
    guard()
    if sys.argv[1:] not in (["--observe"], ["--check"]):
        sys.exit("Choose --observe on the original workspace or --check on the proof")
    run = sys.argv[1:] == ["--observe"]
    assert (PROOF / "results.json").read_bytes() == (HERE / "results.json").read_bytes()
    assert (PROOF / "freeze.json").read_bytes() == (HERE / "frozen.json").read_bytes()
    if run:
        OUT.mkdir()
    report = dict(
        posthoc=True,
        official_score_changed=False,
        tasks={q: reconcile(q, run) for q in QUESTIONS},
    )
    if run:
        write(OUT / "summary.json", report)
    else:
        assert report == read(PUBLIC) == read(OUT / "summary.json")
    for q, row in report["tasks"].items():
        print(q, row["labels"])
        for arm, data in row["arms"].items():
            print(
                arm,
                data["extra_existing"],
                data["union_existing_passed"],
                len(data["peer_extra_missing"]),
                len(data["union_active_issues"]),
                len(data["union_retired_issues"]),
            )


if __name__ == "__main__":
    main()
