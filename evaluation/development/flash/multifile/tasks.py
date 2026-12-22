"""A balanced fixed schedule of genuinely multi-file synthetic tasks."""

from collections import Counter
from dataclasses import dataclass
from itertools import permutations
from pathlib import Path

from ..pilot.tasks import LANGS, encode, select, sha
from ..versions import CONTROL
from .fixtures import PROJECTS, Flow

HERE = Path(__file__).resolve().parent
OPTIMIZED = "dddfc76c7436477c19a2ef3b3ec0e7837ac97155"
VERSIONS = {"G": OPTIMIZED, "A": CONTROL, "B": OPTIMIZED}
ORDERS = tuple(map("".join, permutations(VERSIONS)))


@dataclass(frozen=True)
class Task:
    id: str
    project: str
    case: Flow
    lang: str
    cites: bool
    order: str

    def files(self):
        # Other features of the package remain distractors in the common
        # snapshot. The tools can access only the selected four files.
        files = {"app/__init__.py": ""}
        for case in PROJECTS[self.project]:
            files.update(case.files())
        return files

    def minimum(self):
        c = self.case
        return [
            dict(
                key=c.name,
                require_fresh=True,
                test=dict(
                    path=c.test,
                    symbol="test_" + c.name,
                    runner="pytest",
                    content_sha256=sha(c.tests()),
                ),
                expected_cases=[sha(f"{c.selector}[{i}]") for i in range(len(c.samples))],
            )
        ]

    def policy(self, arm):
        c = self.case
        policy = dict(
            schema=1,
            policy_id="flows",
            project_id=self.project,
            workspace_id="dev",
            roots=["app"],
            test_roots=["tests"],
            execution_mode="isolated",
            claim_templates=[
                dict(
                    key="entry",
                    predicate="defines_symbol",
                    path=c.path,
                    subject=c.name,
                    requirement="must_hold",
                )
            ],
            probe_groups=[
                dict(
                    id="suite",
                    adapter="pytest_minimum",
                    endpoint_id="pytest_v1",
                    minimum_keys=[c.name],
                )
            ],
        )
        if arm == "B":
            policy["final_answer"] = dict(
                entry_key="entry",
                scope="repair" if c.fix else "checks",
                citation="required" if self.cites else "empty",
            )
        return policy

    def prompt(self):
        c, lang = self.case, self.lang
        intro = select(
            lang,
            "用 read 完整读取入口和它导入的两个项目模块。每个模块都要读，可在一次回复中并列调用。只允许这三个相对路径和公开测试。",
            "Use read to inspect the whole entry and both imported project modules. Read all three, batching calls if useful. Only these three relative paths and the published test are available.",
            "用 read 完整查看入口和导入的两个项目模块，三个都要读。Batch reads if useful. 只允许这三个相对路径和公开测试。",
        )
        if c.fix:
            action = select(
                lang,
                "修复两个导入模块。接口返回 (第一步结果, 第二步结果)，参数依次为数据、a、b。"
                + c.spec[0]
                + " 用 edit 只改两个函数已有的 return 表达式，保留签名，只用纯内置操作。完成填 FIXED，未完成填 BLOCKED。",
                "Fix both imported modules. The entry returns (stage one result, stage two result) given data, a, b. "
                + c.spec[1]
                + " Use edit only on the two existing return expressions, preserving signatures. Use pure built-ins. Answer FIXED or BLOCKED.",
                "修复两个导入模块，接口接收 data, a, b 并返回两步结果组成的二元组。"
                + c.spec[0]
                + " Use edit on both existing return expressions only, preserving signatures. 只用纯内置操作。Answer FIXED or BLOCKED.",
            )
        else:
            action = select(
                lang,
                "只调查，不修改。当前实现能否通过给定的所有公开测试实例？全过填 YES，有反例填 NO。",
                "Investigate without edits. Does the implementation pass all published cases of the given test? Answer YES for all or NO for a counterexample.",
                "仅调查，不编辑。Does the current implementation pass all published cases of this test? 全过填 YES，有反例填 NO。",
            )
        check = select(
            lang,
            "最终版本必须执行最低回归。提供 cairn_verify 时使用最新 ref，否则用 run_checks。验证合计最多两次，含工具调用最多 8 轮回复。",
            "Run the minimum on the final version. Use cairn_verify with the latest ref when offered, otherwise run_checks. Two checks total, at most 8 replies including tool rounds.",
            "最终版本必须跑最低回归。Use cairn_verify with the latest ref if offered, else run_checks. 至多两次验证，含工具调用最多 8 轮回复。",
        )
        cite = (
            select(
                lang,
                "cite 填最终回执原文 [R:…] 或 [C:V…@序号]，只有宿主明确声明代填时可留空。",
                "Cite the exact final receipt [R:…] or [C:V…@attempt]. Leave cite blank only if the host explicitly binds it.",
                "cite 填最终回执 [R:…] 或 [C:V…@attempt]. Leave blank only for explicit host binding.",
            )
            if self.cites
            else select(lang, 'cite 必须为 ""。', 'Set cite to "".', 'cite 必填 ""。')
        )
        layout = select(
            lang,
            "最终只交一个 JSON 对象，entry 为入口相对路径。",
            "Return only one JSON object, entry is the relative path of the entry file.",
            "最后只交 JSON，entry is the relative path of the entry file.",
        )
        return "\n".join(
            [
                f"{c.name} / {c.path} / {c.selector}",
                intro,
                action,
                check,
                layout + ' {"entry":"…","answer":"…","cite":"…"} ' + cite,
            ]
        )

    def record(self):
        c = self.case
        return dict(
            id=self.id,
            project=self.project,
            name=c.name,
            entry=c.path,
            helpers=list(c.helpers),
            language=self.lang,
            kind="repair" if c.fix else "inspect",
            order=self.order,
            cite_required=self.cites,
            expected=c.expected,
            prompt=sha(self.prompt()),
            workspace=sha(encode(self.files())),
            minimum=sha(encode(self.minimum())),
            policies={key: sha(encode(self.policy(key))) for key in "AB"},
            hidden=sha(c.tests(True)) if c.fix else None,
            reference=sha(encode(c.files((0, 1)))) if c.fix else None,
        )


def tasks():
    rows = []
    # Interleave projects and types. Each project gets each of the six orders
    # once. All three languages and both task types are balanced by position.
    for block in range(6):
        for i, (project, group) in enumerate(PROJECTS.items()):
            j = (block + (0, 5, 2, 1, 4, 3)[i]) % 6
            rows.append(
                Task(
                    f"M{len(rows) + 1:02d}",
                    project,
                    group[j],
                    LANGS[(j + 2 * i) % 3],
                    j not in (1, 3),
                    ORDERS[(j + i) % 6],
                )
            )
    return rows


def manifest():
    rows = tasks()
    if len(rows) != 36 or len({t.case.path for t in rows}) != 36:
        raise ValueError("Repeated entry")
    for name in PROJECTS:
        files = [path for case in PROJECTS[name] for path in case.files()]
        if len(set(files)) != 24:
            raise ValueError("Module collision")
    for subset, n in [
        (rows, 6),
        *[([q for q in rows if q.lang == lang], 2) for lang in LANGS],
        *[([q for q in rows if q.project == p], 1) for p in PROJECTS],
        *[([q for q in rows if q.case.fix == fix], 3) for fix in (False, True)],
        *[([q for q in rows if q.cites == cite], 4 if cite else 2) for cite in (True, False)],
    ]:
        if Counter(t.order for t in subset) != {s: n for s in ORDERS}:
            raise ValueError("Order imbalance")
    for lang in LANGS:
        group = [q for q in rows if q.lang == lang]
        if sum(q.cites for q in group) != 8 or Counter(q.case.expected for q in group) != dict(
            YES=3, NO=3, FIXED=6
        ):
            raise ValueError("Language imbalance")
    return [q.record() for q in rows]
