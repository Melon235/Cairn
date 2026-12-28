"""Drive the sealed, non-scoring rehearsal. The supervisor never runs a submitted file."""

import sys
import tempfile
import time
from pathlib import Path

from cloud.codex.p15b.common import send
from cloud.codex.p20.p21 import design
from cloud.codex.p20.recovery.passive import Passive

from . import custody, deploy, graph, installer, meter, packet, peer, review, warmup
from .core import (
    HERE,
    digest,
    directory,
    disconnected,
    exact,
    file,
    isolated_main,
    load,
    need,
    sha,
)

FILES = (
    "dress.sh",
    "dress.py",
    "delivery.py",
    "wire.py",
    "fence.mjs",
    "meter.py",
    "recount.py",
    "judge.py",
    "judge.sh",
    "graph.py",
    "warmup.py",
    "practice.json",
)
OUT = Path("/output")


def version():
    return digest(
        dict(
            files={p: sha(file(HERE / p)) for p in FILES},
            scope=deploy.verify(load(HERE / "deployment.json")),
            pair=peer.verify(load(HERE / "pipe.json")),
        )
    )


class Sealed:
    def __init__(self, root=None):
        self.root = root
        self.index = custody.public()

    def read(self, role, n, k=None):
        source = (
            self.root / role
            if self.root
            else Path("/seeds" if role == "initial" else "/" + role)
        )
        label = f"{n}.json" if k is None else f"{n}-{k}.json"
        return custody.extract(self.index, source, role, label)

    def initial(self, n):
        return self.read("initial", n)

    def ticket(self, n, k):
        return self.read("tickets", n, k)

    def script(self, n, k):
        return self.read("scripts", n, k)


class Practice:
    """Independent, public ingress test. No questions or labels from the sealed bank."""

    @staticmethod
    def code(k):
        return (
            "def main():\n    return 0\n"
            + ("\ndef convert_time():\n    return 1\n" if k >= 1 else "")
            + ("\ndef compare_time():\n    return 2\n" if k == 2 else "")
        )

    @staticmethod
    def manifest(k):
        return f'[project]\nname="clock"\nversion="1.{k}.0"\n[project.scripts]\nclock = "clock:main"\n'

    def initial(self, n):
        return {"app/clock.py": self.code(0), packet.MANIFEST: self.manifest(0)}

    def ticket(self, n, k):
        action = ("convert_time", "compare_time")[k - 1]
        return dict(
            app="clock",
            step=k,
            action=action,
            task="Extend the clock command to "
            + ("convert time." if k == 1 else "compare time."),
            build=self.manifest(k),
            check=(
                "import ast\nfrom pathlib import Path\n\ndef test_entry():\n"
                "    tree=ast.parse(Path('app/clock.py').read_bytes())\n"
                f"    assert '{action}' in [x.name for x in tree.body if isinstance(x,ast.FunctionDef)]\n"
            ),
            visible_example=[k, k],
            contract="Add a sample.",
            before=sha(self.code(k - 1).encode()),
        )

    def script(self, n, k):
        return {"app/clock.py": self.code(k), packet.SPECIMEN: '{"n":' + str(k) + "}\n"}


def inputs(source, cell, history, trial):
    n, k = cell["line"], cell["step"]
    prior = history.get((n, cell["arm"]), [])
    exact(len(prior), k - 1)
    return dict(
        batch="p" + trial[:16],
        cell=cell,
        ticket=source.ticket(n, k),
        history=prior,
        initial=source.initial(n),
    )


def accepted(ticket, delivery, receipt):
    meter.token(receipt)
    return dict(
        ticket=ticket, receipt=receipt, **{k: delivery[k] for k in ("script", "commit", "base")}
    )


def candidate(data, script, output, base):
    ticket = data["ticket"]
    path = "app/" + ticket["app"] + ".py"
    exact(sorted(output), sorted(["base", "commit", "script", "build", "observation"]))
    exact(output["script"], script)
    exact(output["build"], ticket["build"])
    exact(sorted(script), sorted([path, packet.SPECIMEN]))
    exact(output["base"], base)
    need(
        len(output["commit"]) == 40
        and bytes.fromhex(output["commit"]).hex() == output["commit"]
    )
    need(output["commit"] != base)
    meter.observation(data["cell"], output["observation"])


def position(book, data, source):
    cell = data["cell"]
    key = cell["line"], cell["step"]
    answer = base = None
    start = time.monotonic()
    with installer.session("delivery") as (child, build):
        exact(build, review.build_spec(), "INSTALL")
        book.begin(cell, digest(data))
        send(data, child.stdin)
        while True:
            msg = installer.line(child, 260)
            need(time.monotonic() - start <= 1200, "SESSION_TIMEOUT")
            op = msg.pop("op")
            if op == "reserve":
                result = book.reserve(**msg)
            elif op == "arrived":
                result = book.arrived(**msg)
            elif op == "settle":
                result = book.settle(**msg)
            elif op == "open":
                need(answer is None)
                exact(sorted(msg), ["base", "path"])
                exact(msg["path"], "app/" + data["ticket"]["app"] + ".py")
                base = msg["base"]
                answer = source.script(*key)
                book.open(answer, base)
                result = answer
            else:
                exact([op, sorted(msg)], ["delivered", ["delivery"]])
                need(answer is not None)
                output = msg["delivery"]
                candidate(data, answer, output, base)
                result = digest(output)
            send({"op": op, "reply": result}, child.stdin)
            if op == "delivered":
                exact(installer.line(child), "SEALED")
                break
    # Both the isolated session and the post-use installation check have closed.
    receipt = book.deliver(output)
    return accepted(data["ticket"], output, receipt)


def perform(folder, source, cells, code):
    directory(folder)
    need(not list(folder.iterdir()), "PRESERVE")
    (folder / "ledger").mkdir(mode=0o700)
    history = {}
    with Passive(folder / "arrivals") as sink:
        book = meter.Book(folder / "ledger", code, cells, sink)
        for number, cell in enumerate(cells, 1):
            print("BEGIN", number, flush=True)
            exact(version(), code, "DRIFT")
            request = inputs(source, cell, history, book.trial)
            current = position(book, request, source)
            history.setdefault((cell["line"], cell["arm"]), []).append(current)
            print("CLOSED", number, book.stats.count, book.last[:12], flush=True)
        exact(version(), code)
        book.finish()
    print("RECORDED", book.position, book.stats.count, book.last, flush=True)


def check(folder, source, cells, code):
    from . import recount

    deliveries, _, _ = recount.reconstruct(folder, source, cells, code)
    print("OBJECTS_VERIFIED", graph.verify(source, cells, deliveries), flush=True)


def main():

    (mode,) = sys.argv[1:]
    disconnected()
    design.verify(list(design.plan()))
    if mode == "split":
        warmup.prepare()
        print("CLEAN", flush=True)
        return
    code = version()
    if mode == "smoke":
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            practice = [
                dict(step=k, line=1, arm=arm, rank=r)
                for k, arms in ((1, "BGN"), (2, "BGN"))
                for r, arm in enumerate(arms, 1)
            ]
            perform(Path(tmp), Practice(), practice, code)
            check(Path(tmp), Practice(), practice, code)
    elif mode == "exercise":
        dry = Path("/practice").exists()
        exact([Path(p).exists() for p in ("/seeds", "/tickets", "/scripts")], [not dry] * 3)
        source = warmup.Samples(Path("/practice")) if dry else Sealed()
        cells = warmup.PLAN if dry else meter.STEPS
        perform(OUT, source, cells, code)
        check(OUT, source, cells, code)
    else:
        from . import judge

        need(mode in ("grade", "audit"))
        judge.main(mode, code)
    print("CLEAN", flush=True)


if __name__ == "__main__":
    isolated_main(main)
