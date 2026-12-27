"""Recompute public outcomes and join the live client's file set to the installed package."""

import csv
import re
from collections import Counter

from .catalogue import HERE, PROJECT, distribution, fingerprint, require, tickets
from .mutations import FAULTS

ACCEPTANCE = (
    "app",
    "stage",
    "fault",
    "files_sha256",
    "older_wheel",
    "fault_wheel",
    "reference_wheel",
    "older_actions",
    "fault_actions",
    "reference_actions",
)
CLIENT = (
    "app",
    "arm",
    "stage",
    "local_exchanges",
    "dsh_visible",
    "guided_visible",
    "files_sha256",
    "dsh_rendered",
    "check",
)


def read(path, fields):
    require(
        path.is_file() and path.resolve() == path and path.stat().st_nlink == 1, "Invalid table"
    )
    with path.open(encoding="utf8", newline="") as stream:
        rows = list(csv.reader(stream, strict=True))
    require(
        rows and tuple(rows[0]) == fields and all(len(r) == len(fields) for r in rows),
        "Invalid columns",
    )
    return [dict(zip(fields, row, strict=True)) for row in rows[1:]]


def packages(path=HERE / "applications.csv"):
    rows = read(path, ACCEPTANCE)
    catalog = tickets()
    require(len(rows) == len(catalog) == len(FAULTS) == 24, "Incomplete grid")
    built = {}
    ancestors = {}
    seen = set()
    for r in rows:
        app = r["app"]
        require(app in PROJECT and r["stage"] in tuple("1234"), "Unknown application")
        n = int(r["stage"])
        key = app, n
        require(key not in built and catalog[key]["fault"] == r["fault"], "Unexpected stage")
        current = distribution(app, n)
        prior = distribution(app, n - 1)
        variant = distribution(app, n, FAULTS[r["fault"]])
        require(
            current[app + ".py"].startswith(prior[app + ".py"])
            and variant[app + ".py"].startswith(prior[app + ".py"])
            and current != variant
            and r["files_sha256"] == fingerprint(current),
            "Wrong product source",
        )
        hashes = [r[k] for k in ("older_wheel", "fault_wheel", "reference_wheel")]
        require(
            all(re.fullmatch(r"[0-9a-f]{64}", v) for v in hashes) and len(set(hashes)) == 3,
            "Invalid build",
        )
        if n > 1:
            require(ancestors.get(app) == hashes[0], "Discontinuous upgrade")
        added = set(hashes[int(n > 1) :])
        require(not seen & added, "Reused build")
        seen.update(added)
        ancestors[app] = hashes[-1]
        for label in ("older_actions", "fault_actions", "reference_actions"):
            require(
                re.fullmatch("[1-9][0-9]{0,3}", r[label]) and int(r[label]) >= 2 * n,
                "Missing actions",
            )
        built[key] = r
    require(len(seen) == 54 and built.keys() == catalog.keys(), "Incomplete deliveries")
    return built


def clients(built, path=HERE / "clients.csv"):
    rows = read(path, CLIENT)
    require(len(rows) == 72, "Incomplete client run")
    verified = {}
    for r in rows:
        app, arm = r["app"], r["arm"]
        require(arm in {"N", "G", "B"} and r["stage"] in tuple("1234"), "Unexpected client")
        n = int(r["stage"])
        key = app, arm, n
        require(
            (app, n) in built
            and key not in verified
            and r["files_sha256"] == built[app, n]["files_sha256"]
            and r["local_exchanges"] == ("4" if arm == "B" else "3")
            and r["check"] == ("CHECKED" if arm == "B" else "OFF"),
            "Client delivery mismatch",
        )
        flags = r["dsh_visible"], r["guided_visible"]
        rendered = r["dsh_rendered"]
        require(
            set(flags) <= {"0", "1"}
            and rendered in {"0", "1"}
            and (arm == "G" or rendered == str(int(arm == "B")))
            and (flags[0] == "0" or rendered == "1")
            and (arm != "N" or flags == ("0", "0"))
            and (arm == "N" or n == 1 or flags[1] == "1"),
            "Invalid lookup or missing handoff",
        )
        verified[key] = r
    require(
        verified.keys() == {(app, arm, n) for app, n in built for arm in "NGB"},
        "Missing client",
    )
    return verified


def summary(records):
    result = Counter()
    for (_, arm, step), r in records.items():
        result["exchanges"] += int(r["local_exchanges"])
        result[arm] += 1
        result[arm + "_rendered"] += int(r["dsh_rendered"])
        if arm != "N":
            part = "initial" if step == 1 else "later"
            for name in ("dsh", "guided"):
                result[part + "_" + name] += int(r[name + "_visible"])
    return dict(sorted(result.items()))


if __name__ == "__main__":
    installs = packages()
    delivered = clients(installs)
    print("ACCEPTED", len(installs), "MATCHED", len(delivered), summary(delivered))
