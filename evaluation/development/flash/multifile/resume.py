"""One continuation of the sealed 22 starts, in the same journal. Never replay a slot."""

import argparse
import json
import os
import tempfile
from pathlib import Path

from cairn.binding import bind
from cairn.dsh_history import publish
from cairn.git import git
from cairn.service import MemoryService

from ..pilot.billing import store
from ..pilot.host import seed
from ..pilot.tasks import encode, sha
from .analysis import require
from .host import versions
from .ledger import MAX_STARTS, Ledger
from .review_stop import FACTS, HEAD, PREFIX, denial, initial
from .run import authorize, private, session
from .tasks import HERE, tasks


def recover_subject(root, task):
    """Rebuild the identical synthetic code commit. Publish a *new* read-only seed."""
    require(task.id == "M08" and task.order == "GBA")
    repo = root / "work"
    repo.mkdir(mode=0o700)
    for name, source in task.files().items():
        path = repo / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(source)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "app", "tests")
    tree = git(repo, "write-tree").strip().decode()
    ident = "Cairn <service@cairn.invalid> 1797754000 +0800"
    source = f"tree {tree}\nauthor {ident}\ncommitter {ident}\n\nPublish synthetic interfaces\n"
    oid = git(repo, "hash-object", "-t", "commit", "-w", "--stdin", data=source.encode())
    require(oid.strip().decode() == HEAD)
    git(repo, "update-ref", "HEAD", HEAD, "0" * 40)
    owner = MemoryService(bind(root / "seed.cfg", root / "seed", repo, task.project, "dev"))
    owner.db.migrate()
    result = publish(owner, "app", "tests", 1)
    require(
        result["head"] == HEAD and result["facts_sha256"] == FACTS and result["files"] == 19
    )
    pin = owner.store.head()
    repo.rename(root / "original")
    return pin


class Remainder(Ledger):
    def __init__(self, path):
        rows = initial(path)
        self.folder = path
        self.pending = None
        self.started = self.done = PREFIX
        self.retried = self.retry_due = self.stop = False
        self.used = sum(row["held"] for row in rows)

    def settle(self, slot, events, elapsed, assessment=None):
        row = super().settle(slot, events, elapsed, assessment)
        if self.stop and row["accounted"] and assessment:
            proof = json.loads((self.folder / "proof" / (row["slot"] + ".json")).read_bytes())
            require(proof["events"] == [e for e in events if e["type"] != "draft"])
            denial(row, proof)
            # Keep the original stopped flag and failed result in the journal.
            # Only the decision to advance to the next *distinct* slot changes.
            self.stop = False
        return row


def amendment():
    return {
        name: sha((HERE / name).read_bytes())
        for name in ("AMENDMENT.md", "protocol.json", "review_stop.py", "resume.py")
    }


def dispatch(directory):
    dsh, credentials = authorize(directory)
    lock = directory / "continuation.sha256"
    require(private(lock) and lock.read_text().strip() == sha(encode(amendment())))
    path = directory / "paid"
    journal = Remainder(path)
    # Exclusive even if a crash precedes the first additional reservation.
    (path / "continuation").mkdir(mode=0o700, exist_ok=False)
    store(path / "continuation" / "sources.json", amendment())
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="approved-builds-") as temp:
        builds = versions(Path(temp))
        for task in tasks()[7:]:
            with tempfile.TemporaryDirectory(dir="/tmp", prefix="flows-") as tmp:
                root = Path(tmp)
                split = task.id == "M08"
                pin = recover_subject(root, task) if split else seed(root, task)
                head = git(root / "original", "rev-parse", "HEAD").strip().decode()
                if split:
                    store(
                        path / "continuation" / "subject.json",
                        dict(head=head, facts_sha256=FACTS, memory=sha(pin), arms=["B", "A"]),
                    )
                for arm in task.order[1:] if split else task.order:
                    row = session(task, arm, root, pin, builds, dsh, credentials, journal)
                    if journal.retry_due:
                        row = session(task, arm, root, pin, builds, dsh, credentials, journal)
                    require(row["head"] == head and row["memory"] == sha(pin))
    require(
        journal.done == 108
        and journal.started <= MAX_STARTS
        and not journal.pending
        and not journal.retry_due
        and not journal.stop
    )
    print("COMPLETE", journal.started, journal.used, flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--authorized-directory", required=True, type=Path)
    dispatch(parser.parse_args().authorized_directory)
