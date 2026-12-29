"""The arm table stays outside the anonymous grader, even during independent replay."""

import secrets

from cloud.codex.p21 import packet
from cloud.codex.p21.core import HASH, digest, exact, need

from . import blind, common, custody, plan, render, series

PROJECTED = "ebbc6ae040840f54ac9bd93a007cdd463934d76ac4b1e40f9bebd7f5fc11184f"


def publication(records):
    views = {}
    for name in sorted(records):
        p, i = map(int, name.split("-"))
        row = custody.read(records, "participant", p, i)
        views[name] = digest(render.project(row["brief"]))
    exact(digest(views), PROJECTED, "PROJECTION")
    return views


def split(batch):
    return (1, 8) if batch == "practice" else (4, 16)


def history(cell, prefix):
    need(len(prefix) == (cell["step"] - 1) * split(cell["batch"])[1], "PREFIX")
    rows = []
    for left, r in zip(plan.schedule(cell["batch"]), prefix, strict=False):
        exact(r["cell"], left, "PREFIX_ORDER")
        if series.line(left) == series.line(cell):
            rows.append(r)
    exact(len(rows), cell["step"] - 1)
    return rows


def material(records, cell, prefix, code, transfer):
    plan.policy(cell)
    p, i = cell["project"], cell["step"]

    def read(role, step=i):
        return custody.read(records, role, p, step)

    seed = read("participant", 1)["initial"]
    brief = render.project(read("participant")["brief"])
    exact(i == 4, transfer is not None, "NO_RECEIVER")
    prior = history(cell, prefix)
    identity = digest([code, cell, digest(prior), transfer])
    job = dict(
        identity=identity,
        cell=cell,
        seed=seed,
        history=prior,
        brief=brief,
        text=custody.messages(brief),
    )
    series.describe(job)
    return job, read("responder"), read("public")


def draft(job, row, index):
    cell = job["cell"]
    exact(cell, row["claim"]["cell"])
    prior = job["history"][-1]["delta"] if job["history"] else None
    result = dict(
        project=cell["project"],
        step=cell["step"],
        prior=prior,
        delta=row["drafts"][index]["delta"],
    )
    blind.check_body(result)
    return result


def anonymize(group, secret):
    # A distinct salt is drawn for each grading session. Do not export this
    # table to the grader. Only the sorted random identifiers and specimens go.
    need(HASH.fullmatch(secret))
    table = {}
    bodies = {}
    for item in group:
        job, row = item["job"], item["row"]
        n = job["cell"]["number"]
        need(n not in table)
        table[n] = []
        for k in range(len(row["drafts"])):
            body = draft(job, row, k)
            name = digest([secret, n, k, digest(body)])
            need(name not in bodies)
            table[n].append(name)
            bodies[name] = body
        need(len(table[n]) in (1, 2))
    return table, dict(sorted(bodies.items()))


def mask(group):
    nonce = secrets.token_hex(32)
    table, bodies = anonymize(group, nonce)
    packet = common.attested("inbox", bodies)
    exact(blind.items(packet), bodies)
    key = common.attested(
        "assignment",
        dict(
            secret=nonce,
            commitment=digest(packet),
            count=len(bodies),
            inputs=digest([v["stamp"] for v in group]),
        ),
    )
    return key, packet


def unlock(group, sealed, anonymous, signed, *, second=False):
    key = common.attest("assignment", sealed)
    table, bodies = anonymize(group, key["secret"])
    exact(
        key,
        dict(
            secret=key["secret"],
            commitment=digest(anonymous),
            count=len(bodies),
            inputs=digest([v["stamp"] for v in group]),
        ),
    )
    exact(blind.items(anonymous), bodies, "PACKET_SUBSTITUTION")
    grades = blind.compare(anonymous, signed, individual=second)
    accepted = []
    for item in group:
        job, row = item["job"], item["row"]
        n = job["cell"]["number"]
        marks = [grades[k] for k in table[n]]
        initial = series.inputs(job["seed"], job["brief"], job["history"])
        if job["history"]:
            previous = job["history"][-1]["end"]
        else:
            previous = digest(common.hashes(job["seed"]))
        for check, mark, d in zip(item["local"]["tests"], marks, row["drafts"], strict=True):
            initial.update(d["delta"])
            exact(mark["history"], previous, "ANCESTOR")
            exact(mark["tree"], digest(common.hashes(initial)), "INSTALLED_TREE")
            exact(check["tree"], mark["tree"])
            if d["check"] is not None:
                exact(d["check"]["wheel"], mark["wheel"], "PUBLIC_BUILD")
            exact(d["delta"][packet.SPECIMEN], row["drafts"][0]["delta"][packet.SPECIMEN])
        exact(marks[-1]["tree"], row["result"]["end"])
        accepted.append(marks)
    return accepted


def snapshot(item, marks):
    job, row = item["job"], item["row"]
    value = row["result"]
    return dict(
        cell=job["cell"],
        brief=job["brief"],
        delta=row["drafts"][-1]["delta"],
        passed=marks[-1]["passed"],
        base=value["base"],
        commit=value["commit"],
        start=row["claim"]["run"]["snapshot"],
        end=value["end"],
        closed=item["stamp"],
        grade=digest(marks),
    )
