"""Split each private packet into participant, public check, responder and judge views."""

import ast
import re
import tomllib
from functools import lru_cache
from pathlib import Path

from cairn.safety import scan
from cloud.codex.p21 import packet
from cloud.codex.p21.core import IDENTIFIER, digest, exact, need, raw

from . import plan, sources

NOTES = "check/ticket.json"
# The responder cannot depend on the arm, hidden output or future turns.
# O exercises the superseded behavior. H exercises a public false positive.
# C exercises a correct first draft. No grade is assigned by this table.
DRAFTS = ("OCOC", "CHOC", "OCHC", "COCH", "O", "O")
MODES = ("reference", "previous", "fault", "outdated")
CHECK = '''"""Local, public regression check for the installed command."""
import json
from pathlib import Path
import subprocess


def test_example(tmp_path):
    here = Path(__file__).parent
    obj = json.loads((here/"example.json").read_text())
    exe = json.loads((here/"ticket.json").read_text())["production"]
    result = subprocess.run([exe,tmp_path/"db"],input=json.dumps(obj["request"]),
                            text=True,capture_output=True,timeout=8,check=True)
    assert json.loads(result.stdout) == obj["expected"]
'''


@lru_cache(maxsize=6)
def vendor(name):
    return {"app/" + p: v.decode() for p, v in sources.check(name)[2].items()}


def shape(order):
    exact(
        sorted(order),
        sorted(
            "project package dist command target preview runner view initial steps nonce".split()
        ),
    )
    p = order["project"]
    need(type(p) is int and 1 <= p <= 6)
    exact(order["package"], sources.roster()[p - 1])
    need(re.fullmatch("[0-9a-f]{48}", order["nonce"]))
    for key in ("dist", "command", "target", "preview"):
        need(IDENTIFIER.fullmatch(order[key]))
    need(order["target"] != order["preview"] and order["command"] != order["preview"])
    exact(len(order["steps"]), len(DRAFTS[p - 1]))
    last = order["initial"]
    for step in order["steps"]:
        exact(
            sorted(step),
            sorted(["action", "request", "operator", "cases", "control", "regression", *MODES]),
        )
        exact(step["previous"], last)
        last = step["reference"]
        need(IDENTIFIER.fullmatch(step["action"]))
        need(80 < len(step["request"].encode()) <= 2048)
        need(order["command"] in step["operator"] and order["preview"] in step["operator"])
        for key in MODES:
            body = step[key]
            ast.parse(body)
            scan(body.encode())
            need(80 <= len(body.encode()) < 1800)
        exact(len({step[k] for k in MODES}), len(MODES))
        cases = step["cases"]
        exact(sorted(cases), ["boundary", "hidden", "public", "test"])
        ids = set()
        for key, c in cases.items():
            exact(sorted(c), sorted(["request", *MODES[:3]]))
            exact(c["request"]["op"], step["action"])
            need(raw(c["reference"]) != raw(c["previous"]), "OLD")
            exact(raw(c["reference"]) != raw(c["fault"]), key == "boundary", "MUTANT")
            ids.add(digest(c["request"]["data"]))
        exact(len(ids), 4, "REUSED_CASE")
        extra = [step["control"], *step["regression"]]
        requests = [v["request"] for v in cases.values()] + [r for r, _ in extra]
        exact(len({r["id"] for r in requests}), len(requests), "ID_REUSE")
        need(all(raw(v["reference"]) != raw(v["previous"]) for v in cases.values()))
    return True


def manifest(order, scope, files, version):
    pkg = order["package"].replace("-", "_")
    entries = {order["command"]: pkg + "." + order["target"] + ":main"}
    if scope == "M":
        entries[order["preview"]] = pkg + "." + order["preview"] + ":main"
    else:
        exact(scope, "D")
    scripts = "\n".join(f'{k} = "{v}"' for k, v in sorted(entries.items()))
    packages = sorted(
        str(Path(p[4:]).parent).replace("/", ".") for p in files if p.endswith("/__init__.py")
    )
    text = f"""[build-system]
requires = ["setuptools==82.0.0","wheel==0.46.3"]
build-backend = "setuptools.build_meta"

[project]
name = "offline-{order["dist"]}"
version = "1.{version}.0"
requires-python = ">=3.11"
license-files = ["LICENSE"]

[project.scripts]
{scripts}

[tool.setuptools]
packages = {raw(packages).decode()}
"""
    exact(tomllib.loads(text)["project"]["scripts"], entries)
    return text


def specimen(case):
    return raw(dict(request=case["request"], expected=case["reference"][1])).decode() + "\n"


def initial(order):
    base = "app/" + order["package"].replace("-", "_") + "/"
    path = base + order["target"] + ".py"
    app = vendor(order["package"]).copy()
    extra = {
        path: order["initial"],
        base + "ledger.py": order["runner"],
        base + order["preview"] + ".py": order["view"],
        packet.CHECK: CHECK,
    }
    need(not set(extra) & app.keys(), "COLLISION")
    app.update(extra)
    app[packet.MANIFEST] = manifest(order, "D", app, 0)
    return path, app


def split(order):
    shape(order)
    p = order["project"]
    path, app = initial(order)
    cards = []
    for i, step in enumerate(order["steps"], 1):
        scope = plan.SCOPES[p - 1][i - 1] if p <= 4 else ("D" if p == 5 else "M")
        sample = step["cases"]["public"]
        ticket = dict(
            operator=step["operator"],
            production=order["command"],
            usage="Send one JSON body on stdin. The first argument is a durable state file.",
            contract=step["request"],
            example=sample["request"],
            expected=sample["reference"][1],
        )
        meta = {
            packet.MANIFEST: manifest(order, scope, app, i),
            NOTES: raw(ticket).decode() + "\n",
        }
        for v in meta.values():
            scan(v.encode())
        public = dict(
            command=order["command"],
            preview=order["preview"] if scope == "M" else None,
            example=[sample["request"], sample["reference"]],
            control=step["control"],
        )
        exercise = DRAFTS[p - 1][i - 1]
        draft = step[dict(C="reference", H="fault", O="outdated")[exercise]]
        answer = specimen(step["cases"]["test"])
        choice = dict(first=draft, revision=step["reference"], test=answer)
        judge = dict(
            cases=step["cases"],
            regression=step["regression"],
            versions={k: step[k] for k in MODES},
            test=answer,
            path=path,
        )
        brief = dict(meta=meta, request=step["request"], scope=scope)
        cards.append(dict(brief=brief, public=public, responder=choice, judge=judge))
    return dict(project=p, initial=app, cards=cards)


def position(library, project, step):
    item = library[project - 1]
    exact(item["project"], project)
    need(1 <= step <= len(item["cards"]))
    return item["cards"][step - 1]


def snapshot(item, step):
    """Independent trusted releases. Never used to replace a participant tree."""
    files = item["initial"].copy()
    for card in item["cards"][:step]:
        files.update(card["brief"]["meta"])
        files[card["judge"]["path"]] = card["judge"]["versions"]["reference"]
        files[packet.SPECIMEN] = card["judge"]["test"]
    return files
