"""Render the per-PR ledger and reconcile misses from the sealed, anonymous evidence."""

import json
import math
import statistics
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAMES = {"pandas": "pandas", "sphinx": "Sphinx", "astropy": "Astropy"}
LOCAL = "lexical"
FULL = "rrf_bge"


def load(name):
    return json.loads((ROOT / name).read_bytes())


def pos(seq, key):
    return seq.index(key) + 1 if key in seq else "–"


def pair(a, b):
    return f"{a} → {b}"


def signed(values):
    up, down = values
    return f"+{up} / −{down}" if up or down else "0"


def pr_link(project, number):
    slug = project["repository"]
    return f"[{NAMES[project['project']]} #{number}](https://github.com/{slug}/pull/{number})"


def stage(path, case, record, catalog, skipped):
    if path in case["absent"]:
        return "起点不存在"
    if path not in catalog:
        return (
            "超过 384 KiB"
            if skipped[path]["reason"] == "SOURCE_BYTE_LIMIT"
            else "无可用定位或历史"
        )
    pools = record["pools"]
    if path not in pools["bm25"] and path not in pools["dense"]:
        return "两路前 20 均未命中"
    if path not in pools["rrf"]:
        return "两路至少一路命中，未进 RRF 前 20"
    arm = record["arms"][FULL]
    if path not in arm["parents"]:
        return "进入 RRF 前 20，未进重排后前五父证据"
    return "前五父证据"


def costs(timeline, timing):
    """Show the included client and server durations separately from elapsed wall time."""
    lines = [
        "",
        "## 分段耗时",
        "",
        "全部 30 题。每格是中位数 / P95，单位为毫秒。P95 取升序后向上取整的最近秩。"
        "外层包括 Node 进程，插件内部包括读取和渲染，服务端只计读取器处理时间。"
        "这三列相互包含，不相加。读取器启动单独计量。非首次包括未重复题和反序复查。",
        "",
        "| 模式 | 阶段 | 次数 | 外层 | 插件内部 | 服务端 |",
        "|---|---|---:|---:|---:|---:|",
    ]

    def summarize(values, check=None):
        if not values:
            return "—"
        mid = round(statistics.median(values), 3)
        high = sorted(values)[math.ceil(len(values) * 0.95) - 1]
        if check:
            assert check["n"] == len(values) and check["median"] == mid and check["p95"] == high
        return f"{mid:,.1f} / {high:,.1f}"

    for mode, label in (("lexical", "词法"), ("atlas-required", "混合")):
        rows = [r for r in timeline if r["mode"] == mode]
        fresh = [r for r in rows if "startup_ms" in r]
        warm = [r for r in rows if r["phase"] != "direct" and "startup_ms" not in r]
        groups = [
            ("单次命令", "direct", [r for r in rows if r["phase"] == "direct"]),
            ("读取器启动", "reader_start_ms", fresh),
            ("每块首条", "first", fresh),
            ("非首次", "subsequent", warm),
            ("其中未重复", "unrepeated", [r for r in warm if r["phase"] == "primary"]),
            ("其中复查", "repeat", [r for r in warm if r["phase"] == "repeat"]),
        ]
        for title, key, selected in groups:
            start = key == "reader_start_ms"
            field = "startup_ms" if start else "wall_ms"
            wall = summarize([r[field] for r in selected], timing[mode][key])
            client = summarize([r["client_ms"] for r in selected if not start])
            server = summarize(
                [
                    r["counters"]["reader"]["wall_ms"]
                    for r in selected
                    if not start and key != "direct"
                ]
            )
            lines.append(
                f"| {label} | {title} | {len(selected)} | {wall} | {client} | {server} |"
            )
    return lines


def render():
    pairs = load("results.json")["pairs"]
    projects = load("selection.json")["projects"]
    gaps = load("entry_gaps.json")
    counts = Counter()
    events = []
    timeline = []
    output = [
        "# 30 道公开 PR 的首次可见结果",
        "",
        "每个链接指向核验过的上游 PR。只使用标题检索。可达指目标文件存在于起点记忆目录。"
        "每行从本地词法到完整混合，命中和显示都按 PR 内不同路径计。增失是两份命中集合的差，"
        "某题可能同时新增和失去入口。前三只列正确数。耗时含客户端启动，单位为毫秒，"
        "带星号的请求是该读取进程首条，含首次加载。字节为插件实际渲染的 UTF-8 长度。",
        "",
        "以 [冻结协议](protocol.md) 和 [原始计分](results.json) 为准。"
        "下表由 [pairs.py](pairs.py) 从匿名记录生成，补充位置分析不改变主判。",
    ]
    for project in projects:
        name = project["project"]
        ev = load(f"evidence/{name}.json")
        timeline.extend(ev["timing"])
        output += [
            "",
            "## " + NAMES[name],
            "",
            "| PR | 可达/目标 | 命中/显示 | 增 / 失 | 前三 | 耗时 ms | 提示 B |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        for case, ctrl in zip(project["cases"], ev["controls"], strict=True):
            key = case["id"]
            (item,) = [v for v in pairs if v["id"] == key]
            assert case["pr"] == item["pr"] and ctrl["id"] == key
            link = pr_link(project, item["pr"])
            primary = {
                r["mode"]: r for r in ev["timing"] if r["phase"] == "primary" and r["id"] == key
            }
            lexical, hybrid = primary["lexical"], primary["atlas-required"]
            assert (
                lexical["counters"]["reader"]["ordinal"]
                == hybrid["counters"]["reader"]["ordinal"]
            )
            flag = "＊" if lexical["counters"]["reader"]["ordinal"] == 1 else ""
            target = set(case["expected"])
            a, b = item["scores"][LOCAL], item["scores"][FULL]
            for view, check in ((lexical, a), (hybrid, b)):
                ids = view["visible"]
                assert check == [
                    len(set(ids) & target),
                    len(ids),
                    len(set(ids[:3]) & target),
                    len(set(ids[:1]) & target),
                ]
            cost = pair(round(lexical["wall_ms"]), round(hybrid["wall_ms"]))
            size = pair(lexical["prompt_bytes"], hybrid["prompt_bytes"])
            showed = pair(f"{a[0]}/{a[1]}", f"{b[0]}/{b[1]}")
            delta = signed(item["changes"]["full_vs_local"])
            output.append(
                f"| {link} | {item['reachable']}/{len(target)} | {showed} | {delta} | "
                f"{pair(a[2], b[2])} | {cost}{flag} | {size} |"
            )
            local, full = ctrl["arms"][LOCAL], ctrl["arms"][FULL]
            for branch, without in (
                (local, "before_reserve_local"),
                (full, "before_reserve_bge"),
            ):
                prefix = ctrl["arms"][without]["visible"]
                assert branch["visible"][: len(prefix)] == prefix
                if len(target) >= 3:
                    assert len(prefix) == 6
            for path in sorted(target):
                visible = path in full["visible"]
                if len(target) >= 3:
                    label = stage(path, case, ctrl, ev["catalog"], gaps[name])
                    counts[label, "目标"] += 1
                    counts[label, "显示"] += visible
                    counts[label, "候选未显示"] += not visible and path in full["offered"]
                if visible == (path in local["visible"]):
                    continue
                direction = "新增" if visible else "丢失"
                branch = " / ".join(str(pos(ctrl["pools"][k], path)) for k in ("bm25", "dense"))
                rank = pair(
                    pos(ctrl["arms"]["rrf"]["parents"], path), pos(full["parents"], path)
                )
                offered = pair(pos(local["offered"], path), pos(full["offered"], path))
                shown = pair(pos(local["visible"], path), pos(full["visible"], path))
                extra = (
                    "是"
                    if visible and path not in ctrl["arms"]["before_reserve_bge"]["visible"]
                    else "否"
                )
                events.append(
                    f"| {link} | {direction} | `{path}` | {branch} | {rank} | "
                    f"{offered} | {shown} | {extra} |"
                )
    output += [
        "",
        "## 全部新增和丢失的入口",
        "",
        "数字从 1 开始，短横线表示未出现。两路取该文件最早的片段名次，父证据列比较融合与重排后的前五，"
        "后两列比较本地词法与完整混合。候选顺序与最终装包顺序可能不同。"
        "补位列只标出混合组新增、且关闭补位后消失的正确入口。匿名编号在同项目内一致。",
        "",
        "| PR | 变化 | 文件编号 | Atlas BM25 / 向量 | 父证据 | 候选 | 显示 | 补位 |",
        "|---|---|---|---:|---:|---:|---:|---|",
        *events,
        "",
        "## 复杂题未显示目标的去向",
        "",
        "按目标在 Atlas 中达到的阶段分成互斥组。最后三列将每行目标拆分为混合最终显示、"
        "交给装包器后未显示、未交给装包器。混合检索保留本地通路，因此部分文件不在 Atlas "
        "父证据内也能显示。起点不存在和未索引也计入最后一列。",
        "",
        "| 到达阶段 | 目标 | 显示 | 有候选未显示 | 未交给装包器 |",
        "|---|---:|---:|---:|---:|",
    ]
    stages = [
        "起点不存在",
        "超过 384 KiB",
        "无可用定位或历史",
        "两路前 20 均未命中",
        "两路至少一路命中，未进 RRF 前 20",
        "进入 RRF 前 20，未进重排后前五父证据",
        "前五父证据",
    ]
    assert set(k for k, _ in counts) <= set(stages)
    for label in stages:
        n, shown, hidden = (counts[label, k] for k in ("目标", "显示", "候选未显示"))
        output.append(f"| {label} | {n} | {shown} | {hidden} | {n - shown - hidden} |")
    primary = load("results.json")["groups"]["complex"]
    assert sum(counts[label, "目标"] for label in stages) == primary["targets"]
    assert sum(counts[label, "显示"] for label in stages) == primary["arms"][FULL]["correct"]
    assert (
        sum(counts[label, "候选未显示"] for label in stages)
        == load("diagnostics.json")["groups"]["complex"]["rrf_bge_not_displayed"]
    )
    output.extend(costs(timeline, load("results.json")["groups"]["all"]["timing"]))
    return "\n".join(output)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable verification")
    print(render())
