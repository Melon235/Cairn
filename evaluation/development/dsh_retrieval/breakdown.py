"""Render paired rows and conditional changes directly from the verified path evidence."""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_results  # noqa: E402
import judge  # noqa: E402

MODES = judge.MODES
EFFECTS = {
    "vector_without_bge": "加入向量，无 BGE",
    "vector_with_bge": "加入向量，有 BGE",
    "bge_without_vector": "加入 BGE，仅 BM25",
    "bge_with_vector": "加入 BGE，双路",
}


def files(names):
    return "、".join(f"`{name}`" for name in names) or "—"


def pair(values):
    return " / ".join(map(str, values))


def path_changes(controls, cases, layer, a, b, limit):
    """File gains/losses remain visible when one correct file replaces another."""
    gains, losses = [], []
    for row in cases:
        name = row["id"]
        arms = controls[name]["arms"]
        correct = set(row["expected"])
        first, second = [set(arms[k][layer][:limit]) & correct for k in (a, b)]
        gains.extend((name, f) for f in sorted(second - first))
        losses.extend((name, f) for f in sorted(first - second))
    return gains, losses


def paired_rows(report, repos):
    yield "## 每题实际首包"
    yield ""
    yield "每格按 **新版词法 / 完整混合** 排列。已入库与目标两列用文件数。首位命中记 1，未命中记 0。前三和全包计正确文件数，返回计所有可见实现文件。时间从新建 Node 客户端至显示文本就绪，单位为毫秒。每项目第一题包括读取器的首次请求。上下文为含固定引导语的首包 UTF-8 字节数。"
    yield ""
    yield "| PR | 已入库 | 目标 | 首位 | 前三 | 全包 | 返回 | 首轮 ms | 反序复测 ms | 上下文 B |"
    yield "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"
    for case in report["cases"]:
        arms = [case["arms"][m] for m in MODES]
        qa, qb = [arm["quality"] for arm in arms]
        assert qa["reachable"] == qb["reachable"] and qa["targets"] == qb["targets"]
        project, pr = case["project"], case["pr"]
        cells = [
            f"[{project} #{pr}](https://github.com/{repos[project]}/pull/{pr})",
            qa["reachable"],
            qa["targets"],
            *(
                pair(q[k] for q in (qa, qb))
                for k in ("correct1", "correct3", "correct", "returned")
            ),
            *(
                pair(round(row[k]) for row in arms)
                for k in ("primary_ms", "repeat_ms", "prompt_bytes")
            ),
        ]
        yield "| " + " | ".join(map(str, cells)) + " |"


def path_rows(report):
    yield "## 入口变化"
    yield ""
    yield "以 PR 的实现文件路径为标签。下表列出词法的命中、切换到完整混合后的得失，以及未入库目标。最后一列中，起点树中不存在的路径也计入总目标。全部可见项顺序在 [结果](results.json) 中。"
    yield ""
    yield "| 题号 | 词法命中 | 混合新增 | 混合失去 | 未入库 |"
    yield "|---|---|---|---|---|"
    for case in report["cases"]:
        a = case["arms"][MODES[0]]["visible"]
        baseline = [f for f in a if f in case["expected"]]
        assert len(baseline) == case["arms"][MODES[0]]["quality"]["correct"]
        fields = [baseline, case["gained"], case["lost"], case["unindexed"]]
        yield f"| {case['id']} | " + " | ".join(map(files, fields)) + " |"


def effects(report, controls):
    yield "## 独立贡献的逐层核对"
    yield ""
    totals = report["overall"]
    if totals["unmatched"]:
        yield "重放不一致，停止整组归因。详情见 [结果](results.json)。"
        return
    yield "每个比较只改变一个条件。变动写作新增数和失去数，计量单位为不同的「题号、文件」对。胜平负则按每题命中数变化计算。父块层在同一来源去重后计文件，首包层还经过本地融合与预算筛选。各行之间不能相加。"
    yield ""
    yield "| 层级 | 变化条件 | 首位变动 | 前三变动 | 全部变动 | 全部净增 | 命中数胜 / 平 / 负 |"
    yield "|---|---|---:|---:|---:|---:|---:|"
    for layer, title in (("parents", "父块"), ("visible", "首包")):
        for effect, (a, b) in judge.PAIRS.items():
            stats = totals[layer]["effects"][effect]
            cells = [title, EFFECTS[effect]]
            for field, limit in (("correct1", 1), ("correct3", 3), ("correct", None)):
                gains, losses = path_changes(controls, report["cases"], layer, a, b, limit)
                assert len(gains) - len(losses) == stats[field]["net"]
                cells.append(f"+{len(gains)} −{len(losses)}")
            overall = stats["correct"]
            cells += [f"{overall['net']:+d}", pair(overall[k] for k in ("win", "tie", "loss"))]
            yield "| " + " | ".join(cells) + " |"

    yield ""
    yield "### 从候选到实际显示"
    yield ""
    yield "原始候选和融合池均截前 20 个子块，再按文件去重。向量独有按原始向量前 20 中命中、且 Atlas BM25 前 20 没有命中的文件计数。后两列按 S、S+B、R、R+B 顺序列出命中数。S 指 Atlas BM25，R 指加入向量后用 RRF 融合，B 指 BGE。首包列还经过相同的本地词法融合。"
    yield ""
    yield "| 题号 | BM25 | 向量 | 向量独有 | RRF | 父块 S / S+B / R / R+B | 首包 S / S+B / R / R+B |"
    yield "|---|---:|---:|---:|---:|---:|---:|"
    for case in report["cases"]:
        pools = case["pool_correct"]
        cells = [
            case["id"],
            len(pools["bm25"]),
            len(pools["dense"]),
            len(case["dense_extra"]),
            len(pools["rrf"]),
        ]
        for layer in ("parents", "visible"):
            cells.append(pair(case["controls"][layer][a]["correct"] for a in judge.ARMS))
        yield "| " + " | ".join(map(str, cells)) + " |"


def render(report, root=HERE):
    repos = {}
    controls = {}
    for part in json.loads((root / "selection.json").read_bytes())["projects"]:
        freeze = part["freeze"]
        name = freeze["project"]
        repos[name] = freeze["repository"]
        for row in judge.read_jsonl(root / "evidence" / name / "controls.jsonl"):
            controls[row["id"]] = row
    return "\n".join(
        [
            "# 18 道公开 PR 的配对明细",
            "",
            "[报告](README.md) · [抽样协议](protocol.md) · [文件标签](selection.json)",
            "",
            *paired_rows(report, repos),
            "",
            *path_rows(report),
            "",
            *effects(report, controls),
            "",
        ]
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    report = check_results.recompute()
    assert report == json.loads((HERE / "results.json").read_bytes())
    print(render(report), end="")
