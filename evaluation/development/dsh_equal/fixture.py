"""Synthetic smoke for the recorder, including an empty query result and a clipped group."""

import os
import sys
from pathlib import Path

from cairn.git import git
from cairn.safety import canonical, digest


def build(folder):
    root = folder / "base"
    folder.mkdir(mode=0o700)
    root.mkdir(mode=0o700)
    git(root, "init", "-q", "-b", "main", "--template=")
    pkg = root / "freight"
    pkg.mkdir()
    (pkg / "settings.py").write_text("#" + "x" * (400 * 1024) + "\nMAX_VEHICLES = 10\n")
    (pkg / "__init__.py").write_text("from .routes import plan_route\n")
    (pkg / "routes.py").write_text("def plan_route(): pass\n")
    git(root, "add", "freight")
    git(root, "commit", "-qm", "Initial policy")
    for group in ("Gate", "Lane"):
        for n in range(4):
            (pkg / f"{group.lower()}{n}.py").write_text(f"class Cargo{group}{n}: pass\n")
        git(root, "add", "freight")
        git(root, "commit", "-qm", f"Add {group} delivery workflow")
    base = git(root, "rev-parse", "HEAD").decode().strip()
    tasks = [
        "Verify the MAX_VEHICLES policy",
        "Handle CargoLane0 and CargoGate1",
        "Recheck a freight cargo delivery workflow",
        "Find the package entry for plan_route",
        "Does a cargo lane share state with the gate",
        "CargoGate2 CargoGate3",
        "Resolve freight.settings.MAX_VEHICLES",
        "freight/missing_module.py",
        "Implement a new delivery route",
        "CargoLane0 CargoLane1 CargoLane2 CargoLane3",
        "Extend every cargo convention",
        "CargoGate0 and CargoLane3 plus MAX_VEHICLES",
    ]
    queries = [
        dict(id=f"fixture-{n:02d}", task=t, task_hash=digest(t)) for n, t in enumerate(tasks, 1)
    ]
    info = dict(
        project="fixture",
        base=base,
        source="freight",
        tests="tests",
        history=3,
        queries_sha256=digest(queries),
    )
    (folder / "freeze.json").write_bytes(canonical(info))
    (folder / "queries.json").write_bytes(canonical(queries))


if __name__ == "__main__":
    os.umask(0o077)
    build(Path(sys.argv[1]))
