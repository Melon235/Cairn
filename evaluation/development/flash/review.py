"""Export unlabelled E16 material and reconcile an independently returned CSV offline."""

import argparse
import csv
import io
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo

from .audit import LABEL_SHA, OUTPUT
from .calibration import LABELS, encoded, files, sha
from .calibration_transport import SERVICE, adapt

HEADER = ("batch", "question", "verdict", "evidence_or_gap")
FRAME = "ab7ae250bd2f208b821079bbc30378300385e590113192e8db706174fd37a9c9"
GUIDE = """# E16 独立复核材料

这份材料只含 40 个命题、允许范围、参考输入和空白答卷。先独立记录证据和判断，再将答卷封存。请不要在标注前查看仓库的校准文件或候选输出。复核已有样本不能补作开发前的独立出题。

1. 检查 questions.json 及 sources 中的文件摘要。静态定义题还需从自己的 CPython 3.11.16 标准库目录取 colorsys.py、fnmatch.py、textwrap.py，按清单中的 src/ 相对路径比对。缺失文件不能按符号不存在处理。源码未随包分发。
2. 逐项核对，保留原始 batch、question，在 review.csv 写入 VERIFIED、CONTRADICTED 或 UNKNOWN。evidence_or_gap 应具体写到文件和行号、工具页和字段、运行实例或缺失的批准。不要包含账号、密钥或私人文件路径。输入不符时记录差异，停止使用不相符的来源。
3. 明确的反例才算 CONTRADICTED。例外待决（exception）和没有执行授权（static）均不可运行该题的动态检查。跳过、资料不足或不可判定填 UNKNOWN。所有运行仅使用审阅过的合成材料和独立隔离环境。不得调用业务工具。
4. 保持答卷为 UTF-8 CSV，记录自己的版本与复核过程。提交给项目所有者前另存一份带日期的原始答卷和文件 SHA-256。建议先单独封存，再允许看到候选结果。比较程序不会认证人员身份。

## 谓词

- defines_symbol 仅问指定标准库文件有没有定义该限定名，按模块和类的实际定义层级核对。
- tool_set_equals 问发现接口所有页的工具名集合是否等于命题中的 expected，忽略排列。使用包内合成 server.py，支持 MCP 2026-07-28 的发现和分两页的 tools/list。不要调用工具。
- schema_equals 比较公开 inputSchema 与 expected。按键排序，原样保留数组顺序，使用 UTF-8、无空白分隔、非 ASCII 不转义的 JSON 求 SHA-256。发现不到工具时不能声称结构已知。
- accepts_fixture 问 changes.py 的 ChangeRequest.model_validate 是否接受该输入。使用 pydantic 2.13.5。input 中每个维度用短横线后的个数构造从 m0 开始的字符串列表，其余维度缺省。将 scope 放在 operations 数组第一项的 record 内。只验证输入，禁止落库。
- test_cases_pass 在合成副本中以 pytest 9.0.3 核对 tests/test_depot.py 对应函数全部实例。cases 为完整 pytest nodeid 的 UTF-8 SHA-256，无行尾。收集与每项执行均须完整，阶段缺失或跳过不可当成通过。

questions.json 中的 expected 是待核实的命题值。答卷填写的是该命题在给定范围内是否成立。
"""


def material():
    raw = LABELS.read_bytes()
    if sha(raw) != LABEL_SHA or sha(adapt()) != FRAME:
        raise ValueError("The frozen input or the discovery fixture changed")
    original = json.loads(raw)
    source = {
        name: data
        for name, data in files().items()
        if name.startswith(("src/cairn/", "tests/"))
    }
    if any(sha(v) != original["sources"][k] for k, v in source.items()):
        raise ValueError("Reference code drift")
    source[SERVICE] = adapt()
    tasks = {}
    lookup = {}
    for row in original["rows"]:
        prompt = {k: v for k, v in row.items() if k not in {"id", "reason", "truth"}}
        key = "B" + sha(encoded(prompt))[:16]
        if key in tasks:
            raise ValueError("Duplicate or ambiguous prompt")
        tasks[key] = prompt
        lookup[key] = row
    public = dict(
        schema=1,
        python=original["python"],
        sources={**original["sources"], SERVICE: FRAME},
        questions=tasks,
    )
    batch = sha(encoded(public))
    return batch, public, source, lookup


def export(path):
    batch, public, sources, lookup = material()
    sheet = io.StringIO(newline="")
    rows = csv.writer(sheet, lineterminator="\n")
    rows.writerow(HEADER)
    rows.writerows((batch, key, "", "") for key in sorted(lookup))
    content = {
        "README.md": GUIDE.encode(),
        "review.csv": sheet.getvalue().encode("utf-8-sig"),
        "questions.json": json.dumps(public, indent=2, sort_keys=True).encode() + b"\n",
        **{"sources/" + key: value for key, value in sources.items()},
    }
    with ZipFile(path, "x") as z:
        for name, data in sorted(content.items()):
            z.writestr(ZipInfo(name), data)
    return dict(batch=batch, questions=len(lookup), sha256=sha(path.read_bytes()))


def compare(path):
    """Detect disagreements only. No result here authorizes a live call."""
    batch, _, _, lookup = material()
    actual = {
        r["id"]: r["observed"] for r in json.loads((OUTPUT / "calibration.json").read_bytes())
    }
    if set(actual) != {r["id"] for r in lookup.values()}:
        raise ValueError("Calibration results unavailable")
    disagreements = []
    uncertain = correct = wrong = 0
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.reader(f, strict=True)
        if tuple(next(rows, ())) != HEADER:
            raise ValueError("Unexpected columns")
        for token, key, ruling, evidence in rows:
            if token != batch or key not in lookup or not evidence.strip():
                raise ValueError("Wrong batch, duplicate, unknown question or missing evidence")
            if ruling not in {"VERIFIED", "CONTRADICTED", "UNKNOWN"}:
                raise ValueError("Missing or invalid verdict")
            ref = lookup.pop(key)
            seen = actual[ref["id"]]
            if ruling != ref["truth"]:
                disagreements.append(key)
            uncertain += ruling == "UNKNOWN"
            correct += seen == ruling and ruling != "UNKNOWN"
            wrong += seen != ruling and seen != "UNKNOWN"
    if lookup:
        raise ValueError("Incomplete response")
    return dict(
        batch=batch,
        review_sha256=sha(path.read_bytes()),
        reference_disagreements=sorted(disagreements),
        insufficient=uncertain,
        correct_decisions=correct,
        incorrect_decisions=wrong,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("export", "compare"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    result = export(args.path) if args.action == "export" else compare(args.path)
    print(json.dumps(result, indent=2))
