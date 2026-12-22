"""One ancestor-only fact sheet per task, rendered into the two installed versions."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RULES = (
    (
        "代码依赖边界",
        "生产代码不能依赖 tests/ 或 benchmarks/，生产领域对象不得增加基准专用字段。",
    ),
    ("重试边界", "技术重试位于图编排之下，业务或语义重试由图编排处理。"),
)


def read(name):
    return json.loads((ROOT / name).read_bytes())


def render(plan):
    lines = [*plan["invariants"]]
    for check in plan["checks"]:
        lines.extend(
            [
                f"{check['check_id']} ({check['runner']}, {check['test_source_id']})",
                check["failure_mode"],
                check["exercise"],
                check["expected"],
            ]
        )
    return "\n".join(lines)


def fixtures(ident, arm):
    assert arm in {"A", "B"}
    packet = read("facts.json")[ident]
    start = packet["start"]

    def source(key, kind, path, symbol=None):
        item = dict(
            repo="atlasrag",
            code_commit=start,
            kind=kind,
            path=path,
            source_id=key,
            content_sha256=packet["files"][path],
        )
        return dict(item, symbol=symbol) if symbol else item

    rules = [
        dict(
            kind="ENGINEERING_CONVENTION",
            title=title,
            body=body,
            sources=[source("guide", "requirement", "AGENTS.md")],
        )
        for title, body in RULES
    ]
    if "fact" not in packet:
        return rules, None, None
    z = packet["fact"]
    scope = {"modules": [read("briefs.json")[ident]["module"]]}
    plan = dict(invariants=z["invariants"], checks=[])
    sources = [source("origin", "code", packet["code"], z["symbol"])]
    for i, item in enumerate(z["checks"]):
        key = f"check{i + 1}"
        sources.append(source(key, "test", packet["test"], item["test"]))
        plan["checks"].append(
            dict(
                check_id=item["id"],
                failure_mode=item["failure"],
                exercise=item["exercise"],
                expected=item["expected"],
                runner="pytest",
                test_source_id=key,
            )
        )
    history = (
        "本次变更前，在起点用本地替身或离线数据核对已列测试，参数化实例共"
        + str(packet["passed"])
        + "项通过。"
    )
    body = "\n".join([z["body"], z["delta"], history, z["gap"]])
    diagnosis = dict(
        symptom=z["symptom"],
        cause=z["cause"],
        regression="以当时版本的检查为线索。先核对当前契约，再决定能否沿用。",
        cause_source_id="origin",
        test_source_id="check1",
    )
    if arm == "B":
        diagnosis["verification"] = plan
    else:
        diagnosis["regression"] += "\n" + render(plan)
    lesson = dict(
        kind="LESSON",
        title=z["title"],
        body=body,
        conditions=[z["condition"]],
        exceptions=[z["exception"]],
        scope=scope,
        sources=sources,
        diagnosis=diagnosis,
    )
    page = dict(
        op="create",
        page_id="earlier-checks",
        kind="lesson",
        scope=scope,
        title=z["title"],
        sections=[dict(section_id="scope", title="历史适用范围", body=z["wiki"])],
        references=[dict(operation_index=0, source_ids=[s["source_id"] for s in sources])],
    )
    return rules, lesson, page


def equivalent(ident):
    a = fixtures(ident, "A")
    b = fixtures(ident, "B")
    if b[1]:
        d = b[1]["diagnosis"]
        d["regression"] += "\n" + render(d.pop("verification"))
    assert a == b
    return hashlib.sha256(
        json.dumps(a, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
