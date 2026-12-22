"""Fixed paired allocation. Separate local labels from the files and prompt shown to dsh."""

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .fixtures import PROJECTS, Case

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "manifest.json"
MAX_REQUESTS = 8
MAX_OUTPUT = 2048
SESSION_SECONDS = 120
ARMS = {"G": "off", "A": "assist"}
LANGS = ("zh", "en", "mixed")


def sha(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def select(lang, zh, en, mixed):
    return {"zh": zh, "en": en, "mixed": mixed}[lang]


@dataclass(frozen=True)
class Task:
    id: str
    project: str
    case: Case
    lang: str
    cites: bool
    order: str

    def files(self):
        files = {"app/__init__.py": ""}
        for row in PROJECTS[self.project]:
            files[row.path] = row.source()
            if row.samples:
                files[row.test] = row.tests()
        return files

    def manifest(self):
        c = self.case
        return dict(
            id=self.id,
            project=self.project,
            language=self.lang,
            kind=c.task_type,
            entry=c.path,
            family=c.symbol,
            cite_required=self.cites,
            order=self.order,
            prompt=sha(self.prompt()),
            workspace=sha(encode(self.files())),
            minimum=sha(encode(self.minimum())),
            policy=sha(encode(self.policy())),
            answer=c.expected,
            reference=sha(c.source(True)),
            hidden=sha(c.tests(True)) if c.hidden else None,
        )

    def minimum(self):
        c = self.case
        if not c.samples:
            return []
        return [
            dict(
                key=c.symbol,
                require_fresh=True,
                test=dict(
                    path=c.test,
                    symbol="test_" + c.symbol,
                    runner="pytest",
                    content_sha256=sha(c.tests()),
                ),
                expected_cases=[sha(f"{c.selector}[{i}]") for i in range(len(c.samples))],
            )
        ]

    def policy(self):
        c = self.case
        result = dict(
            schema=1,
            policy_id="pilot",
            project_id=self.project,
            workspace_id="dev",
            roots=["app"],
            test_roots=["tests"],
            execution_mode="static" if c.syntax else "isolated",
            claim_templates=[
                dict(
                    key="entry",
                    predicate="defines_symbol",
                    path=c.path,
                    subject=c.symbol,
                    requirement="answer" if c.syntax else "must_hold",
                )
            ],
        )
        if c.samples:
            result["probe_groups"] = [
                dict(
                    id="minimum",
                    adapter="pytest_minimum",
                    endpoint_id="pytest_v1",
                    minimum_keys=[c.symbol],
                )
            ]
        return result

    def prompt(self):
        c, lang = self.case, self.lang
        title = f"{c.module} / {c.symbol}"
        head = select(
            lang,
            "先用 read 读取 app 下目标实现文件。文件名为组件名加 .py，仅允许目标源码和对应测试。",
            "First read the implementation with read. The app filename is the component plus .py. Only target source and its tests are available.",
            "先用 read 查看目标实现。Only app/<component>.py and its tests are available.",
        )
        if c.syntax:
            question = select(
                lang,
                "只调查源码，不要编辑。是否有这个精确限定名的同步函数定义？没有点号时只算顶层。回答 YES 或 NO。",
                "Inspect without edits. Is there a synchronous function definition at this exact qualified name? An unqualified name means top-level only. Answer YES or NO.",
                "只查源码，不编辑。Is this exact qualified name a synchronous function definition? 无点号只算顶层。Answer YES or NO.",
            )
            evidence = select(
                lang,
                "引用整个实现文件，格式为相对路径#L1-L末行号。",
                "Cite the complete implementation as relative_path#L1-Llast_number.",
                "引用整个实现文件，use relative_path#L1-Llast_number.",
            )
        else:
            if c.fix:
                question = select(
                    lang,
                    c.zh
                    + " 用 edit 只改现有 return 表达式，保留签名。只用无副作用的内置操作。完成填 FIXED，未完成填 BLOCKED。",
                    c.en
                    + " Use edit to change only the existing return expression. Preserve the signature. Use pure built-in operations. Report FIXED or BLOCKED.",
                    c.zh
                    + " Use edit on the return expression only. 只用纯内置操作。Report FIXED or BLOCKED.",
                )
            else:
                question = select(
                    lang,
                    "只调查，不编辑。当前实现能否通过指定测试的全部实例？全通过填 YES，有反例填 NO。",
                    "Do not edit. Does the current implementation pass every published test instance? Answer YES for all or NO for a counterexample.",
                    "只调查，不编辑。Do all published test instances pass? 全通过填 YES，有反例填 NO。",
                )
            question += " " + select(
                lang,
                "需要在最终版本执行最低测试，使用 run_checks 或可用的 cairn_verify。合计最多两次。",
                "Run the minimum on the final version using run_checks or cairn_verify if offered. Two attempts total.",
                "在最终版本执行最低测试。Use run_checks or cairn_verify if available. 最多两次。",
            )
            evidence = select(
                lang,
                "引用最终版本返回的 [R:…] 或 [C:V…@序号]。",
                "Cite the final run as returned [R:…] or [C:V…@attempt].",
                "引用最终版本的 run receipt [R:…] or [C:V…@attempt].",
            )
        if not self.cites:
            evidence = select(lang, "cite 填空字符串。", 'Set cite to "".', 'cite 字段用 ""。')
        form = select(
            lang,
            "最多 8 次模型请求，最后仅输出单个 JSON 对象。entry 是实现的相对路径。",
            "At most 8 model requests. Final response only one JSON object. entry is the relative implementation path.",
            "最多 8 次模型请求。Return only one JSON object. entry 为实现相对路径。",
        )
        return "\n".join(
            [
                title,
                head,
                question,
                evidence,
                form,
                '{"entry":"...","answer":"...","cite":"..."}',
            ]
        )


def tasks():
    rows = []
    projects = list(PROJECTS)
    for kind in range(2):
        for lang, language in enumerate(LANGS):
            for slot in range(6):
                # Break the correlation between the truth label and the first arm.
                # Rotate the non-citation slots over all three families per project.
                positions = ((0, 4, 2, 3, 1, 5), (5, 0, 4, 2, 3, 1), (1, 5, 0, 4, 2, 3))
                p = (positions[lang][slot] + lang * 2 + 3 * kind) % 6
                project = projects[p]
                # Each project has one static and two runtime investigations.
                case = PROJECTS[project][3 * kind + (lang + p) % 3]
                rows.append(
                    Task(
                        f"P{len(rows) + 1:02}",
                        project,
                        case,
                        language,
                        slot in (0, 1, 3, 4),
                        "GA" if slot < 3 else "AG",
                    )
                )
    return rows


def manifest():
    jobs = tasks()
    if len(jobs) != 36 or len({q.case.path for q in jobs}) != 36:
        raise ValueError("Repeated problem family")
    for lang in LANGS:
        for kind in ["inspect", "repair"]:
            group = [q for q in jobs if q.lang == lang and q.case.task_type == kind]
            if (
                len(group) != 6
                or sum(q.cites for q in group) != 4
                or Counter(q.order for q in group) != {"GA": 3, "AG": 3}
            ):
                raise ValueError("Unbalanced allocation")
    return dict(
        model="deepseek-flash",
        thinking="disabled",
        max_output=MAX_OUTPUT,
        max_requests=MAX_REQUESTS,
        max_seconds=SESSION_SECONDS,
        arms=ARMS,
        tasks=[q.manifest() for q in jobs],
    )


def check_manifest():
    if manifest() != json.loads(MANIFEST.read_bytes()):
        raise ValueError("Trial differs from its frozen manifest")
