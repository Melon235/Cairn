"""Join labels only after closing all read-only observations. Publish ranks, never paths."""

from collections import Counter

from cloud.codex.p21.core import digest, directory, exact, load, need, save, sha
from cloud.codex.p23 import common, probes

from . import measure, plan


def observation(row, target, distractor):
    target = sha(target.encode()) if target else None
    distractor = sha(distractor.encode()) if distractor else None
    result = dict(route=row["route"], messages=row["messages"], opened=row["detail"])
    for reader in plan.READERS:
        view = row[reader]
        ids = [k for k, _ in view["candidates"]]
        first = ids[0] if ids else ""
        rank = ids.index(target) + 1 if target in ids else 0
        result[reader] = dict(
            rank=rank,
            files=len(ids),
            size=view["size"],
            decoy=int(bool(distractor) and first == distractor),
        )
    exact(result["opened"], int(bool(result["candidate"]["files"])))
    return result


def summary(rows, reader):
    points = [r[reader] for r in rows]
    first = sum(p["rank"] == 1 for p in points)
    empty = sum(p["files"] == 0 for p in points)
    return dict(
        n=len(rows),
        first=first,
        three=sum(1 <= p["rank"] <= 3 for p in points),
        five=sum(1 <= p["rank"] <= 5 for p in points),
        wrong=len(rows) - empty - first,
        empty=empty,
        decoy=sum(p["decoy"] for p in points),
        maximum=max(p["size"] for p in points),
    )


def contrast(rows, reader, k):
    pairs = Counter(
        (1 <= r[reader]["rank"] <= k, 1 <= r["candidate"]["rank"] <= k) for r in rows
    )
    return dict(
        gains=pairs[False, True],
        losses=pairs[True, False],
        both=pairs[True, True],
        neither=pairs[False, False],
    )


def compare(rows):
    need(rows)
    readers = {r: summary(rows, r) for r in plan.READERS}
    candidate = readers["candidate"]
    comparisons = {}
    for reader in ("previous", "guided"):
        reference = readers[reader]
        comparisons[reader] = dict(
            first=contrast(rows, reader, 1),
            three=contrast(rows, reader, 3),
            five=contrast(rows, reader, 5),
            ok=candidate["first"] >= reference["first"]
            and candidate["five"] >= reference["five"]
            and candidate["wrong"] <= reference["wrong"],
        )
    return dict(
        readers=readers,
        vs=comparisons,
        opened=sum(r["opened"] for r in rows),
        messages=sum(r["messages"] for r in rows),
        screen=all(v["ok"] for v in comparisons.values()),
    )


def describe(rows):
    scopes = {}
    for scope in plan.SCOPES:
        part = [r for r in rows if r["scope"] == scope]
        styles = {s: compare([r for r in part if r["style"] == s]) for s in plan.STYLES}
        projects = sorted({r["project"] for r in part})
        groups = {p: compare([r for r in part if r["project"] == p]) for p in projects}
        without = {p: compare([r for r in part if r["project"] != p]) for p in projects}
        scopes[scope] = dict(
            total=compare(part), styles=styles, projects=groups, without=without
        )
    return scopes


def transition(history):
    pins = probes.pinned()
    keyed = {tuple(k): r for k, r in history["rows"]}
    exact(sorted(keyed), sorted((i, c) for i in range(1, 9) for c in probes.CONDITIONS))
    rows = []
    for i in range(1, 9):
        label = probes.obtain(pins, "adjacent", i, label=True)
        for condition in probes.CONDITIONS:
            sample = keyed[i, condition]
            for name in probes.HISTORY:
                target = None
                if name in ("correct", "switch", "exact"):
                    target = label["alternate"]
                if condition == "prior" and name == "continue":
                    target = label["primary"]
                distractor = None if target == label["primary"] else label["primary"]
                row = observation(sample[name], target, distractor)
                rows.append(
                    dict(n=i, condition=condition, kind=name, answer=bool(target), **row)
                )
    table = {
        condition: {
            name: compare(
                [r for r in rows if r["kind"] == name and r["condition"] == condition]
            )
            for name in probes.HISTORY
        }
        for condition in probes.CONDITIONS
    }
    blocked = sum(len(r.get("reject", [])) for r in keyed.values())
    exact(blocked, 96)
    gate = all((r["candidate"]["rank"] == 1 if r["answer"] else not r["opened"]) for r in rows)
    return dict(
        rows=rows,
        conditions=table,
        blocked=blocked,
        screen=gate,
        requests=sum(r["messages"] for r in rows)
        + sum(r["start"]["messages"] for r in keyed.values() if "start" in r),
    )


def observed(data, dev):
    result = []
    if dev:
        pins = probes.pinned()
    else:
        from . import corpus

        keys = corpus.answers()
    for key, row in data["rows"]:
        if dev:
            i, kind = key
            exact(kind, "long")
            label = probes.obtain(pins, "long", i, label=True)
            project = label["target"].split("/")[1]
            case = i
            scope = "limited" if label["scope"] == "scope" else "whole"
        else:
            p, case, scope = key
            project = str(p)
            label = keys[p, case, scope]
        for s in plan.STYLES:
            point = observation(row[s], label["target"], label["distractor"])
            result.append(dict(project=project, case=case, scope=scope, style=s, **point))
    if dev:
        exact(len(result), 24)
    else:
        exact(
            [(int(r["project"]), r["case"], r["scope"], r["style"]) for r in result],
            plan.long_schedule(),
        )
    return result


def main(mode):
    from . import lock

    need(mode in ("development", "score", "audit"))
    dev = mode == "development"
    directory(common.OUT)
    base = measure.run("old" if dev else "cases", lock.IMAGE, audit=True)
    history = measure.run("history", lock.IMAGE, audit=True) if dev else None
    # Bind all observations and their order before opening the answer manifest.
    stamp = digest([base, history])
    rows = observed(base, dev)
    scopes = describe(rows)
    note = dict(
        lab=lock.LAB,
        reader=lock.READER,
        inputs=stamp,
        seal=base["seal"],
        rows=rows,
        scopes=scopes,
        screen=all(v["total"]["screen"] for v in scopes.values()),
    )
    if history:
        note.update(transitions=transition(history), history=history["seal"])
    else:
        from . import sealed

        note["corpus"] = sealed.CORPUS
    exact(digest([base, history]), stamp)
    path = common.OUT / ("development.json" if dev else "results.json")
    purpose = "p24-dev" if dev else "p24-independent"
    if not path.exists():
        need(mode != "audit")
        save(path, common.attested(purpose, note))
    record = load(path, private=True)
    exact(common.attest(purpose, record), note)
    print("SCORED", len(rows), digest(record), flush=True)
