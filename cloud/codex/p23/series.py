"""Material and history commitments. The current brief is common to the four arms."""

import re
import tomllib
from pathlib import Path

from cairn.safety import canonical, normalized, scan
from cloud.codex.p21 import packet
from cloud.codex.p21.core import decode, digest, exact, need, sha

from . import common, orders


def resolve(meta):
    exact(sorted(meta), sorted([packet.MANIFEST, orders.NOTES]))
    scripts = tomllib.loads(meta[packet.MANIFEST])["project"]["scripts"]
    ticket = decode(meta[orders.NOTES].encode())
    selected = ticket["production"]
    need(selected in ticket["operator"].split() and selected in scripts, "BUSINESS")
    module, symbol = scripts[selected].split(":")
    need(symbol == "main" and re.fullmatch(r"[a-z_][a-z_0-9]*\.[a-z][a-z0-9]+", module))
    return "app/" + module.replace(".", "/") + ".py"


def restrict(delta, path):
    exact(sorted(delta), sorted([packet.SPECIMEN, path]), "WRITE_SET")
    for v in delta.values():
        need(type(v) is str and 0 < len(v.encode()) <= 32768)
        scan(v.encode())


def step(brief):
    ticket = decode(brief["meta"][orders.NOTES].encode())
    exact(ticket["contract"], brief["request"])
    need(brief["request"].strip() == brief["request"])
    scripts = tomllib.loads(brief["meta"][packet.MANIFEST])["project"]["scripts"]
    exact(brief["scope"], {1: "D", 2: "M"}[len(scripts)])
    return resolve(brief["meta"])


def inputs(seed, brief, prefix):
    files = seed.copy()
    exact(len({p.lower() for p in files}), len(files))
    for p in files:
        name = Path(p)
        need(
            str(name) == p
            and not name.is_absolute()
            and ".." not in name.parts
            and ".git" not in name.parts
            and p.startswith(("app/", "check/"))
        )
    for entry in prefix:
        path = step(entry["brief"])
        restrict(entry["delta"], path)
        files.update(entry["brief"]["meta"])
        exact(digest(common.hashes(files)), entry["start"], "LINE_BASE")
        files.update(entry["delta"])
        exact(digest(common.hashes(files)), entry["end"], "LINE_DELIVERY")
    files.update(brief["meta"])
    need(step(brief) in files)
    return files


def describe(job):
    cell = job["cell"]
    exact(len(job["history"]), cell["step"] - 1)
    for i, row in enumerate(job["history"], 1):
        exact(
            [row["cell"][k] for k in ("batch", "project", "step", "arm")],
            [cell["batch"], cell["project"], i, cell["arm"]],
            "LINE",
        )
        need(type(row["passed"]) is bool)
    text = job["brief"]["request"]
    exact(job["text"], [sha(canonical(text)), sha(normalized(text).encode())], "MESSAGE")
    exact(job["brief"]["scope"], cell["scope"])
    files = inputs(job["seed"], job["brief"], job["history"])
    material = digest([common.hashes(files), job["brief"], job["text"]])
    return dict(
        session=job["identity"],
        arm=cell["arm"],
        snapshot=digest(common.hashes(files)),
        material=material,
    )


def line(cell):
    return f"p{cell['project']}{cell['arm'].lower()}"


def prelude(cell):
    return cell["project"] == 6 and cell["batch"] == "practice"
