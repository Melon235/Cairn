"""Pin the original two tasks and run fresh dsh sessions under the larger limits."""

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import freeze  # noqa: E402
from restore import OLD, QUESTIONS, SEAL, G, prior  # noqa: E402
from runtime import ROOT, W, read, sha, write  # noqa: E402

POLICY = {
    "calls": 640,
    "per_session": 160,
    "nano_usd": 2_000_000_000,
    "timeout": 5400,
    "max_tokens": 131072,
    "max_bytes": 12_000_000,
}
RUNNER = W / "runner"


def adaptations():
    """Use exact, count-checked substitutions so the first protocol stays byte-identical."""
    token_limit = str(POLICY["max_tokens"])
    body_limit = str(POLICY["max_bytes"])
    files = {}

    def adapt(name, *edits):
        s = (G / name).read_text()
        for count, old, new in edits:
            assert s.count(old) == count, (name, old)
            s = s.replace(old, new)
        compile(s, name, "exec")
        files[name] = s.encode()

    adapt("container.py", (2, "8192", token_limit), (1, "2_000_000", body_limit))
    adapt(
        "reader.py",
        (1, 'cwd=here / "base",', 'cwd=Path(os.environ["O"]) / "cases" / q / "base",'),
    )
    adapt(
        "host.py",
        (1, 'G / "reader.py"', 'W / "runner/reader.py"'),
        (1, 'not 0 < payload["max_tokens"] <= 8192', 'payload["max_tokens"] != ' + token_limit),
        (
            1,
            "dict(bytes=len(data), recalls=",
            'dict(bytes=len(data), max_tokens=payload["max_tokens"], recalls=',
        ),
        (1, "2_000_000", body_limit),
        (
            1,
            "        begin = time.monotonic()\n        with socketserver.",
            """        old = str(G / "container.py") + ":/lab/"
        new = str(W / "runner/container.py") + ":/lab/"
        assert sum(str(v).startswith(old) for v in argv) == 3
        argv = [new + v[len(old):] if str(v).startswith(old) else v for v in argv]
        begin = time.monotonic()
        with socketserver.""",
        ),
    )
    adapt(
        "meter.py",
        (
            1,
            '            headers["x-api-key"] = credential()',
            """            t = datetime.datetime.now(datetime.UTC)
            if not ("2026-12-18T17" <= t.isoformat() < "2026-12-20T00"):
                self.deny("OUTSIDE_OFFPEAK_WINDOW")
            headers["x-api-key"] = credential()""",
        ),
        (
            1,
            "                reserved=allowance,",
            '                max_tokens=payload["max_tokens"],\n                reserved=allowance,',
        ),
    )
    adapt(
        "run.py",
        (
            1,
            """    assert ledger and ledger[0]["slot"] == "smoke"
    assert any(
        x["slot"].startswith("smoke") and x["completed"] and x.get("status") == 200
        for x in ledger
    )""",
            """    assert all(x["slot"] in {j["slot"] for j in frozen["order"]} for x in ledger)""",
        ),
    )
    return files


def manifest():
    prev = prior()
    freeze.ORDER = freeze.ORDER[:2]
    assert tuple(q for q, _ in freeze.ORDER) == QUESTIONS
    expected = {
        **prev,
        "tasks": {q: prev["tasks"][q] for q in QUESTIONS},
        "order": prev["order"][:4],
    }
    assert freeze.manifest() == expected
    hashes = {}
    for name, body in adaptations().items():
        path = RUNNER / name
        assert not path.is_symlink() and path.read_bytes() == body
        hashes[name] = sha(body)
    expected["policy"] = POLICY
    expected["retest"] = {
        "baseline_protocol": sha((G / "frozen.json").read_bytes()),
        "baseline_results": sha((G / "results.json").read_bytes()),
        "baseline_evidence": SEAL,
        "files": {
            p.relative_to(ROOT).as_posix(): sha(p.read_bytes())
            for p in (
                HERE / "protocol.md",
                HERE / "restore.py",
                HERE / "retest.py",
                G / "summary.py",
                G / "rejudge.py",
            )
        },
        "derived": hashes,
        "recalls": {
            j["slot"]: sha((OLD / "proof/runs" / j["slot"] / "recall.json").read_bytes())
            for j in expected["order"]
            if j["arm"] == "B"
        },
    }
    return expected


def prepare():
    assert not any((W / f).exists() for f in ("runs", "runner", "meter.json", "freeze.json"))
    RUNNER.mkdir()
    for name, body in adaptations().items():
        p = RUNNER / name
        p.write_bytes(body)
        p.chmod(0o500 if name == "container.py" else 0o400)
    f = manifest()
    for job in f["order"]:
        if job["arm"] == "B":
            q = job["q"]
            payload = {"task": f["tasks"][q]["task"], "max_bytes": 3800}
            raw = subprocess.check_output(
                [ROOT / ".venv/bin/python", "-I", "-B", RUNNER / "reader.py", q],
                input=json.dumps(payload).encode(),
                timeout=90,
            )
            assert json.loads(raw) == read(OLD / "proof/runs" / job["slot"] / "recall.json")
            print(q, "identical recall", len(json.loads(raw)["evidence"]))
    write(W / "meter.json", [])
    write(W / "freeze.json", f)
    (W / "freeze.json").chmod(0o400)
    print("Retest SHA256", sha((W / "freeze.json").read_bytes()))


def live(digest):
    frozen = read(W / "freeze.json")
    assert sha((W / "freeze.json").read_bytes()) == digest and frozen == manifest()
    sys.path.insert(0, str(RUNNER))
    import host
    import meter
    import run

    for module in (run, host, meter):
        assert Path(module.__file__).parent == RUNNER
    run.run(frozen)


if __name__ == "__main__":
    if not __debug__:
        sys.exit("Assertions required.")
    os.umask(0o077)
    if sys.argv[1:] == ["prepare"]:
        prepare()
    elif len(sys.argv) == 3 and sys.argv[1] == "--live-frozen":
        live(sys.argv[2])
    else:
        sys.exit("Choose prepare or --live-frozen SHA256.")
