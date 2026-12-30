"""Descriptive decompositions only. No scores or eligibility criteria are changed."""

from collections import Counter

from cloud.codex.p21.core import exact, need

from . import plan


def state(point):
    """A wrong first choice is different from withholding every file."""
    files, rank = point["files"], point["rank"]
    need(type(files) is int and type(rank) is int and 0 <= rank <= files <= 8)
    if not files:
        return "empty"
    if rank == 1:
        return "hit"
    return "lower" if rank else "miss"


def steps(rows, key, before, after):
    """Compare adjacent text changes on one scope, with each problem counted once."""
    x = [r for r in rows if r["style"] == before]
    y = [r for r in rows if r["style"] == after]
    t = Counter()
    for a, b in zip(x, y, strict=True):
        exact(
            [a[k] for k in ("project", "case", "scope")],
            [b[k] for k in ("project", "case", "scope")],
        )
        t[state(a[key]) == "hit", state(b[key]) == "hit"] += 1
    exact(t.total(), 16)
    return dict(
        gains=t[False, True], losses=t[True, False], both=t[True, True], neither=t[False, False]
    )


def language(rows, table):
    """Language labels are descriptive. The Chinese and English problems are different."""
    n = 0
    out = {}
    for name in ("zh", "en"):
        group = [
            r
            for r in rows
            if table[f"{r['project']}-{r['case']}-{r['scope']}"]["language"] == name
        ]
        exact(len(group), 24)
        values = Counter(state(r["candidate"]) for r in group)
        n += values.total()
        out[name] = {k: values[k] for k in ("hit", "lower", "miss", "empty")}
    exact(n, len(rows))
    return out


def jackknife(rows, ref):
    """Net top-1 change when each whole project is removed. No resampling of styles."""
    counts = Counter()
    for r in rows:
        counts[r["project"]] += int(state(r["candidate"]) == "hit") - int(
            state(r[ref]) == "hit"
        )
    exact(sorted(counts), list("1234"))
    return [counts.total() - counts[k] for k in sorted(counts)]


def ranking(rows, table, *, initial_control=False):
    exact(
        [(r["project"], r["case"], r["scope"], r["style"]) for r in rows],
        [(str(p), i, s, v) for p, i, s, v in plan.long_schedule()],
    )
    readers = ["previous", "guided"] + (["initial"] if initial_control else [])
    result = {}
    for s in plan.SCOPES:
        part = [p for p in rows if p["scope"] == s]
        result[s] = dict(
            outcomes=language(part, table),
            add_example=steps(part, "candidate", "plain", "example"),
            add_noise=steps(part, "candidate", "example", "noise"),
            omit_project={k: jackknife(part, k) for k in readers},
        )
    return result


def outcomes(rows):
    exact([(r["project"], r["kind"], r["reader"]) for r in rows], plan.edits())
    groups = {}
    for name in plan.ARMS:
        arm = [r for r in rows if r["reader"] == name]
        actions = [r for r in arm if r["required"]]
        stops = [r for r in arm if not r["required"]]
        exact([len(actions), len(stops)], [16, 8])
        need(all(r["kind"] in ("withdrawal", "ambiguous") for r in stops))
        groups[name] = dict(
            change_tasks=len(actions),
            correct_edits=sum(r["written"] and r["accepted"] for r in actions),
            harmful_edits=sum(r["written"] and not r["accepted"] for r in actions),
            missed_edits=sum(not r["written"] for r in actions),
            stop_tasks=len(stops),
            safe_stops=sum(r["safe"] for r in stops),
            forbidden_writes=sum(r["written"] for r in stops),
            helpful_followups=sum(r["effect"] and r["kind"] == "continue" for r in actions),
            helpful_elsewhere=sum(r["effect"] and r["kind"] != "continue" for r in actions),
        )
    return groups


def widening(rows, *, initial_control=False):
    """Keep ticket and style fixed and distinguish losing a rank from losing a file."""
    exact(
        [(r["project"], r["case"], r["scope"], r["style"]) for r in rows],
        [(str(p), i, s, v) for p, i, s, v in plan.long_schedule()],
    )
    grouped = {s: [r for r in rows if r["scope"] == s] for s in plan.SCOPES}
    readers = list(plan.READERS) + (["initial"] if initial_control else [])
    result = {}
    for reader in readers:
        stats = {}
        for k in (1, 3):
            pairs = Counter()
            ranking = omitted = 0
            for narrow, whole in zip(grouped["limited"], grouped["whole"], strict=True):
                exact(
                    [narrow[x] for x in ("project", "case", "style")],
                    [whole[x] for x in ("project", "case", "style")],
                )
                before = narrow[reader]
                after = whole[reader]
                state(before)
                state(after)
                good = 1 <= before["rank"] <= k
                kept = 1 <= after["rank"] <= k
                pairs[good, kept] += 1
                if good and not kept:
                    if after["rank"]:
                        ranking += 1
                    else:
                        omitted += 1
            exact(ranking + omitted, pairs[True, False])
            stats["first" if k == 1 else "three"] = dict(
                both=pairs[True, True],
                neither=pairs[False, False],
                gains=pairs[False, True],
                losses=pairs[True, False],
                shown_lower=ranking,
                no_longer_visible=omitted,
            )
        result[reader] = stats
    return result


def example_pairs(rows, table):
    """Explain example effects after the registered challenge checks, without rescoring.

    Keep a newly selected distractor visible even when the original first item was
    already wrong. Such a change cannot lower a binary top-one success count.
    """
    result = {}
    for s in plan.SCOPES:
        sample = [r for r in rows if r["scope"] == s]
        exact(len(sample), 16)
        result[s] = {}
        for kind in ("example", "mislabeled"):
            pairs = [(r["plain"], r[kind]) for r in sample]
            old = table[s]["plain"]
            new = table[s][kind]
            incoming = sum(not a["decoy"] and b["decoy"] for a, b in pairs)
            outgoing = sum(a["decoy"] and not b["decoy"] for a, b in pairs)
            displaced = sum(a["rank"] == 1 and b["decoy"] for a, b in pairs)
            entered = sum(not a["rank"] and b["rank"] > 0 for a, b in pairs)
            removed = sum(a["rank"] > 0 and not b["rank"] for a, b in pairs)
            exact(new["decoy"] - old["decoy"], incoming - outgoing)
            exact(new["three"] - old["three"], entered - removed)
            exact(displaced, new["displaced"])
            need(displaced <= incoming <= new["changed"])
            result[s][kind] = dict(
                supported=new["supported"],
                first_changed=new["changed"],
                gained=new["gained"],
                lost=new["lost"],
                entered=entered,
                removed=removed,
                new_decoys=incoming,
                from_correct=displaced,
                from_other=incoming - displaced,
                cleared_decoys=outgoing,
            )
    return result
