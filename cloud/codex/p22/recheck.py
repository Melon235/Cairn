"""Keep the transport-only development repeat separate from the original blind result."""

import sys
from collections import Counter
from pathlib import Path

from cairn.safety import normalized
from cloud.codex.p21.core import digest, directory, disconnected, exact, file, load, need, sha

from . import field, fieldscore, lab, upstream

FIRST = "db19692ee04f9259723ff0dc113d7ce7adc9fa72fc4d6f19c853f5cd05d88735"
RESULT = "recheck.json"


def changes(text):
    lf = text.replace("\r\n", "\n").replace("\r", "\n")
    if lf != normalized(text):
        return "BOTH" if lf != text else "NFC"
    return "LINES" if lf != text else "NONE"


def classify(old, new, kinds):
    need(len(old) == len(new) == len(kinds) == 30)
    groups = Counter()
    for previous, current, tag in zip(old, new, kinds, strict=True):
        need(tag in {"BOTH", "NFC", "LINES", "NONE"})
        for k in ("n", "project", "files", "within"):
            exact(previous[k], current[k])
        if previous["status"] == "OK":
            groups["prior_equal" if previous == current else "prior_changed"] += 1
        else:
            groups["restored" if current["status"] == "OK" else "still_unavailable"] += 1
        groups["original_" + previous["status"] + "_" + tag] += 1
    return dict(groups)


def seal():
    return digest(
        [
            upstream.grader(),
            {name: sha(file(lab.HERE / name)) for name in ("recheck.py", "recheck.sh")},
        ]
    )


def report():
    disconnected()
    (mode,) = sys.argv[1:]
    need(mode in ("grade", "audit"))
    directory(upstream.GRADED)
    marker, records = field.open_chain(Path("/audit"))
    current, _, _ = upstream.locate(marker, records)
    first = load(lab.HERE / "locations.json")
    exact(digest(first), FIRST)
    exact(fieldscore.summarize(first["rows"]), first["results"])
    exact(first["grader"], current["grader"])
    kinds = [changes(info["task"]) for info, _ in records]
    comparison = classify(first["rows"], current["rows"], kinds)
    artifact = dict(
        **current, previous=FIRST, comparison=comparison, transforms=kinds, audit=seal()
    )
    upstream.compare(RESULT, artifact, mode == "grade")
    exact(sorted(p.name for p in upstream.GRADED.iterdir()), [RESULT])
    print("RECHECK", len(records), digest(artifact), flush=True)


if __name__ == "__main__":
    lab.isolated(report)
