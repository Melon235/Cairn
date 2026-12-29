"""Private contents stay off Git. Reopening requires a matching public commitment."""

from pathlib import Path

from cairn.safety import canonical, normalized
from cloud.codex.p21.core import HASH, digest, directory, exact, file, load, need, save, sha

from . import common, orders, plan

FILES = (
    "plan.py",
    "common.py",
    "sources.py",
    "public.json",
    "orders.py",
    "distribution.py",
    "assessment.py",
    "guest.py",
    "freeze.py",
    "custody.py",
    "lock.sh",
    "supervise.py",
)
ROLES = ("participant", "public", "responder", "judge")


def policy():
    return dict(
        version=1,
        source=common.fingerprint(FILES),
        dependencies=common.inputs(),
        protocol=plan.DOMAIN,
        batches={b: plan.validate(b, plan.schedule(b)) for b in plan.BATCHES},
    )


def compare(first, second):
    def checked(folder):
        directory(folder)
        return {f.name: load(f, private=True) for f in sorted(folder.iterdir())}

    a, b = checked(first), checked(second)
    exact(a, b, "NON_REPRODUCIBLE")
    keys = {
        f"{p}-{s}" for p, row in enumerate(orders.DRAFTS, 1) for s in range(1, len(row) + 1)
    }
    exact(sorted(a), sorted(keys | {"intent", "suites"}))
    need(a["intent"]["precheck"] is False)
    totals = {"passed": 1121, "skipped": 1, "total": 77, "in_scope": 53}
    exact({k: sum(row[k] for row in a["suites"].values()) for k in totals}, totals, "SUITES")
    grouped = 0
    for k in keys:
        entry = a[k]
        exact(sorted(entry), sorted(orders.MODES))
        exact(len({e["wheel"] for e in entry.values()}), 4, "WHEELS")
        for mode, value in entry.items():
            exact(value["label"], mode if mode != "outdated" else "previous")
            need(
                all(HASH.fullmatch(value[m]) for m in ("wheel", "group", "events", "installed"))
            )
            need(type(value["count"]) is int and value["count"] >= 14)
            grouped += value["count"]
    return dict(
        root=digest(a),
        source=a["intent"]["source"],
        totals=totals,
        upstream=a["suites"],
        orders=len(keys),
        versions=4 * len(keys),
        grouped=grouped,
        singles=20 * len(keys),
    )


def messages(brief):
    original = brief["request"]
    return [sha(canonical(original)), sha(normalized(original).encode())]


def label(p, i):
    need(
        type(i) is int
        and type(p) is int
        and 1 <= p <= 6
        and 1 <= i <= len(orders.DRAFTS[p - 1])
    )
    return f"{p}-{i}"


def seal(packets):
    base = common.OUT
    directory(base)
    need(not list(base.iterdir()), "SPENT")
    comparisons = compare(Path("/first"), Path("/second"))
    exact(comparisons["source"], digest(packets), "SOURCE_DRIFT")
    for role in ROLES:
        (base / role).mkdir(mode=0o700)
    records = {}
    for order in packets:
        item = orders.split(order)
        p = item["project"]
        for i, card in enumerate(item["cards"], 1):
            key = label(p, i)
            parts = {
                "participant": {
                    "brief": card["brief"],
                    "initial": item["initial"] if i == 1 else None,
                },
                **{r: card[r] for r in ROLES[1:]},
            }
            hashes = {r: digest(parts[r]) for r in ROLES}
            for role, content in parts.items():
                save(base / role / key, content)
            records[key] = dict(hashes=hashes, text=messages(card["brief"]))
    return common.attested(
        "orders", dict(policy=policy(), qualification=comparisons, records=records)
    )


def verify(note, *, replay=False):
    data = common.attest("orders", note)
    exact(data["policy"], policy(), "ORDER_POLICY")
    if replay:
        exact(data["qualification"], compare(Path("/first"), Path("/second")))
    keys = {
        label(p, i) for p, row in enumerate(orders.DRAFTS, 1) for i in range(1, len(row) + 1)
    }
    exact(sorted(data["records"]), sorted(keys))
    return data["records"]


def pinned():
    from .anchor import ORDERS

    path = common.HERE / "orders.json"
    exact(sha(file(path)), ORDERS, "ORDER_ANCHOR")
    return verify(load(path))


def read(records, role, p, i, *, base=common.VAULT):
    need(role in ROLES)
    key = label(p, i)
    row = load(base / role / key, private=True)
    exact(digest(row), records[key]["hashes"][role], "OPEN")
    if role == "participant":
        exact(messages(row["brief"]), records[key]["text"], "PROMPT")
    return row


def audit():
    records = pinned()
    exact(verify(load(common.HERE / "orders.json"), replay=True), records)
    base = common.VAULT
    directory(base)
    exact(sorted(p.name for p in base.iterdir()), sorted([*ROLES, "orders.json"]))
    need(
        file(base / "orders.json", private=True) == file(common.HERE / "orders.json"), "ANCHOR"
    )
    for role in ROLES:
        directory(base / role)
        exact(sorted(p.name for p in (base / role).iterdir()), sorted(records))
        for key in records:
            p, i = map(int, key.split("-"))
            read(records, role, p, i)
