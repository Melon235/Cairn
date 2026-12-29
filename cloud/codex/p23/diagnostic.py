"""Recompute diagnostics from the public counts without consulting sealed cases."""

from cloud.codex.p21.core import HASH, exact, need

from . import mechanism, pairs, probes, scoring

FIELDS = ("n", "first", "three", "five", "wrong", "empty", "opened", "correct_open", "decoy")


def point(row, n, candidate):
    exact(sorted(row), sorted(FIELDS))
    need(all(type(v) is int and 0 <= v <= n for v in row.values()))
    exact(row["n"], n)
    exact(row["first"] + row["wrong"] + row["empty"], n)
    need(row["first"] <= row["three"] <= row["five"] <= n - row["empty"])
    need(row["decoy"] <= row["wrong"])
    if candidate:
        exact(row["five"], row["three"])
        exact(row["opened"], n - row["empty"])
        exact(row["correct_open"], row["first"])
    else:
        exact([row["opened"], row["correct_open"]], [0, 0])


def checks(reports):
    exact(sorted(reports), ["comparisons", "metrics"])
    exact(sorted(reports["metrics"]), ["scope", "whole"])
    overall = {}
    for level in ("scope", "whole"):
        group = reports["metrics"][level]
        exact(sorted(group), sorted(scoring.READERS))
        for name, st in group.items():
            exact(
                sorted(st), sorted((*probes.TYPES, "total", "example_change", "noise_change"))
            )
            for style in probes.TYPES:
                point(st[style], 4, name == "candidate")
            exact(
                st["total"],
                {field: sum(st[k][field] for k in probes.TYPES) for field in FIELDS},
            )
            for kind, x, y in (
                ("example_change", "plain", "example"),
                ("noise_change", "example", "noise"),
            ):
                change = st[kind]
                exact(sorted(change), ["lost", "recovered"])
                need(all(type(n) is int for n in change.values()))
                lead = st[x]["first"]
                need(0 <= change["lost"] <= lead and 0 <= change["recovered"] <= 4 - lead)
                exact(st[y]["first"] - lead, change["recovered"] - change["lost"])
        a = group["candidate"]["total"]
        flags = {}
        for method in scoring.READERS[1:]:
            b = group[method]["total"]
            flags[method] = (
                a["first"] >= b["first"] and a["five"] >= b["five"] and a["wrong"] <= b["wrong"]
            )
        overall[level] = flags
    exact(overall, reports["comparisons"])
    return all(all(v.values()) for v in overall.values())


def transitions(data):
    exact(sorted(data), ["metrics", "pairs"])
    paired = data["pairs"]
    matrix = data["metrics"]
    exact(sorted(matrix), sorted(probes.CONDITIONS))
    for c in probes.CONDITIONS:
        exact(sorted(matrix[c]), sorted(scoring.READERS))
        for method in scoring.READERS:
            examples = matrix[c][method]
            exact(sorted(examples), sorted(probes.HISTORY))
            for key, row in examples.items():
                point(row, 8, method == "candidate")
                if key in ("revoke", "missing", "basename"):
                    exact(row["five"], 0, "NO_TARGET")
                if key == "continue":
                    exact(row["decoy"], 0)
    exact(sorted(paired), sorted(probes.HISTORY[:4]))
    for key, pair in paired.items():
        exact(sorted(pair), sorted(["prior_only", "fresh_only", "both", "neither"]))
        need(all(type(v) is int and 0 <= v <= 8 for v in pair.values()))
        exact(sum(pair.values()), 8)
        for c in probes.CONDITIONS:
            passed = "empty" if key == "revoke" else "correct_open"
            exact(matrix[c]["candidate"][key][passed], pair[c + "_only"] + pair["both"])
    return {
        m: all(
            matrix[c]["candidate"][k]["wrong"] <= matrix[c][m][k]["wrong"]
            for c in probes.CONDITIONS
            for k in ("missing", "basename", "revoke")
        )
        for m in scoring.READERS[1:]
    }


def validate(data):
    exact(
        sorted(data),
        sorted("code long adjacent counts no_increase roots default_changed screen".split()),
    )
    exact(mechanism.version(), pairs.ORIGINAL)
    exact(data["code"], pairs.ORIGINAL)
    exact(data["default_changed"], False)
    good = checks(data["long"])
    guard = transitions(data["adjacent"])
    exact(data["no_increase"], guard)
    exact(data["screen"], good and all(guard.values()))
    roots = data["roots"]
    exact(sorted(roots), ["adjacent", "long"])
    need(len(set(roots.values())) == 2 and all(HASH.fullmatch(x) for x in roots.values()))
    counters = data["counts"]
    opened = sum(s["candidate"]["total"]["opened"] for s in data["long"]["metrics"].values())
    opened += sum(
        row["opened"]
        for s in data["adjacent"]["metrics"].values()
        for row in s["candidate"].values()
    )
    # Each fresh start is also an observed contact, outside the fourteen
    # paired comparisons for each history. It contains one or three messages.
    origins = counters["loopback"] - 136 - 2 * opened
    need(type(origins) is int and 8 <= origins <= 24 and origins % 2 == 0)
    exact(
        counters,
        dict(
            clients=40,
            report_cases=24,
            history_cases=64,
            history_controls=48,
            signed_origins=8,
            rejections=96,
            loopback=counters["loopback"],
            account=0,
            provider=0,
        ),
    )
    return data["screen"]
