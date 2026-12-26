"""Same cold/warm operation at the scale of a complete, synthetic Yard tree."""

from collections import defaultdict

from cairn.binding import bind
from cairn.dsh_recall import Recall
from cairn.git import git
from cairn.service import MemoryService
from evaluation.development.flash.construction.trial import base, host

from .p17_benchmark import observe, results


def test_paired_large_assembly(tmp_path):
    repo = tmp_path / "work"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "test")
    initial = base.baseline()
    host.materialize(repo, initial | host.approved("quantity", 1, [initial]))
    host.commit(repo, 0, "Yard initial release")
    task = Recall(task="Load a saved order through the batch API", details=True)
    samples = defaultdict(list)
    for trial in range(5):
        root = tmp_path / str(trial)
        root.mkdir()
        owners = {
            name: MemoryService(bind(root / f"{name}.cfg", root / name, repo, "yard", "bench"))
            for name in ("original", "candidate")
        }
        owners["original"].db.migrate()
        for i, phase in enumerate(("cold", "repeat")):
            pair = {}
            for name in list(owners)[:: -1 if (trial + i) % 2 else 1]:
                print("BEGIN", trial, phase, name, flush=True)
                report, answer, reused, times = observe(
                    owners[name],
                    name == "candidate",
                    task=task,
                    inputs=("app", "tests/public", 1),
                )
                assert reused == (name == "candidate" and phase == "repeat")
                assert report["files"] >= 1024
                assert report["created"] == (report["files"] if phase == "cold" else 0)
                pair[name] = report, answer
                samples[phase, name].append(times)
            assert pair["original"] == pair["candidate"]
            print(
                "PAIR",
                trial,
                phase,
                report["files"],
                *(samples[phase, name][-1] for name in owners),
                flush=True,
            )
    results(samples)
