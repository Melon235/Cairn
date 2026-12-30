"""Compute all four scores from the same jobs; read labels only after verifying the chain."""

from cloud.codex.p21.core import digest, directory, exact, load, need, save
from cloud.codex.p23 import common

from .. import grade as reference
from .. import paired, plan


def observed(data):
    from . import corpus

    labels = corpus.answers()
    rows = []
    for key, variants in data["rows"]:
        project, case, scope = key
        label = labels[project, case, scope]
        target, decoy = label["target"], label["distractor"]
        for style in plan.STYLES:
            row = variants[style]
            point = reference.observation(row, target, decoy)
            initial = row["initial"]
            # This is a shadow control. Only the revised reader was used by dsh.
            control = dict(row, candidate=initial, detail=int(bool(initial["candidates"])))
            point["initial"] = reference.observation(control, target, decoy)["candidate"]
            rows.append(
                dict(
                    project=str(project),
                    case=case,
                    scope=scope,
                    style=style,
                    prior_route=row["prior_route"],
                    **point,
                )
            )
    exact(
        [(int(r["project"]), r["case"], r["scope"], r["style"]) for r in rows],
        plan.long_schedule(),
    )
    return rows


def comparison(rows):
    """Group each set of three phrasings, and also show the per-observation changes."""
    result = {}
    for scope in plan.SCOPES:
        part = [r for r in rows if r["scope"] == scope]
        groups = paired.group([dict(r, previous=r["initial"]) for r in part])
        result[scope] = dict(
            initial=reference.summary(part, "initial"),
            groups=groups["pairs"]["previous"],
            first=reference.contrast(part, "initial", 1),
            three=reference.contrast(part, "initial", 3),
            five=reference.contrast(part, "initial", 5),
        )
    return result


def main(mode):
    from . import lock, run

    need(mode in ("links", "auditlinks", "score", "audit"))
    directory(common.OUT)
    history = mode in ("links", "auditlinks")
    data = run.execute("history" if history else "cases", lock.IMAGE, audit=True)
    stamp = digest(data)
    value = dict(
        lab=lock.LAB,
        reader=lock.READER,
        grader=lock.GRADER,
        image=lock.IMAGE,
        inputs=stamp,
        seal=data["seal"],
    )
    if history:
        value["transitions"] = reference.transition(data)
        count = len(value["transitions"]["rows"])
    else:
        from . import sealed

        rows = observed(data)
        scopes = reference.describe(rows)
        value.update(
            rows=rows,
            scopes=scopes,
            changes=comparison(rows),
            corpus=sealed.CORPUS,
            screen=all(v["total"]["screen"] for v in scopes.values()),
        )
        count = len(rows)
    exact(digest(data), stamp)
    lock.verify()
    label = "links" if history else "results"
    path = common.OUT / (label + ".json")
    purpose = "p24-follow-" + label
    if not path.exists():
        need(mode in ("links", "score"))
        save(path, common.attested(purpose, value))
    record = load(path, private=True)
    exact(common.attest(purpose, record), value)
    print("SCORED", label, count, digest(record), flush=True)
