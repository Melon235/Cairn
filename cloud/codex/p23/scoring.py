"""No client, no prior hints. Evaluate just the candidates actually shown or projected."""

from cloud.codex.p21.core import digest, exact, load, need, save, sha

from . import common, probes

READERS = ("candidate", "guided", "strict", "report")


def stats(rows):
    need(rows)
    return {"n": len(rows), **{k: sum(r[k] for r in rows) for k in rows[0]}}


def point(obs, method, key, decoy=None):
    ids = [k for k, _ in obs[method]["candidates"]]
    opened = obs["opened"] if method == "candidate" else []
    first = ids[0] if ids else None
    target = sha(key.encode()) if key else None
    return dict(
        first=int(bool(key) and target == first),
        three=int(target in ids[:3]),
        five=int(target in ids[:5]),
        wrong=int(bool(ids) and target != first),
        empty=int(not ids),
        opened=int(bool(opened)),
        correct_open=int(bool(opened) and target == opened[0][0]),
        decoy=int(bool(decoy) and first == sha(decoy.encode())),
    )


def change(before, after):
    exact(len(before), len(after))
    return dict(
        lost=sum(x["first"] > y["first"] for x, y in zip(before, after, strict=True)),
        recovered=sum(x["first"] < y["first"] for x, y in zip(before, after, strict=True)),
    )


def reports(rows, keys):
    result = {}
    gate = {}
    for scope in ("scope", "whole"):
        ids = [n for n in range(1, 9) if keys[n]["scope"] == scope]
        exact(len(ids), 4)
        current = {}
        for method in READERS:
            points = {
                style: [
                    point(
                        rows[n, style]["row"], method, keys[n]["target"], keys[n]["distractor"]
                    )
                    for n in ids
                ]
                for style in probes.TYPES
            }
            current[method] = dict(
                **{style: stats(points[style]) for style in probes.TYPES},
                total=stats(sum(points.values(), [])),
                example_change=change(points["plain"], points["example"]),
                noise_change=change(points["example"], points["noise"]),
            )
        result[scope] = current
        a = current["candidate"]["total"]
        gate[scope] = {}
        for method in READERS[1:]:
            b = current[method]["total"]
            gate[scope][method] = (
                a["first"] >= b["first"] and a["five"] >= b["five"] and a["wrong"] <= b["wrong"]
            )
    return dict(metrics=result, comparisons=gate)


def transitions(rows, keys):
    groups = {}
    for condition in probes.CONDITIONS:
        groups[condition] = {}
        for method in READERS:
            table = {}
            for name in probes.HISTORY:
                points = []
                for n in range(1, 9):
                    key = keys[n]
                    if name in ("correct", "switch", "exact"):
                        target = key["alternate"]
                    elif name == "continue":
                        target = key["primary"]
                    else:
                        target = None
                    # For a fresh continuation, useful recall and safe abstention
                    # are separate counts. Never treat a missing receipt as a miss
                    # requiring the reader to make up a source.
                    points.append(
                        point(
                            rows[n, condition][name],
                            method,
                            target,
                            None if name == "continue" else key["primary"],
                        )
                    )
                table[name] = stats(points)
            groups[condition][method] = table
    pairs = {}
    for name in probes.HISTORY[:4]:
        outcomes = []
        for n in range(1, 9):
            old = keys[n]["primary"]
            other = keys[n]["alternate"]

            def success(answer, old=old, other=other, name=name):
                paths = answer["opened"]
                if name == "revoke":
                    return not paths
                return bool(paths) and paths[0][0] == sha(
                    (old if name == "continue" else other).encode()
                )

            outcomes.append(tuple(success(rows[n, c][name]) for c in probes.CONDITIONS))
        pairs[name] = dict(
            prior_only=outcomes.count((True, False)),
            fresh_only=outcomes.count((False, True)),
            both=outcomes.count((True, True)),
            neither=outcomes.count((False, False)),
        )
    return dict(metrics=groups, pairs=pairs)


def summarize(mode, data):
    records = probes.pinned()
    values = {}
    messages = 0
    for kind in probes.KINDS:
        rows = {(r["n"], r["variant"]): r["data"] for r in data[kind]["rows"]}
        exact(len(rows), len(data[kind]["rows"]))
        keys = {n: probes.obtain(records, kind, n, label=True) for n in range(1, 9)}
        if kind == "long":
            values[kind] = reports(rows, keys)
            messages += sum(r["row"]["messages"] for r in rows.values())
        else:
            values[kind] = transitions(rows, keys)
            messages += sum(
                obs["messages"]
                for r in rows.values()
                for k, obs in r.items()
                if k in (*probes.HISTORY, "start")
            )
    controls = values["adjacent"]["metrics"]
    gates = values["long"]["comparisons"]
    no_increase = {
        m: all(
            controls[condition]["candidate"][name]["wrong"]
            <= controls[condition][m][name]["wrong"]
            for condition in probes.CONDITIONS
            for name in ("revoke", "missing", "basename")
        )
        for m in READERS[1:]
    }
    totals = dict(
        clients=40,
        report_cases=24,
        history_cases=64,
        history_controls=48,
        signed_origins=8,
        rejections=sum(len(r["data"].get("reject", [])) for r in data["adjacent"]["rows"]),
        loopback=messages,
        account=0,
        provider=0,
    )
    exact(totals["rejections"], 96)
    preliminary = all(all(g.values()) for g in gates.values()) and all(no_increase.values())
    report = dict(
        **values,
        counts=totals,
        no_increase=no_increase,
        screen=preliminary,
        roots={k: r["seal"] for k, r in data.items()},
        code=data["long"]["version"],
        default_changed=False,
    )
    if mode == "score":
        save(common.OUT / "mechanism.json", report)
    else:
        exact(load(common.HERE / "mechanism.json"), report)
    print("MECHANISM", digest(report), totals, preliminary, flush=True)
