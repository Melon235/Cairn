"""Verify the 72 client observations against independent source and release inventories."""

from collections import Counter
from pathlib import Path

from cloud.codex.p18.tasks import review
from cloud.codex.p18.tasks.catalogue import require

PATH = Path(__file__).with_name("clients.csv")
HEADER = tuple(
    "app arm stage exchanges route rendered first_hit detail files_sha256 check".split()
)
ROUTES = {"ENTRY", "MATCH", "SYMBOL", "PREVIOUS", "CONTINUATION", "ABSENT", "AMBIGUOUS"}


def validate(path=PATH):
    prior = review.clients(review.packages())
    got = {}
    for row in review.read(path, HEADER):
        app, arm, stage = row["app"], row["arm"], row["stage"]
        require(stage in {"1", "2", "3", "4"}, "Invalid stage")
        key = app, arm, int(stage)
        require(key in prior and key not in got, "Unexpected client")
        old = prior[key]
        require(
            row["files_sha256"] == old["files_sha256"] and row["check"] == old["check"],
            "Wrong delivery",
        )
        flags = [row[k] for k in ("rendered", "first_hit", "detail")]
        require(set(flags) <= {"0", "1"}, "Wrong flag")
        shown, hit, detail = map(int, flags)
        route = row["route"]
        require(
            hit <= detail <= shown
            and (arm != "B" or shown)
            and (route == "NATIVE" and not shown if arm == "N" else route in ROUTES)
            and (stage != "1" or route not in {"CONTINUATION", "PREVIOUS"})
            and (route not in {"ABSENT", "AMBIGUOUS"} or not detail)
            and (not detail or route in ROUTES)
            and (detail or route in {"NATIVE", "ABSENT", "AMBIGUOUS"}),
            "Impossible trace",
        )
        # One independent manifest read, at least one code read, one write, final answer.
        # A detail requires a read of the suggested file; a miss requires a second code read.
        count = 4 + int(arm == "B") + detail + int(detail and not hit)
        require(row["exchanges"] == str(count), "Unaccounted request")
        got[key] = row
    require(got.keys() == prior.keys(), "Incomplete run")
    return got


def summary(records):
    result = Counter()
    for (_, arm, step), r in records.items():
        result[arm] += 1
        result[r["route"]] += 1
        result["loopback"] += int(r["exchanges"])
        result["checked"] += int(r["check"] == "CHECKED")
        result["detail"] += int(r["detail"])
        result["rendered"] += int(r["rendered"])
        if arm != "N":
            result["initial" if step == 1 else "later"] += int(r["first_hit"])
    return dict(sorted(result.items()))


if __name__ == "__main__":
    print("Previous visibility", review.summary(review.clients(review.packages())))
    print("Installed first choice", summary(validate()))
