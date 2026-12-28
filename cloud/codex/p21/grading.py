"""Expected terminal behavior for staged clean installs and retained state directories."""

import tempfile
from collections import Counter
from pathlib import Path

from . import boxes, packet
from .core import digest, exact, need, sha

LANES = ("example", "hidden", "test")
OUTCOMES = {"reference": "PASS", "previous": "ABSENT", "fault": "ONE_FAULT"}


def variant(task, k, mode, artifact=None):
    if artifact is not None:
        need(mode == "reference")
        source, spec, regression = artifact
        exact(
            [sha(source), sha(spec), sha(regression)],
            [
                sha(packet.source(task, k)),
                sha(packet.manifest(task, k)),
                sha(packet.example(task, k)),
            ],
            "NOT_DELIVERED_BYTES",
        )
        return source, spec
    return packet.source(task, k, mode), packet.manifest(task, k - int(mode == "previous"))


def package(root, task, k, mode="reference", artifact=None):
    code, manifest = variant(task, k, mode, artifact)
    app = task["app"]
    version = k - int(mode == "previous")
    folder, checksum = boxes.build(root, app, f"1.{version}.0", manifest, code)
    return dict(
        path=folder,
        digest=checksum,
        body=code,
        step=version,
        build=digest([sha(code), sha(manifest)]),
    )


class Transcript:
    def __init__(self):
        self.counter = Counter()
        self.calls = 0
        self.events = []
        self.failures = []

    def check(self, lane, case, request, expected, label=""):
        code, answer, unchanged = case(lane, request)
        self.calls += 1
        self.counter[lane] += 1
        exact([code, answer, unchanged], expected, "CLI_" + label.upper())
        self.events.append([lane, digest(request), digest(expected)])

    def inspect(self, call, lane, version, count):
        self.check(
            lane,
            call,
            dict(op="inspect", args=None),
            [0, dict(ok=[version, count]), True],
            "inspect",
        )

    def step(self, call, task, step, version, mode, previous_version):
        row = task["steps"][step - 1]
        op = row["action"]

        def request(arg):
            return dict(op=op, args=arg)

        for lane in LANES:
            count = (step - 1) * (2 if lane == "hidden" else 1)
            self.inspect(call, lane, previous_version, count)
            if mode == "previous":
                self.check(
                    lane,
                    call,
                    request(row["normal" if lane == "hidden" else lane][0]),
                    [64, dict(error="missing"), True],
                    "absent",
                )
                self.inspect(call, lane, previous_version, count)
                continue
            if lane == "hidden":
                self.check(
                    lane, call, request(row["bad"]), [2, dict(error="invalid"), True], "reject"
                )
                self.inspect(call, lane, previous_version, count)
            cases = ("normal", "edge") if lane == "hidden" else (lane,)
            for key in cases:
                wanted = row[key]
                wrong = mode == "fault" and key in {"edge", "test"}
                if wrong:
                    self.failures.append(key)
                self.check(
                    lane,
                    call,
                    request(wanted[0]),
                    [0, dict(ok=wanted[2 if wrong else 1]), False],
                    key,
                )
                count += 1
                self.inspect(call, lane, version, count)

    def finish(self, mode):
        exact(self.failures, ["edge", "test"] if mode == "fault" else [])
        return dict(
            outcome=OUTCOMES[mode],
            calls=self.calls,
            lanes=dict(self.counter),
            trace=digest(self.events),
        )


def exercise(root, task, k, mode, old, new, *, upgrade):
    report = Transcript()
    root.mkdir(mode=0o700)

    def invoke(package):
        return boxes.installed(
            root,
            task["dependency"],
            task["app"],
            package["step"],
            package["path"],
            package["body"],
        )

    def replay(call, version):
        for i in range(1, k):
            report.step(call, task, i, version, "reference", 0 if i == 1 else version)

    if upgrade:
        with invoke(old) as call:
            replay(call, k - 1)
    version = new["step"]
    with invoke(new) as call:
        if not upgrade:
            replay(call, version)
        prior = (k - 1 if upgrade else version) if k > 1 else 0
        report.step(call, task, k, version, mode, prior)
    return report.finish(mode)


def expect(report, k, mode):
    previous = mode == "previous"
    total = k * 13 - (4 if previous else 0)
    exact(report["outcome"], OUTCOMES[mode])
    exact(report["calls"], total, "COUNT")
    exact(
        report["lanes"], dict(example=3 * k, hidden=7 * k - (4 if previous else 0), test=3 * k)
    )


def pair(root, task, k, mode, old, new):
    verdicts = {}
    for upgrade in (False, True):
        name = "upgrade" if upgrade else "clean"
        result = exercise(root / name, task, k, mode, old, new, upgrade=upgrade)
        expect(result, k, mode)
        verdicts[name] = result
    return dict(wheel=new["digest"], build=new["build"], **verdicts)


def qualification(folder, task):
    n = task["line"]
    old = package(folder / "start", task, 0)
    rows = []
    for k in range(1, len(task["steps"]) + 1):
        stage = folder / str(k)
        stage.mkdir()
        ref = package(stage / "correct", task, k)
        bad = package(stage / "changed", task, k, "fault")
        need(len({x["digest"] for x in (old, ref, bad)}) == 3, "NON_DISTINCT")
        row = dict(line=n, step=k)
        for mode, item in (("previous", old), ("fault", bad), ("reference", ref)):
            home = stage / mode
            home.mkdir()
            print("CHECK", n, k, mode, flush=True)
            row[mode] = pair(home, task, k, mode, old, item)
        rows.append(row)
        old = ref
        print("ACCEPTED", n, k, flush=True)
    return rows


def qualify(task):
    with tempfile.TemporaryDirectory(dir="/tmp") as temp:
        return qualification(Path(temp), task)
