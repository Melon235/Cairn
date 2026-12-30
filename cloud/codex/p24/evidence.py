"""Reconstruct P2.4 end points from signed, anonymized, source-pinned public observations."""

from collections import Counter
from itertools import product

from cloud.codex.p21.core import HASH, ZERO, digest, exact, file, load, need, sha
from cloud.codex.p23 import common, probes

from . import (
    amendment,
    assign,
    challenge,
    checkpoints,
    corpus,
    effect,
    extension,
    grade,
    insights,
    lock,
    measure,
    modify,
    paired,
    plan,
    policy,
    retirement,
    sealed,
    verdict,
    witness,
)

HERE = measure.HERE
DEVELOPMENT = "a8eee7e4f856a3f038fa241d544332c93afd6cca0c5280beb8a30a6f01e7e9a9"
ROUTES = (
    "ABSENT",
    "AMBIGUOUS",
    "DIRECT",
    "SYMBOL",
    "PREVIOUS",
    "CONTINUATION",
    "ENTRY",
    "REPORT",
    "MATCH",
)


def record(name, purpose, expected):
    value = load(HERE / (name + ".json"))
    exact(digest(value), expected, "UNPINNED")
    return common.attest("p24-" + purpose, value)


def hashes(values):
    need(len(set(values)) == len(values))
    need(all(isinstance(v, str) and v != ZERO and HASH.fullmatch(v) for v in values))


def design():
    exact(plan.manifest(), lock.PLAN)
    exact(measure.source(), lock.READER)
    exact(measure.identity(), lock.LAB)
    exact(sha(file(HERE / "grade.py")), lock.GRADER)
    exact(modify.version(), policy.CONTROLLER)
    exact(verdict.version(), policy.GRADER)
    exact(probes.TYPES, plan.STYLES)


def inputs():
    index = corpus.pinned()
    public = record("corpus", "corpus", sealed.CORPUS)
    exact(digest(public), sealed.ELIGIBLE)
    releases = load(HERE / "releases.json")
    validate_inputs(public, index, releases, plan.PACKAGES, 4)
    return index


def validate_inputs(public, index, releases, packages, minimum):
    exact({k: v["version"] for k, v in releases.items()}, dict(packages))
    exact(sorted(public["projects"]), sorted(releases))
    exact(sorted(index), sorted({f"{p}-{i}-{s}" for p, i, s, _ in plan.long_schedule()}))
    subjects = []
    messages = []
    labels = []
    for p, (project, _) in enumerate(packages, 1):
        group = public["projects"][project]
        exact(group["files"], releases[project]["modules"])
        need(group["files"] >= minimum and group["bytes"] > 0)
        hashes([group["tree"], releases[project]["license_sha256"]])
        languages = Counter()
        for i in range(1, 5):
            a, b = [index[f"{p}-{i}-{s}"] for s in plan.SCOPES]
            exact(a | {"subjects": b["subjects"]}, b)
            subjects.extend(r["subjects"] for r in (a, b))
            labels.append(a["labels"])
            languages[a["language"]] += 1
            exact(len(a["texts"]), len(plan.STYLES))
            for step in a["texts"]:
                exact(len(step), 2)
                hashes(step)
                messages.append(step[0])
            tests = a["tests"]
            exact(sorted(tests), ["distractor", "interrupt", "positive", "sequence"])
            hashes(list(tests.values()))
        exact(dict(languages), dict(en=2, zh=2))
    for values in (subjects, messages, labels):
        hashes(values)


def view(r):
    for name in plan.READERS:
        item = r[name]
        exact(sorted(item), ["decoy", "files", "rank", "size"])
        need(all(type(y) is int for y in item.values()))
        need(0 <= item["rank"] <= item["files"] <= (3 if name == "candidate" else 8))
        need(0 < item["size"] <= plan.CONTEXT)
        need(
            item["decoy"] in (0, 1)
            and (not item["decoy"] or (item["files"] and item["rank"] != 1))
        )
    need(r["route"] in ROUTES)
    present = bool(r["candidate"]["files"])
    exact(present, r["route"] not in ("ABSENT", "AMBIGUOUS"))
    exact([r["opened"], r["messages"]], [int(present), 1 + 2 * int(present)])


def transitions(data):
    rows = data["rows"]
    schedule = list(product(range(1, 9), probes.CONDITIONS, probes.HISTORY))
    exact([(r["n"], r["condition"], r["kind"]) for r in rows], schedule)
    for r in rows:
        view(r)
        k = r["kind"]
        expected = (r["condition"] == "prior" and k == "continue") or k in (
            "exact",
            "correct",
            "switch",
        )
        exact(r["answer"], expected)
        if not expected:
            exact([r[name]["rank"] for name in plan.READERS], [0, 0, 0])
    counts = {}
    for condition in probes.CONDITIONS:
        groups = [r for r in rows if r["condition"] == condition]
        counts[condition] = {
            k: grade.compare([r for r in groups if r["kind"] == k]) for k in probes.HISTORY
        }
    exact(data["conditions"], counts)
    exact(data["blocked"], 96)
    # Eight predecessor observations, four with an opening and four without.
    exact(data["requests"], sum(r["messages"] for r in rows) + 4 * 3 + 4)
    good = sum(r["answer"] and r["candidate"]["rank"] == 1 for r in rows)
    harmful = sum(not r["answer"] and r["opened"] for r in rows)
    exact(data["screen"], good == 56 and harmful == 0)
    return dict(
        outcomes=len(rows),
        directed=good,
        harmful=harmful,
        ambiguous_opened={
            k: sum(bool(r[k]["files"]) for r in rows if r["kind"] == "basename")
            for k in plan.READERS
        },
        rejected=data["blocked"],
        messages=data["requests"],
        screen=data["screen"],
    )


def retrieval(data, *, development):
    rows = data["rows"]
    exact(data["reader"], lock.READER)
    exact(data["lab"], lock.LAB)
    hashes([data["seal"], data["inputs"]])
    if development:
        need("corpus" not in data)
        exact([(r["case"], r["style"]) for r in rows], list(product(range(1, 9), plan.STYLES)))
        exact(Counter(r["scope"] for r in rows), dict(limited=12, whole=12))
        hashes([data["seal"], data["history"]])
    else:
        exact(data["corpus"], sealed.CORPUS)
        exact(
            [(r["project"], r["case"], r["scope"], r["style"]) for r in rows],
            [(str(p), i, s, v) for p, i, s, v in plan.long_schedule()],
        )
    for r in rows:
        view(r)
    scopes = grade.describe(rows)
    exact(data["scopes"], scopes)
    exact(data["screen"], all(s["total"]["screen"] for s in scopes.values()))
    return dict(
        totals={s: v["total"] for s, v in scopes.items()},
        messages=sum(r["messages"] for r in rows),
        opened=sum(r["opened"] for r in rows),
        conditions=len(rows),
        screen=data["screen"],
    )


def development():
    data = record("development", "dev", DEVELOPMENT)
    return dict(old=retrieval(data, development=True), history=transitions(data["transitions"]))


def confirmations(main_hash, aux_hash):
    index = inputs()
    data = record("results", "independent", main_hash)
    main = retrieval(data, development=False)
    extra = record("challenge", "challenge", aux_hash)
    exact(extra["source"], main_hash)
    exact(extra["version"], challenge.version())
    hashes([main_hash, aux_hash, extra["commitment"], data["seal"]])
    issues = paired.principal(data["rows"], index)
    table = paired.challenges(extra["rows"], data["rows"])
    warnings = paired.risks(table)
    exact(
        [extra["issues"], extra["summary"], extra["risks"]],
        [issues, table, warnings],
    )
    return dict(
        **main,
        issues={k: v["together"] for k, v in issues.items()},
        detail=insights.ranking(data["rows"], index),
        widening=insights.widening(data["rows"]),
        examples=insights.example_pairs(extra["rows"], table),
        stress=warnings,
        stress_clear=not any(warnings.values()),
        extra=len(extra["rows"]) * len(paired.EXTRA),
    )


def applications():
    pins = assign.pinned()
    exact(sorted(pins), list("1234"))
    hashes([v["visible"] for v in pins.values()])
    for cell in pins.values():
        need(cell["initial"] != cell["commit"])
        hashes([cell[k] for k in ("subjects", "labels", "prior")])
        hashes(cell["tasks"])
        exact(len(cell["tasks"]), 6)
        versions = [cell["current"], cell["original"], *cell["alternatives"]]
        exact(len(versions), 4)
        for key in ("wheel", "answers"):
            hashes([v[key] for v in versions])
        for v in versions:
            exact([v["checks"], v["failures"]], [18, 0])
    return pins


def decisions(value, pins):
    exact(value["grade"], policy.GRADER)
    exact(value["applications"], assign.APPLICATIONS)
    marker = value["runs"]
    exact(marker["code"], policy.CONTROLLER)
    exact(marker["positions"], 96)
    hashes(
        [marker["tail"], marker["witness"], marker["events"], value["first"], value["second"]]
    )
    rows = value["rows"]
    stats = effect.summarize(rows)
    exact(marker["shadow"], stats["usage"]["shadow_nusd"])
    exact(value["summary"], stats)
    for row in rows:
        origin = pins[str(row["project"])]
        exact(row["written"], row["delivery"] != origin["visible"])
        if row["accepted"]:
            allowed = origin["alternatives"] if row["written"] else [origin["current"]]
            need(row["judgment"] in [digest(t) for t in allowed])
    return dict(
        positions=len(rows),
        blocks=len(rows) // 4,
        closed=marker["positions"],
        dsh_sessions=stats["dsh_sessions"],
        messages=stats["usage"]["messages"],
        checks_per_round=stats["checks_per_round"],
        installs_per_round=stats["installed_per_round"],
        rebuilt_twice=True,
        outcomes=insights.outcomes(rows),
        **stats["total"],
        screen=stats["screen"],
    )


def study(result_hash, prefix_hash):
    data = record("edits", "edits", result_hash)
    readings = decisions(data, applications())
    records = record("checkpoints", "continuation", prefix_hash)
    retired = record("retired", "retired", amendment.RETIRED)
    return dict(**readings, **continuation(data, records, retired))


def continuation(data, checkpoint, retired):
    """Never relabel a supplemental outcome as a receipt for the interrupted allocation."""
    exact(retired, retirement.fixed())
    marker = data["runs"]
    exact(
        sorted(marker),
        sorted(
            ("code", "supplement", "positions", "tail", "witness", "events", "shadow", "held")
        ),
    )
    exact(marker["code"], policy.CONTROLLER)
    exact(marker["positions"], len(plan.edits()))
    exact(marker["held"], plan.RESERVE)
    exact(marker["supplement"], extension.tranche())
    prefixes = checkpoint["prefixes"]
    exact(checkpoint, dict(runs=marker, retired=amendment.RETIRED, prefixes=prefixes))
    exact([digest(n) for n in prefixes], list(retirement.CUTS))
    observed = data["rows"]
    exact(len(observed), marker["positions"])
    previous = ZERO
    signatures = [retired[k] for k in ("claim", "opening", "tail", "witness")]
    signatures.extend(marker[k] for k in ("tail", "witness", "events", "supplement"))
    boundaries = list(checkpoints.CUTS[:-1])
    for n, note in zip(boundaries, prefixes, strict=True):
        p = common.attest("p24-cut", note)
        exact(
            p,
            dict(
                controller=policy.CONTROLLER,
                version=checkpoints.version(),
                positions=n,
                tail=p["tail"],
                witness=p["witness"],
                previous=previous,
                shadow=sum(row["shadow_nusd"] for row in observed[:n]),
            ),
        )
        signatures.extend([p["tail"], p["witness"]])
        previous = digest(note)
    hashes(signatures)
    cumulative = 0
    for i, r in enumerate(observed, 1):
        if i > retirement.PREFIX:
            extension.more(cumulative)
        else:
            witness.guard(cumulative)
        cumulative += r["shadow_nusd"]
        if i == retirement.PREFIX:
            exact(cumulative, retired["spent"])
    exact(cumulative, marker["shadow"])
    extension.more(cumulative)
    return dict(
        verified_prefixes=[*boundaries, retirement.PREFIX, len(observed)],
        interrupted=1,
        unknown_delivery_replayed=False,
        retired_offline_slot=retirement.STOPPED,
        initial_closed=retirement.PREFIX,
        supplemental=len(observed) - retirement.PREFIX,
        remaining_offline_reservation_nusd=marker["held"],
        uninterrupted=False,
    )
