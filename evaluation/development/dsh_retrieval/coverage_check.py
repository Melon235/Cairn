"""Two new synthetic fixtures against a pinned local baseline. No prior PR inputs."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BASE = "94e37460bbdb109cca46471fae95240df1688043"


def check(source, directory):
    sys.path[:0] = [str(source), str(ROOT / "tests"), str(ROOT / "tests/unit")]
    import test_dsh_coverage as fixture

    import cairn
    from cairn.safety import canonical, digest

    assert Path(cairn.__file__).resolve().parent == source / "cairn"
    results = {}
    for label in ("named", "consumers"):
        repo = directory / label
        if not repo.exists():
            repo.mkdir()
            fixture.vcs(repo, "init", "--template=", "-q", "-b", "main")
            fixture.vcs(repo, "config", "user.name", "Fixture")
            fixture.vcs(repo, "config", "user.email", "fixture@example.invalid")
            if label == "named":
                records = fixture.catalog(repo)
            else:
                records, _ = fixture.consumer_project(repo)
            (directory / (label + ".json")).write_bytes(
                canonical([r.model_dump(mode="json") for r in records])
            )
        data = (directory / (label + ".json")).read_bytes()
        records = tuple(fixture.MemoryRecord.model_validate(r) for r in json.loads(data))
        if label == "named":
            task = fixture.task()
            targets = {f"pkg/channel{i}.py" for i in range(8)}
        else:
            task = "Migrate downstream callers of dispatchJob"
            targets = {"pkg/api.py", "pkg/client.py", "pkg/other.py"}
        _, _, shown = fixture.select(repo, records, task)
        paths = {r["title"] for r in shown["evidence"] if r["text"]}
        results[label] = dict(
            input_digest=digest([task, json.loads(data)]),
            returned=len(paths),
            correct=len(paths & targets),
            targets=len(targets),
            json_bytes=len(canonical(shown)),
            compact=sum(bool(r.get("locator_only")) for r in shown["evidence"]),
            static_calls=sum(bool(r.get("static_call")) for r in shown["evidence"]),
        )
    print(json.dumps(results, sort_keys=True))


def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        legacy = root / "baseline"
        env = {
            "PATH": os.environ["PATH"],
            "HOME": tmp,
            "GIT_COMMITTER_DATE": "2026-01-01T00:00:00+00:00",
            "GIT_AUTHOR_DATE": "2026-01-01T00:00:00+00:00",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }

        def git(*args):
            return subprocess.check_output(
                ["git", "-C", ROOT, "-c", "core.hooksPath=/dev/null", *args], env=env
            )

        for name in (
            git("ls-tree", "--name-only", "-r", BASE, "--", "src/cairn").decode().splitlines()
        ):
            if name.endswith(".py"):
                dest = legacy / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(git("show", BASE + ":" + name))
        result = {}
        for key, source in (("base", legacy / "src"), ("current", ROOT / "src")):
            result[key] = json.loads(
                subprocess.check_output(
                    [sys.executable, "-IB", __file__, source, root],
                    env=env,
                    cwd=ROOT,
                )
            )
        for label, record in result["base"].items():
            assert record["input_digest"] == result["current"][label]["input_digest"]
        print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    if len(sys.argv) == 1:
        main()
    else:
        check(Path(sys.argv[1]), Path(sys.argv[2]))
