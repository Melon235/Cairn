"""Local lexical ranking microcheck. No stored memory, database, client startup or GPU."""

import json
import statistics
import tempfile
import time
from pathlib import Path

from cairn.dsh_search import HistoryTerms, LocalHistory
from cairn.evidence import TrustedRetrievalScope
from cairn.models import MemoryRecord
from cairn.safety import digest, sha


def corpus(root):
    records = []
    for i in range(1024):
        text = "".join(
            f"def calc_signal_{i}_{j}(input_data): return input_data\n" for j in range(50)
        )
        body = "\n".join(f"calc_signal_{i}_{j}:{j + 1}" for j in range(50))
        title = f"module_{i}.py"
        (root / title).write_text(text)
        records.append(
            MemoryRecord(
                kind="IMPLEMENTATION_FACT",
                title=title,
                body=body,
                scope={"concepts": ["cairn.history.python.v1"], "paths": [title]},
                sources=[
                    dict(
                        kind="code",
                        repo="shop",
                        code_commit="a" * 40,
                        source_id="file",
                        path=title,
                        content_sha256=sha(text.encode()),
                    )
                ],
                memory_id=f"source{i}",
                validation_state="source_checked",
                lifecycle="accepted",
                applicability={"channel": "main"},
                change_id="imported",
                created_at="2026-01-01T00:00:00+00:00",
                author="owner",
                code_commit="a" * 40,
            )
        )
    return TrustedRetrievalScope("f" * 40, "b" * 64, tuple(records), "a" * 64)


def run(root):
    scope = corpus(root)
    cache = HistoryTerms()
    results = []
    for t in range(9):
        task = "Evaluate interpolation for " + ", ".join(
            f"calc_signal_{offset + t}_20" for offset in (12, 176, 208, 309, 649, 667, 812, 993)
        )
        row = {"query": digest(task)}
        rankings = []
        for mode in ("fresh", "reused") if t % 2 == 0 else ("reused", "fresh"):
            local = LocalHistory(root=root, cache=cache if mode == "reused" else None)
            started = time.perf_counter()
            match = local.retrieve(task, scope)
            row[mode + "_ms"] = round(1000 * (time.perf_counter() - started), 3)
            rankings.append(digest([match.documents, local.locators, local.hits]))
        assert rankings[0] == rankings[1] and len(local.locators) == 8
        row.update(ranking=rankings[0], files_reused=cache.reused)
        results.append(row)
    medians = {
        k: statistics.median(r[k] for r in results[1:]) for k in ("fresh_ms", "reused_ms")
    }
    return {"files": 1024, "definitions": 51200, "after_first": medians, "pairs": results}


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable verification")
    with tempfile.TemporaryDirectory() as folder:
        print(json.dumps(run(Path(folder)), indent=2, sort_keys=True))
