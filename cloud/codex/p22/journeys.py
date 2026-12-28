"""Counterbalance four deliveries with and without the preceding receipt. Local only."""

import base64
import subprocess
import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cairn.context import TaskScope
from cairn_continuity.handover import Receipt, concepts
from cloud.codex.p15 import claim
from cloud.codex.p15b.common import send
from cloud.codex.p21 import installer
from cloud.codex.p21.core import (
    HASH,
    ROOT,
    digest,
    directory,
    disconnected,
    exact,
    file,
    load,
    need,
    sha,
)

from . import chapters as plan
from . import field, lab, opening, replay

DOMAIN = "cairn-p22-offline-history-probe"
RESULT = "journeys.json"


def version():
    return digest(
        [
            replay.identity(),
            DOMAIN,
            {
                n: sha(file(lab.HERE / n))
                for n in ("journeys.py", "journey.py", "chapters.py", "opening.py", "field.py")
            },
        ]
    )


def snapshots():
    data = []
    for i, rev in enumerate(plan.REVISIONS):
        tree = {}
        for path in plan.PATHS[: plan.SIZES[i]]:
            tree[path] = subprocess.run(
                [
                    "/usr/local/bin/git",
                    "--no-replace-objects",
                    "cat-file",
                    "blob",
                    rev + ":src/" + path,
                ],
                cwd=ROOT,
                env=dict(
                    PATH="/usr/local/bin:/usr/bin:/bin",
                    GIT_CONFIG_NOSYSTEM="1",
                    GIT_CONFIG_GLOBAL="/dev/null",
                    GIT_NO_LAZY_FETCH="1",
                ),
                stdin=subprocess.DEVNULL,
                timeout=20,
                capture_output=True,
                check=True,
            ).stdout
        plan.check(tree, i)
        data.append(tree)
    return data


def encode(tree):
    return {k: base64.b64encode(body).decode("ascii") for k, body in tree.items()}


def payload(name, step, item, trees, link):
    proof = Receipt.model_validate(item)
    before, after = trees[step - 1 : step + 1]
    current = plan.check(after, step)
    plan.check(before, step - 1)
    status, primary = plan.decision(name, step)
    expected = Receipt(
        batch="archived",
        line=name,
        arm="G",
        step=step,
        project="timeline",
        workspace="p17",
        commit=proof.commit,
        topics=concepts(plan.QUESTIONS[name][step - 1][0]),
        scope_sha256=digest(TaskScope().model_dump(mode="json")),
        result=status,
        delivery_sha256=plan.TREES[step],
        primary=primary,
        changes=tuple(
            dict(path=p, content=current[p]) for p in sorted(after) if after[p] != before.get(p)
        ),
    )
    exact(item, expected.model_dump(mode="json"))
    return dict(domain=DOMAIN, previous=link, receipt=digest(item))


def observe(name, trees, anchor):
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes_raw().hex()
    link = anchor
    records = []
    with lab.session("journey") as (child, installation):
        send(dict(line=name, tree=encode(trees[0])), child.stdin)
        for step in range(1, 5):
            observed = installer.line(child, 420)
            link = digest([link, observed])
            row = dict(observed=observed)
            if step < 4:
                send(encode(trees[step]), child.stdin)
                item = installer.line(child)["record"]
                request = payload(name, step, item, trees, link)
                signature = claim.signed(request, key)
                claim.verify(signature, public, request)
                row.update(record=item, signature=signature)
                link = digest(signature)
                send(request["receipt"], child.stdin)
            else:
                send("END", child.stdin)
            print("TURN", name, step, flush=True)
            records.append(row)
        exact(installer.line(child), "SEALED")
    return dict(
        line=name, installation=installation, public=public, records=records, previous=anchor
    )


def outcome(actual, task, gold, tree):
    exact(
        sorted(actual),
        sorted("candidate guided arm input route shown detail messages opened".split()),
    )
    exact([actual["arm"], actual["input"]], ["G", digest(task)])
    need(actual["route"] in field.ROUTES | {"PREVIOUS", "CONTINUATION"})
    for key in ("candidate", "guided"):
        view = actual[key]
        exact(sorted(view), ["candidates", "size", "view"])
        need(
            HASH.fullmatch(view["view"])
            and type(view["size"]) is int
            and 0 < view["size"] <= 3672
        )
        keys = [k for k, _ in view["candidates"]]
        lengths = [s for _, s in view["candidates"]]
        need(len(keys) == len(set(keys)) <= 8 and set(keys) <= {sha(p.encode()) for p in tree})
        need(all(type(s) is int and s > 0 for s in lengths) and sum(lengths) < view["size"])
    opening.validate(actual, tree)
    opened = actual["opened"]
    seen = int(bool(opened))
    exact([actual["detail"], actual["messages"]], [seen, 1 + 2 * seen])
    need(type(actual["shown"]) is int and seen <= actual["shown"] <= 1)
    correct = bool(opened and gold and opened[0][0] == sha(gold.encode()))
    if not gold and not opened:
        category = "abstained"
    elif not opened:
        category = "missed"
    else:
        category = "read" if correct else "misled"
    return dict(outcome=category, route=actual["route"], requests=actual["messages"])


def verify(name, trees, data, anchor):
    exact(sorted(data), sorted(["line", "installation", "public", "records", "previous"]))
    exact([data["line"], data["previous"]], [name, anchor])
    rows = []
    last = None
    heads = set()
    revisions = set()
    link = anchor
    for step, (entry, tree, question) in enumerate(
        zip(data["records"], trees, plan.QUESTIONS[name], strict=True), 1
    ):
        expected = ["observed"] if step == 4 else ["observed", "record", "signature"]
        exact(sorted(entry), expected)
        actual = entry["observed"]
        exact(sorted(actual), ["cold", "guards", "head", "hot", "revision"])
        if step > 1:
            exact(actual["head"], last)
        for key, seen in (("head", heads), ("revision", revisions)):
            value = actual[key]
            need(len(value) == 40 and HASH.fullmatch(value + "0" * 24) and value not in seen)
            seen.add(value)
        need((step == 1) == (actual["cold"] is None))
        hot = outcome(actual["hot"], *question, tree)
        cold = outcome(actual["cold"], *question, tree) if step > 1 else None
        exact(actual["guards"], ["round", "content"] if step >= 3 else [])
        rows.append(dict(line=name, step=step, hot=hot, cold=cold))
        link = digest([link, actual])
        if step < 4:
            last = entry["record"]["commit"]
            request = payload(name, step, entry["record"], trees, link)
            claim.verify(entry["signature"], data["public"], request)
            link = digest(entry["signature"])
    return rows


def summary(rows):
    order = [(name, s) for name in plan.NAMES for s in range(1, 5)]
    exact([(r["line"], r["step"]) for r in rows], order)
    counters = {
        name: dict(read=0, abstained=0, misled=0, missed=0, requests=0)
        for name in ("first", "receipt", "fresh")
    }
    direct = helped = harmed = inappropriate = missed_route = 0
    for r in rows:
        exact(sorted(r), ["cold", "hot", "line", "step"])
        line, step = r["line"], r["step"]
        need(type(step) is int and (step == 1) == (r["cold"] is None))
        gold = plan.QUESTIONS[line][step - 1][1]
        for mode, key in [("first" if step == 1 else "receipt", "hot"), ("fresh", "cold")]:
            item = r[key]
            if item is None:
                need(key == "cold" and step == 1)
                continue
            exact(sorted(item), ["outcome", "requests", "route"])
            category = item["outcome"]
            need(
                category == "misled"
                or category in (("read", "missed") if gold else ("abstained",))
            )
            need(item["route"] in field.ROUTES | {"PREVIOUS", "CONTINUATION"})
            if mode != "receipt":
                need(item["route"] not in {"PREVIOUS", "CONTINUATION"})
            exact(item["requests"], 3 if category in {"read", "misled"} else 1)
            counters[mode][category] += 1
            counters[mode]["requests"] += item["requests"]
        if step > 1:
            success = {"read", "abstained"}
            warm, wipe = [r[k]["outcome"] in success for k in ("hot", "cold")]
            helped += warm and not wipe
            harmed += wipe and not warm
            route = r["hot"]["route"]
            desired = {"resume": "PREVIOUS", "topic": "CONTINUATION"}.get(
                plan.MODES[line][step - 1]
            )
            uses_prior = route in {"PREVIOUS", "CONTINUATION"}
            direct += uses_prior
            inappropriate += uses_prior and route != desired
            missed_route += desired is not None and route != desired
    return dict(
        groups=counters,
        receipt_routes=direct,
        helped=helped,
        harmed=harmed,
        inappropriate=inappropriate,
        missed_route=missed_route,
    )


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("journeys", "journey-audit"))
    collect = mode == "journeys"
    folder = Path("/output" if collect else "/audit")
    directory(folder)
    code = version()
    trees = snapshots()
    seal = code
    all_rows = []
    installation = None
    keys = set()
    names = [RESULT]
    for name in plan.NAMES:
        path = folder / (name + ".json")
        names.append(path.name)
        if collect and not path.exists():
            result = observe(name, trees, seal)
            exact(version(), code)
            field.commit(path, result)
        item = field.sealed(path)
        if installation is None:
            installation = item["installation"]
        exact(item["installation"], installation)
        need(item["public"] not in keys)
        keys.add(item["public"])
        all_rows.extend(verify(name, trees, item, seal))
        seal = digest(item)
    result = dict(
        version=code,
        seal=seal,
        installation=installation,
        signatures=len(plan.NAMES) * 3,
        guards=len(plan.NAMES) * 4,
        rows=all_rows,
        results=summary(all_rows),
    )
    path = folder / RESULT
    if collect and not path.exists():
        field.commit(path, result)
    exact(field.sealed(path), result)
    if not collect:
        exact(load(lab.HERE / RESULT), result)
    exact(sorted(p.name for p in folder.iterdir()), sorted(names))
    print("JOURNEYS", len(all_rows), digest(result), flush=True)


if __name__ == "__main__":
    lab.isolated(main)
