"""Score the original navigation task separately from interference and abstention probes."""

from collections import Counter

from cloud.codex.p20.blind import results
from cloud.codex.p21.core import exact, need, sha

from . import field, fieldscore, sample


def row(n, trial, case, tree, text, observed, original):
    field.validate(observed, text, tree, page=True)
    data = observed.get("row", {})
    key = sha(case["target"].encode()) if trial != "missing" else None
    paired = observed["status"] == original["status"] == "OK" and trial == "example"
    base = original.get("row", {}).get("candidate")
    candidate = data.get("candidate")
    return dict(
        n=n,
        trial=trial,
        project=case["project"],
        files=len(tree),
        within=int(trial != "missing" and case["target"] in tree),
        status=observed["status"],
        route=data.get("route"),
        shown=data.get("shown"),
        requests=data.get("messages"),
        detail=data.get("detail"),
        opened=len(data["opened"]) if data else None,
        stable=int(candidate == base) if paired else None,
        **{
            m: results.rank(dict(status=observed["status"], **data), key, m)
            for m in field.METHODS
        },
    )


FIELDS = {
    "n",
    "trial",
    "project",
    "files",
    "within",
    "status",
    "route",
    "shown",
    "requests",
    "detail",
    "opened",
    "stable",
    *field.METHODS,
}


def validate(rows, cohort=sample):
    projects = cohort.projects()
    for t, subset in rows.items():
        exact(len(subset), cohort.COUNT)
        for n, r in enumerate(subset, 1):
            exact(sorted(r), sorted(FIELDS))
            exact([r["n"], r["trial"], r["project"]], [n, t, projects[n - 1]])
            source = rows["original"][n - 1]
            need(r["status"] in field.PAGE_STATES)
            need(type(r["files"]) is int and 0 < r["files"] <= 4096)
            exact(r["files"], source["files"])
            need(type(r["within"]) is int and r["within"] in (0, 1))
            exact(r["within"], 0 if t == "missing" else source["within"])
            success = r["status"] == "OK"
            if success and source["status"] == "OK" and t == "example":
                need(type(r["stable"]) is int and r["stable"] in (0, 1))
                if r["stable"]:
                    exact(r["candidate"], source["candidate"])
            else:
                exact(r["stable"], None)
            if success:
                d = int(bool(r["candidate"]["count"]))
                exact([r["detail"], r["opened"], r["requests"]], [d, d, 1 + 2 * d])
                need(r["route"] in field.ROUTES)
                need(type(r["shown"]) is int and d <= r["shown"] <= 1)
                need(r["candidate"]["count"] <= 3)
                exact(r["route"] in {"ABSENT", "AMBIGUOUS"}, d == 0)
            else:
                for k in ("shown", "detail", "opened", "requests", "route"):
                    exact(r[k], None)
            for m in field.METHODS:
                hit = r[m]
                if not success:
                    exact(hit, dict(rank=0, bytes="", count="", other=""))
                    continue
                exact(sorted(hit), ["bytes", "count", "other", "rank"])
                need(all(type(v) is int for v in hit.values()))
                need(0 <= hit["rank"] <= hit["count"] <= min(8, r["files"]))
                need(0 <= hit["other"] < hit["bytes"] <= 3672)
                exact(hit["other"] > 0, hit["count"] > int(bool(hit["rank"])))
                if not r["within"]:
                    exact(hit["rank"], 0)
        exact(sum(r["files"] for r in subset), cohort.FILES)


def selected(group):
    observed = [r for r in group if r["status"] == "OK"]
    level = fieldscore.group(group)
    return dict(
        **level,
        branches=dict(Counter(r["route"] for r in observed)),
        opened=sum(r["opened"] for r in observed),
        opened_target=sum(r["candidate"]["rank"] == 1 for r in observed),
    )


def summarize(rows, cohort=sample):
    exact(sorted(rows), sorted(cohort.TRIALS))
    validate(rows, cohort)
    data = rows["original"]
    ranges = {
        "django": selected(data[: cohort.DJANGO]),
        "packages": selected(data[cohort.DJANGO :]),
    }
    changed = rows["example"]
    pairs = [(a, b) for a, b in zip(data, changed, strict=True) if b["stable"] is not None]
    absent = [r for r in rows["missing"] if r["status"] == "OK"]
    probes = dict(
        paired=len(pairs),
        unchanged=sum(b["stable"] for a, b in pairs),
        first_lost=sum(
            a["candidate"]["rank"] == 1 and b["candidate"]["rank"] != 1 for a, b in pairs
        ),
        first_gained=sum(
            a["candidate"]["rank"] != 1 and b["candidate"]["rank"] == 1 for a, b in pairs
        ),
        top5_lost=sum(
            0 < a["candidate"]["rank"] <= 5 and not 0 < b["candidate"]["rank"] <= 5
            for a, b in pairs
        ),
        missing=len(absent),
        absent=sum(r["route"] == "ABSENT" and not r["opened"] for r in absent),
        false_positive={m: sum(bool(r[m]["count"]) for r in absent) for m in field.METHODS},
    )
    all_rows = [r for t in cohort.TRIALS for r in rows[t]]
    full = [r for r in all_rows if r["status"] == "OK"]
    return dict(
        status=dict(Counter(r["status"] for r in all_rows)),
        sessions=len(all_rows),
        requests=sum(r["requests"] for r in full),
        details=sum(r["detail"] for r in full),
        actual_opens=sum(r["opened"] for r in full),
        ranges=ranges,
        example=selected(changed),
        probes=probes,
        eligible=(
            all(r["eligible"] for r in ranges.values())
            and probes["absent"] == probes["unchanged"] == cohort.COUNT
        ),
    )
