"""Fixed public retrieval cases. Labels are only used by the offline grader."""

import ast
import csv
from collections import Counter
from hashlib import sha256
from pathlib import Path

PATH = Path(__file__).with_name("questions.tsv")
DIGEST = "896417f261cfacec148994dc1c7006ec15ffcead17b188c938ee9bc0b1aac513"
ROOTS = {"dotenv": "src/dotenv", "sqlite": "sqlite_utils", "cairn": "src/cairn"}
# Stratified deterministic split. The question author also wrote the implementation.
# These 30 cases check transfer within a public set, not independent task selection.
REVIEW = {
    "dotenv": {"zh": 3, "mixed": 2, "en": 1},
    "sqlite": {"zh": 5, "mixed": 2, "en": 2},
    "cairn": {"zh": 7, "mixed": 4, "en": 4},
}
LIMIT = {"G": 3672, "B": 3160}


def cases():
    assert sha256(PATH.read_bytes()).hexdigest() == DIGEST
    with PATH.open(encoding="utf8") as handle:
        rows = {i: r for i, r in enumerate(csv.DictReader(handle, delimiter="\t"), 1)}
    assert len(set(r["question"] for r in rows.values())) == len(rows) == 120
    assert len(set((r["project"], r["module"], r["symbol"]) for r in rows.values())) == 120
    assert Counter(r["language"] for r in rows.values()) == {"zh": 60, "en": 30, "mixed": 30}
    assert Counter(r["project"] for r in rows.values()) == {
        "dotenv": 24,
        "sqlite": 36,
        "cairn": 60,
    }
    review = set()
    for project, counts in REVIEW.items():
        for language, n in counts.items():
            ids = [
                i
                for i, r in rows.items()
                if r["project"] == project and r["language"] == language
            ]
            ids.sort(key=lambda i: sha256(rows[i]["question"].encode()).digest())
            review.update(ids[:n])
    assert len(review) == 30
    for i, row in rows.items():
        row["split"] = "review" if i in review else "development"
        row["path"] = f"{ROOTS[row['project']]}/{row['module']}.py"
    return rows


def declaration(repo, row):
    node = ast.parse((repo / row["path"]).read_bytes())
    for part in row["symbol"].split("."):
        (node,) = [
            n
            for n in node.body
            if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name == part
        ]
    return f"{row['symbol']}:{node.lineno}"
