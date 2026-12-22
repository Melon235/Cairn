"""Show only the two selected pairs. Never pool stopped attempts with submissions."""

import sys

from common import EXPANDED, HERE, PRIOR, QUESTIONS, original
from meter import FIELDS, charge
from runtime import read, sha


def cell(a, b, f):
    return f"{f(a)} / {f(b)}"


def flag(n):
    return int(bool(n))


def table(include_new):
    reference = original()
    groups = [("旧截断", PRIOR), ("旧放宽", EXPANDED)]
    if include_new:
        groups.append(("新版统一回归", HERE))
    print("每格均按原生 dsh / Cairn 排列。正值为节省。\n")
    print(
        "| 轮次 | 题号 | 交付 | 行为 | 严格 | 单故障 | 历史 | 旧口径返工 | 校正返工 | 请求 | token | 节省 |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for label, root in groups:
        frozen = root / "frozen.json"
        doc = read(root / "results.json")
        assert sha(frozen.read_bytes()) == doc["freeze_sha256"]
        entries = [s for s in doc["sessions"] if s["q"] in QUESTIONS]
        assert len(entries) == 4
        for row, job in zip(entries, reference["order"], strict=True):
            assert all(row[k] == v for k, v in job.items())
            assert row["tokens"] == sum(row[k] for k in FIELDS)
            assert row["peak_nano_usd"] == charge(row)
        for q in QUESTIONS:
            a, b = sorted((s for s in entries if s["q"] == q), key=lambda s: s["arm"])
            assert a["arm"] == "A" and b["arm"] == "B"
            assert a["available"] == b["available"]
            fields = [label, q, cell(a, b, lambda r: flag(r["session_end"] == "submitted"))]
            for k in ["behavior", "qualified"]:
                fields.append(cell(a, b, lambda r, k=k: flag(r[k])))
            fields.extend(
                [
                    cell(a, b, lambda r: f"{r['detected']}/{r['available']}"),
                    cell(a, b, lambda r: flag(r["historical"])),
                    cell(a, b, lambda r: r["rework"] if r["rework"] is not None else "—"),
                    cell(
                        a,
                        b,
                        lambda r: (
                            r["verification"]["corrected_rework"]
                            if r["verification"]["corrected_rework"] is not None
                            else "—"
                        ),
                    )
                    if root == HERE
                    else "—",
                    cell(a, b, lambda r: r["requests"]),
                    cell(a, b, lambda r: f"{r['tokens']:,}"),
                    f"{1 - b['tokens'] / a['tokens']:+.2%}"
                    if a["session_end"] == b["session_end"] == "submitted"
                    else "—",
                ]
            )
            print("| " + " | ".join(fields) + " |")
    print("\n横线表示证据不足或未成对交付。原始返工与校正返工分别报告。")


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in (["--prior"], ["--all"]):
        sys.exit("Choose --prior or --all with assertions enabled.")
    table(sys.argv[1] == "--all")
