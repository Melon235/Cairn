"""Create a deterministic, disposable logistics fixture. No public tasks or patches."""

import argparse
import hashlib
import os
import subprocess
from pathlib import Path

from cairn.safety import canonical, digest

ROUTES = ("harbor", "depot", "airport", "rail", "locker", "courier", "freight", "customs")
STEPS = (
    "search",
    "assign",
    "schedule",
    "track",
    "load",
    "transfer",
    "scan",
    "unload",
    "bill",
    "deliver",
    "refund",
    "notify",
)
QUESTIONS = (
    "Correct schedule_harbor and load_harbor when a berth is closed",
    "Track a depot parcel after transfer_depot and before dispatch",
    "Invoice passengers when a diverted airport shipment is rescheduled",
    "Return rail charges when the booking changes after scanning",
    "Account for delivery notices after the locker rental expires",
    "Correct an unexpected exception in courier address verification",
    "Resolve duplicated freight transfer and billing notifications",
    "Keep customs records consistent across scan_customs, load_customs and assign_customs",
)


def create(folder: Path) -> None:
    repo = folder / "base"
    folder.mkdir(mode=0o700)
    repo.mkdir()
    env = dict(
        PATH="/usr/bin:/bin",
        HOME=str(folder),
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_DATE="2026-02-02T00:00:00Z",
        GIT_COMMITTER_DATE="2026-02-02T00:00:00Z",
        LANG="C.UTF-8",
    )

    def git(*args: str) -> str:
        return (
            subprocess.check_output(
                [
                    "git",
                    "-c",
                    "core.hooksPath=/dev/null",
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=fixture@example.invalid",
                    *args,
                ],
                cwd=repo,
                env=env,
            )
            .decode()
            .strip()
        )

    git("init", "--template=", "-q", "-b", "main")
    (repo / "tests").mkdir()
    for route in ROUTES:
        directory = repo / "logistics" / route
        directory.mkdir(parents=True)
        for step in STEPS:
            (directory / f"{step}.py").write_text(
                f"class {route.title()}{step.title()}:\n"
                "    def validate(self, stop): pass\n"
                f"def {step}_{route}(package): pass\n"
            )
        (repo / "tests" / f"test_{route}.py").write_text(f"def test_{route}(): pass\n")
        git("add", "logistics", "tests")
        git("commit", "-qm", f"Coordinate shipment lifecycle for {route} parcels")
    head = git("rev-parse", "HEAD")
    rows = [
        dict(id=f"fixture-{i:02}", task=q, task_hash=digest(q))
        for i, q in enumerate(QUESTIONS, 1)
    ]
    raw = canonical(rows)
    (folder / "queries.json").write_bytes(raw)
    (folder / "freeze.json").write_bytes(
        canonical(
            dict(
                project="fixture",
                base=head,
                source="logistics",
                tests="tests",
                history=len(ROUTES),
                queries_sha256=hashlib.sha256(raw).hexdigest(),
            )
        )
    )
    print(
        "synthetic Git fixture", head, len(ROUTES) * len(STEPS), "modules", len(rows), "queries"
    )


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    create(parser.parse_args().folder)
