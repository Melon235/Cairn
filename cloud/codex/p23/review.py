"""Read-only public evidence review. Even intact evidence cannot grant a dispatch."""

import re
import sys

from cloud.codex.p21.core import ROOT, digest, disconnected, exact, file, need, raw, sha
from cloud.codex.p22 import review as previous

from . import (
    admission,
    anchor,
    ask,
    common,
    compat,
    custody,
    demo,
    deployment,
    diagnostic,
    editor,
    fleet,
    interrupt,
    plan,
    probes,
    readout,
    sources,
    trial,
)

CONTROLLER = "e63dfac67e22a71acb3ad60d08c6165ae99fdba4feda4a3ace3813f75fbc5fef"
STAMP = "cc9031d0dfda0f214408163bdfdfd2083865648faa80194254416bd302b9cd57"


def signature():
    here = common.HERE
    files = list(p for p in here.rglob("*") if p.is_file() and p.suffix != ".pyc")
    files.extend((ROOT / "tests/unit").glob("test_p23_*.py"))
    files.extend(here.parent / f"Cloud-{n}.md" for n in range(38, 50))
    files.extend((here.parent).glob("P2.3-*.md"))
    values = {}
    for path in sorted(files):
        data = file(path)
        if path == here / "review.py":
            data, n = re.subn(rb'^STAMP = "[a-f0-9]{64}"$', b'STAMP = ""', data, flags=re.M)
            exact(n, 1)
        values[path.relative_to(ROOT).as_posix()] = sha(data)
    return digest(values)


def preparation():
    sources.catalogue()
    exact(len(custody.pinned()), 18)
    exact(len(probes.pinned()), 16)
    trial.pinned("orders")
    qualified = common.attest("orders", trial.pinned("orders"))["qualification"]
    exact(
        [qualified[k] for k in ("orders", "versions", "grouped", "singles")],
        [18, 72, 1292, 360],
    )
    exact(qualified["totals"], dict(passed=1121, skipped=1, total=77, in_scope=53))
    four = trial.pinned("four")
    exact(four["image"], demo.IMAGE)
    exact(four["version"], demo.identity())
    rows = four["records"]
    exact("".join(r["arm"] for r in rows), plan.ARMS)
    exact([r["requests"] for r in rows], [8, 10, 13, 15])
    exact([r["checks"] for r in rows], [0, 0, 2, 2])
    exact([r["shown"] and r["edited"] for r in rows], [False, True, False, True])
    exact(len({v["snapshot"] for v in rows}), 1)
    return dict(
        orders=18,
        projects=6,
        baselines=qualified["totals"],
        groups=4,
        contacts=sum(r["requests"] for r in rows),
        separate_tool=ask.summary(trial.pinned("optional")),
        same_edit_session=editor.summary(trial.pinned("editing")),
    )


def migration():
    machine = deployment.public()
    interruptions = interrupt.check(trial.pinned("interruptions"))
    notes = [fleet.validate(trial.pinned(k)) for k in ("probe", "rebuild", "cold")]
    exact([v["mode"] for v in notes], ["probe", "rebuild", "cold"])
    exact(len(set(v["anchor"] for v in notes)), 3)
    exact(len({boot for v in notes for boot in v["recovery"]["boots"]}), 6)
    exact(notes[-1]["anchor"], anchor.CUT)
    return dict(
        **machine,
        interruptions=interruptions,
        rebuilds=notes[1]["builds"],
        migrated=notes[-1]["count"],
        trees=notes[-1]["trees"],
        distinct_kernel_boots=6,
    )


def closed(code):
    warm = trial.verified(trial.pinned("practice"), "practice", code, 0)
    earlier = warm["metrics"]["shadow_nusd"]
    formal = trial.verified(trial.pinned("study"), "study", code, earlier)
    for key in ("root", "witness", "settlement", "rejudgment"):
        need(warm[key] != formal[key])
    exact(len({r["closure"] for batch in (warm, formal) for r in batch["records"]}), 72)
    summary = {}
    for item in (warm, formal):
        values = item["metrics"]["totals"]
        exact(values["delivered"], plan.BATCHES[item["batch"]])
        need(not values["stale"])
        exact(values["drafts"], item["repeated"])
        summary[item["batch"]] = dict(
            positions=values["delivered"],
            loopback_requests=values["local_messages"],
            graded_artifacts=values["drafts"],
            regraded_artifacts=item["repeated"],
            installed_feedback=values["checks"],
            public_source_tests=values["source_checks"],
            grouped_tests_per_pass=values["grouped"],
            independent_single_tests=values["single_cases"],
            upstream=compat.verified(item["compatibility"], item["batch"]),
            descriptive_only=readout.summarize(item["batch"], item["records"]),
        )
    return summary


def report(mode):
    need(mode in ("plan", "review"))
    exact(signature(), STAMP, "EVIDENCE")
    old = previous.report("review")
    prepared = preparation()
    code = trial.identity()
    exact(code, CONTROLLER, "TRIAL_SOURCE")
    diagnostic_record = trial.pinned("mechanism")
    screen = diagnostic.validate(diagnostic_record)
    protection = admission.hold(old, screen)
    evidence = dict(
        evidence=STAMP,
        predecessor=old["evidence"],
        source=code,
        prepared=prepared,
        mechanisms=dict(
            counts=diagnostic_record["counts"],
            comparisons=diagnostic_record["long"]["comparisons"],
            wrong_basename=sum(
                v["candidate"]["basename"]["wrong"]
                for v in diagnostic_record["adjacent"]["metrics"].values()
            ),
        ),
        migration=migration(),
        offline=closed(code),
        computed_with_model=False,
    )
    proposal = admission.cost_plan()
    result = dict(**protection, **evidence)
    if mode == "plan":
        result["proposal"] = proposal
    exact(signature(), STAMP, "CHANGED_DURING_REVIEW")
    return result


def main():
    try:
        disconnected()
        (mode,) = sys.argv[1:]
        response = report(mode)
    except Exception:
        print('{"status":"INVALID","authorized":false}')
        return 1
    print(raw(response).decode())
    return 2 if mode == "review" else 0


if __name__ == "__main__":
    raise SystemExit(main())
