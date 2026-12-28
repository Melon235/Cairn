"""Project the two already sealed practice tasks into dedicated unscored roles."""

from pathlib import Path

from . import custody, packet, review
from .core import HASH, HERE, digest, directory, exact, load, need, save

PLAN = [
    dict(line=n, step=1, rank=i, arm=arm)
    for n, order in ((7, "NGB"), (8, "BGN"))
    for i, arm in enumerate(order, 1)
]


def items(task):
    n = task["line"]
    need(n in (7, 8) and task["purpose"] == "calibration_dry")
    ticket, script = packet.turn(task, 1)
    seed = {k: v.decode() for k, v in packet.snapshot(task).items()}
    for role, name, material in [
        ("initial", f"{n}.json", seed),
        ("tickets", f"{n}-1.json", ticket),
        ("scripts", f"{n}-1.json", script),
    ]:
        yield role + "/" + name, custody.blinded(task, "dry-" + role, material)


def manifest(tasks):
    return dict(
        source=review.SEAL,
        plan=PLAN,
        pieces={p: digest(v) for n in (7, 8) for p, v in items(tasks[n])},
    )


def prepare():
    root = Path("/output")
    directory(root)
    need(not list(root.iterdir()), "PRESERVE")
    note = load(HERE / "seal.json")
    exact(digest(note), review.SEAL)
    tasks, _ = custody.audit(Path("/vault"), note)
    for n in (7, 8):
        for name, body in items(tasks[n]):
            target = root / name
            target.parent.mkdir(exist_ok=True, mode=0o700)
            save(target, body)
    public = manifest(tasks)
    save(root / "practice.json", public)
    print("PROJECTED", len(public["pieces"]), digest(public), flush=True)


class Samples:
    def __init__(self, root):
        self.root = root
        directory(root)
        self.index = load(HERE / "practice.json")
        exact(self.index, load(root / "practice.json", private=True))
        exact(sorted(self.index), ["pieces", "plan", "source"])
        exact([self.index["source"], self.index["plan"]], [review.SEAL, PLAN])
        need(len(set(self.index["pieces"].values())) == len(self.index["pieces"]) == 6)

    def read(self, role, n, k=None):
        need(n in (7, 8) and (k == 1 if role != "initial" else k is None))
        label = f"{n}.json" if k is None else f"{n}-1.json"
        folder = self.root / role
        directory(folder)
        item = load(folder / label, private=True)
        exact(digest(item), self.index["pieces"][role + "/" + label])
        need(set(item) == {"stamp", "value"} and HASH.fullmatch(item["stamp"]))
        return item["value"]

    def initial(self, n):
        return self.read("initial", n)

    def ticket(self, n, k):
        return self.read("tickets", n, k)

    def script(self, n, k):
        return self.read("scripts", n, k)
