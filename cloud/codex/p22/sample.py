"""Additional out-of-sample check for the revised build. Exclude previously graded files."""

from cloud.codex.p20 import confirm
from cloud.codex.p21.core import digest, exact, need, sha

from . import selection

PREFIX = b"Cairn-2.2-disjoint-v1\0"


def sample(candidates):
    by_id = {}
    for item in candidates:
        exact(by_id.setdefault(item["identity"], item), item, "AMBIGUOUS_SUBJECT")
    candidates = list(by_id.values())
    rows = []
    used = {key: set() for key in ("identity", "base", "text")}
    targets = set()
    for project in (selection.DJ, *confirm.ROOTS):
        limit = 12 if project == selection.DJ else 4
        available = [
            r
            for r in candidates
            if r["project"] == project and confirm.SYMBOL.search(r["text"])
        ]
        count = 0
        for r in sorted(available, key=lambda x: sha(PREFIX + x["identity"].encode())):
            key = project, r["target"]
            if key in targets or any(r[k] in used[k] for k in used):
                continue
            targets.add(key)
            for k in used:
                used[k].add(r[k])
            rows.append(r)
            count += 1
            if count == limit:
                break
    need(0 < len(rows) == len(targets))
    return rows


def commitment(rows):
    return digest([[r["project"], r["identity"], r["base"], digest(r["text"])] for r in rows])


PLAN = "9efe48fa299643bd98076ff9694ec862b21e9fd21701aaf687477b325270d615"
INPUTS = "94332728e39b0476771474a1831180661b700bf4a541338fb55eb24a4d3be186"
LOCKS = "520d2aedef447e97f71a67ebdee71c35baaea1807f59d4567e536a53104f840f"
DJANGO = 3
COUNT = 16
FILES = 2218
PROMPTS = "982d842866070ff8910a89b4798ee732b701bb31f74d54de72bfddaed24f4bc1"
PROJECTS = {
    selection.DJ: 3,
    "matplotlib/matplotlib": 4,
    "pydata/xarray": 2,
    "scikit-learn/scikit-learn": 3,
    "sphinx-doc/sphinx": 4,
}
TRIALS = ("original", "example", "missing")


def locked(base):
    rows = sample(selection.candidates(base, disjoint=True))
    exact(commitment(rows), PLAN)
    exact([r["project"] for r in rows], projects())
    exact(sum(len(r.get("failed", ())) for r in rows), 6)
    exact(sum(len(r.get("controls", ())) for r in rows), 6)
    return rows


def projects():
    return [p for p, n in PROJECTS.items() for _ in range(n)]
