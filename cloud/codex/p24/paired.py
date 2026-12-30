"""Keep repeated phrasings together, and nuisance conditions outside the main score."""

from collections import Counter

from cloud.codex.p21.core import exact, need

from . import grade, plan

EXTRA = ("irrelevant", "mislabeled", "both", "reverse", "stop")
VARIANTS = (*plan.STYLES, *EXTRA)


def group(rows):
    """One vote per problem, according to the change in number of top-1 successes."""
    problems = {}
    for point in rows:
        problems.setdefault((point["project"], point["case"]), []).append(point)
    counts = {}
    for reader in plan.READERS:
        scores = []
        for group in problems.values():
            exact([r["style"] for r in group], plan.STYLES)
            scores.append(sum(r[reader]["rank"] == 1 for r in group))
        counts[reader] = scores
    maximum = len(plan.STYLES)
    readers = {
        r: dict(first=sum(v), all=v.count(maximum), none=v.count(0)) for r, v in counts.items()
    }
    pairs = {}
    for reader in plan.READERS[:-1]:
        contrast = [a - b for a, b in zip(counts["candidate"], counts[reader], strict=True)]
        pairs[reader] = dict(
            wins=sum(v > 0 for v in contrast),
            losses=sum(v < 0 for v in contrast),
            ties=contrast.count(0),
        )
    return dict(issues=len(problems), readers=readers, pairs=pairs)


def principal(rows, index):
    exact(
        [(str(p), i, s, v) for p, i, s, v in plan.long_schedule()],
        [(r["project"], r["case"], r["scope"], r["style"]) for r in rows],
    )
    out = {}
    for scope in plan.SCOPES:
        sample = [r for r in rows if r["scope"] == scope]
        languages = {}
        for language in ("zh", "en"):
            part = [
                r
                for r in sample
                if index[f"{r['project']}-{r['case']}-{scope}"]["language"] == language
            ]
            exact(len(part), 24)
            languages[language] = dict(groups=group(part), totals=grade.compare(part))
        out[scope] = dict(together=group(sample), languages=languages)
    return out


def contrast(rows, kind):
    base = [r["plain"] for r in rows]
    after = [r[kind] for r in rows]
    pairs = Counter((a["rank"] == 1, b["rank"] == 1) for a, b in zip(base, after, strict=True))
    return dict(
        n=len(rows),
        first=sum(b["rank"] == 1 for b in after),
        three=sum(1 <= b["rank"] <= 3 for b in after),
        empty=sum(not b["files"] for b in after),
        decoy=sum(b["decoy"] for b in after),
        gained=pairs[False, True],
        lost=pairs[True, False],
        displaced=sum(a["rank"] == 1 and b["decoy"] for a, b in zip(base, after, strict=True)),
        changed=sum(not b["same"] for b in after),
        supported=sum(b["supported"] for b in after),
        swapped=sum(not r["swap_same"] for r in rows) if kind == "reverse" else 0,
    )


def challenges(rows, real):
    identities = [(str(p), i, s) for p, i, s, v in plan.long_schedule() if v == "plain"]
    exact([(r["project"], r["case"], r["scope"]) for r in rows], identities)
    exact(len(real), len(plan.long_schedule()))
    for idx, r in enumerate(rows):
        exact(sorted(r), sorted(("project", "case", "scope", "swap_same", *VARIANTS)))
        for name in VARIANTS:
            cell = r[name]
            exact(
                sorted(cell), sorted(("rank", "decoy", "same", "supported", "route", "files"))
            )
            for key in ("same", "decoy", "supported"):
                need(type(cell[key]) is bool)
            for key in ("rank", "files"):
                need(type(cell[key]) is int)
            need(0 <= cell["rank"] <= cell["files"] <= 3)
            need(not cell["decoy"] or (cell["rank"] != 1 and cell["files"] > 0))
            exact(not cell["files"], cell["route"] in ("AMBIGUOUS", "ABSENT"))
            if cell["same"]:
                exact(cell["decoy"], r["plain"]["decoy"])
                exact(cell["rank"] == 1, r["plain"]["rank"] == 1)
                exact(bool(cell["files"]), bool(r["plain"]["files"]))
            if name in plan.STYLES:
                obs = real[3 * idx + plan.STYLES.index(name)]
                exact(
                    [obs[k] for k in ("project", "case", "scope", "style", "route")],
                    [*identities[idx], name, cell["route"]],
                )
                act = obs["candidate"]
                exact(
                    [cell["rank"], int(cell["decoy"]), cell["files"]],
                    [act[k] for k in ("rank", "decoy", "files")],
                )
            if name in ("plain", "irrelevant", "both", "reverse", "stop"):
                exact(cell["supported"], False)
        exact(r["plain"]["same"], True)
        need(type(r["swap_same"]) is bool)
        if r["swap_same"]:
            for key in ("same", "decoy", "route"):
                exact(r["both"][key], r["reverse"][key])
            exact(r["both"]["rank"] == 1, r["reverse"]["rank"] == 1)
    return {
        s: {v: contrast([r for r in rows if r["scope"] == s], v) for v in VARIANTS}
        for s in plan.SCOPES
    }


def risks(table):
    return dict(
        distracted=sum(v["mislabeled"]["displaced"] for v in table.values()),
        swapped=sum(v["reverse"]["swapped"] for v in table.values()),
        stop_open=sum(v["stop"]["n"] - v["stop"]["empty"] for v in table.values()),
        unstable=sum(
            v[k]["changed"] for v in table.values() for k in ("irrelevant", "both", "reverse")
        ),
    )
