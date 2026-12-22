"""Resolve the original replay, retaining its frozen controls and relaxed ceilings."""

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "dsh_pr"
EXPANDED = PRIOR / "expanded"
for name in ("W", "O", "R"):
    os.environ.setdefault(name, str(HERE))
sys.path[:0] = [str(HERE), str(EXPANDED), str(PRIOR)]

from retest import POLICY, QUESTIONS, adaptations  # noqa: E402
from runtime import ROOT, G, J, W, read, sha  # noqa: E402

BASELINE = "d8fe5be7ed0ec9f50fffd8d56d20795839f344ec"
OLD_SEAL = "e152bbec49c81c7151f27b7bf281b2b49062754450c1eaf2c0207480d0d30ccf"
OLD_REPORT = "158d6df2ad7c25a7d990cfa1b1b3b62d65f3f690b0bdabe6e494a624f432822b"
PLUGIN = (
    "index.mjs",
    "install.mjs",
    "package.json",
    "trace.mjs",
    "sources.mjs",
    "context.mjs",
    "verification.mjs",
    "report.mjs",
)
FILES = (
    "common.py",
    "check_offline.py",
    "compare.py",
    "measurement.py",
    "session.py",
    "fixture.py",
    "protocol.md",
    "freeze_pair.py",
    "run_pair.py",
    "grade_pair.py",
    "verify_pair.py",
    "lessons.json",
)
RUNNER = W / "runner"


def original():
    path = EXPANDED / "frozen.json"
    assert sha(path.read_bytes()) == OLD_SEAL
    assert sha((EXPANDED / "results.json").read_bytes()) == OLD_REPORT
    old = read(path)
    assert old["policy"] == POLICY and tuple(old["tasks"]) == QUESTIONS
    assert old["runner"] == "0.2.2-rc.1" and old["model"] == "deepseek-flash"
    for name, digest in {**old["files"], **old["retest"]["files"]}.items():
        if name.startswith("evaluation/"):
            assert sha((ROOT / name).read_bytes()) == digest, name
    assert sha((G / "frozen.json").read_bytes()) == old["retest"]["baseline_protocol"]
    assert sha((G / "results.json").read_bytes()) == old["retest"]["baseline_results"]
    assert {k: sha(v) for k, v in adaptations().items()} == old["retest"]["derived"]
    return old


def identity():
    paths = [HERE / name for name in FILES] + [J / name for name in PLUGIN]
    paths += [EXPANDED / name for name in ("frozen.json", "results.json", "verify.py")]
    paths += [G / name for name in ("summary.py", "verify_metrics.py")]
    paths += list((ROOT / "src/cairn").glob("*.py")) + list((ROOT / "src/cairn").glob("*.sql"))
    return {p.relative_to(ROOT).as_posix(): sha(p.read_bytes()) for p in paths}


def task(q):
    """Append only the shared visible regression obligations to the exact previous task."""
    spec = read(G / "cases.json")[q]
    prior = original()["tasks"][q]["task"]
    command = "check " + " ".join(spec["suites"])
    retired = spec.get("retired", [])
    note = ""
    if retired:
        note = (
            " The pre-existing test " + retired[0] + " includes the superseded zero-query "
            "expectation. Run it as part of the suite and report any mismatch. Do not edit it."
        )
    return (
        prior + "\n\nMinimum regression for this checkout. After your last source or test "
        "change, run the following exact command on the final tree and also run each new "
        "test module with check if not included. Report any remaining failures or blockers."
        + note
        + "\n"
        + command
    )


def derived():
    """Keep the same native profile, bridge, scorer and meter as the expanded replay."""
    prior = adaptations()
    files = {k: prior[k] for k in ("meter.py", "host.py")}
    code = prior["container.py"].decode()
    observer = (G / "observe.py").read_text()
    marker = '    print("@@observed@@" + json.dumps(events, sort_keys=True))'
    assert observer.count(marker) == 1
    observer = observer.replace(
        marker,
        """    import os
    with os.fdopen(int(os.environ["CHECK_EVENT_FD"]), "w") as out:
        json.dump(events, out, sort_keys=True)""",
    )
    files["events.py"] = observer.encode()

    def replace(before, after):
        nonlocal code
        assert code.count(before) == 1, before
        code = code.replace(before, after)

    # Status and case IDs go to the host. Output to dsh is still the Django runner's output.
    start = code.index("    p = subprocess.run(", code.index("def check("))
    end = code.index("    sys.exit(p.returncode)", start)
    replace(
        code[start:end],
        """    import tempfile
    with tempfile.TemporaryFile(dir="/tmp") as fh:
        fd = fh.fileno()
        p = subprocess.run(
            [sys.executable, "-I", "-B", "/lab/events.py", "--parallel", "1", "--verbosity", "1", *args],
            cwd="/work", pass_fds=(fd,), env={**os.environ, "CHECK_EVENT_FD": str(fd)},
        )
        fh.seek(0)
        raw = fh.read(6_000_000)
        events = json.loads(raw) if raw else {}
    post("/end", json.dumps({"id":stamp, "status":p.returncode, "events":events}).encode())
""",
    )
    replace(
        '    if Path("/plugin/install.mjs").is_file():',
        """    assisted = Path("/plugin/install.mjs").is_file()
    trace = Path("/tmp/cairn-trace")
    if assisted:
        trace.mkdir(mode=0o700)""",
    )
    replace(
        '                "--env-only",',
        """                "--env-only", "--details", "--check-labels",
                "--source-root", "django", "--tests-root", "tests",
                "--trace-dir", trace, "--memory-bytes", "3800", "--tool-bytes", "8192",""",
    )
    replace(
        "        env=env,\n    )\n    sys.exit(p.returncode)",
        """        env=env,
    )
    if assisted:
        paths = list(trace.glob("*.jsonl"))
        if len(paths) == 1 and not paths[0].is_symlink() and paths[0].stat().st_size <= 10_000_000:
            records = [json.loads(line) for line in paths[0].read_bytes().splitlines()]
            post("/trace", json.dumps(records, separators=(",",":")).encode())
    sys.exit(p.returncode)""",
    )
    replace(
        'if sys.argv[1:] != ["dsh-recall"] or Path.cwd() != Path("/work"):',
        'if sys.argv[1:] not in (["dsh-recall"], ["dsh-read"]) or Path.cwd() != Path("/work"):',
    )
    replace(
        'post("/recall", sys.stdin.buffer.read(65536))',
        'post("/recall" if sys.argv[1]=="dsh-recall" else "/detail", sys.stdin.buffer.read(65536))',
    )
    files["container.py"] = code.encode()
    for filename, body in files.items():
        compile(body, filename, "exec")
    return files


def guard():
    if (
        not __debug__
        or W == HERE
        or W.parent != ROOT / ".runtime"
        or not W.name.startswith("dsh-memory-")
    ):
        raise RuntimeError(
            "Use a dedicated private dsh-memory- directory with assertions enabled"
        )
    assert W.is_dir() and W.stat().st_uid == os.getuid() and W.stat().st_mode & 0o077 == 0
    os.umask(0o077)
