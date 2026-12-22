# CLI 与 MCP 调用手册

先完成[绑定和迁移](operations.md#绑定业务项目)。下文假定终端能够运行当前环境的 cairn 与 python，且已设置 CAIRN_CONFIG 和专属 CAIRN_DSN。CLI 读取受信配置，MCP 仅接受配置内绑定的项目和工作区。

## 开始任务

```sh
cairn status
printf '%s\n' '{"task":"检查导入请求超时后的处理","phase":"plan","scope":{"modules":["imports"]},"token_budget":6000}' | cairn context -
printf '%s\n' '{"mandatory_only":true,"scope":{"modules":["imports"]},"limit":20}' | cairn query -
```

核对 project_id、workspace_id、代码指纹和 memory_revision。context 的 phase 可为 plan、implement、review。路径相对业务仓根，范围可有 paths、modules 和 concepts。任一维匹配即纳入。全局规则总是纳入。提供的信息不足以判定范围时检查 unresolved_scope_count。任务跨到其他模块时应带上完整范围重新读取。

ContextPack 的 mandatory_constraints 包含 BUSINESS_RULE 与 ENGINEERING_CONVENTION，先于其他分组。决策、实现事实、条件性经验和领域概念分别进入 decisions、implementation_facts、lessons、concepts。wiki_context 提供命中章节、原文和完整记录的来源引用。supporting_documents 以 document_kind 区分 memory、wiki 父块。coverage.wiki_omitted 和 coverage.relation_omitted 分别表示省略的章节与邻居数量。可选的 rerank_trace 列出实际策略、覆盖、降级原因和模型用量。详见[检索约定](adr/0012-wiki-evidence.md)。include_proposals 默认为 false，设为 true 才显示待审提案。待审项的 effective 为 false。另查 conflicts、stale_references、coverage 和 degradation_reasons。调用者仍需验证来源、条件和例外，任何正文都无授权效力。

- 在同一检索范围内，如果一个章节只引用一条已核验的硬规则、版本一致且正文逐字相同，检索和重排只接收原规则。可选的 `coverage.wiki_deduplicated` 统计这类候选章节数，零时省略。折叠不会增加预算省略数。多来源说明、条件性经验及有任何正文差异的章节继续参与检索。`wiki_get` 和归档始终保留完整原文。
- 默认 token_budget 为 6000，范围 1–100000。按单份紧凑 JSON 的 UTF-8 字节计，包含元数据。不能用来推算实际宿主 token 或双份协议消息的大小。
- 若 error_code 为 MANDATORY_CONTEXT_OVERFLOW，未返回任何局部硬约束。将 coverage.mandatory_query 整体交给 memory_query，后续只用 next_cursor 替换请求的 cursor。保持筛选和 limit 一致，直到没有下一页。核对总数、版本、完整性和未决范围。有缺口就停止依赖该规则集合的操作。仅元数据也可能超过预算。
- query 不传 scope 表示枚举当前工作区的完整有效集合。每页默认 20，最多 50。游标签入记忆提交、代码、视图和完整筛选。CURSOR_EXPIRED 时放弃旧页，重新从第一页开始。关系筛选见[一跳查询](adr/0008-related-navigation.md#查询)。
- 来源文件在所指提交或当前 HEAD 无法按摘要核验时，`context_get`、`memory_query` 和导航都排除对应的可选记忆。上下文的 `stale_references` 按预算提供待复核 ID。硬规则仍随上下文和普通分页返回，条目上的 `source_status=NEEDS_REVIEW` 随规则一起计入预算。一跳关联要求两端来源有效。`supersedes` 允许从历史 ID 查当前后继，后继遵循普通分页的来源规则。
- 用 `memory_get` 指定活动记录 ID 可查看待复核内容。此时响应外层含 `source_status=NEEDS_REVIEW` 及 `stale_references`，原 `record` 的版本和写入时的核验状态保持不变。核实当前代码再按版本修订。该入口不能找回已废止或已经不适用的记录。
- 仅在宿主显式设置 `CAIRN_ATLAS_TIMINGS=1` 且检索成功返回时附加 `retrieval_timings`。其中 `reused_worker` 表示是否复用进程，`embedding_load_ms`、`search_ms`、`ranking_ms`、`parents_ms` 分别测量嵌入模型初始化、检索融合和释放嵌入权重、重排、父块组装。`worker_ms` 还包括连接、依赖初始化与清理。`total_ms` 是适配器耗时，完整工具往返还包括快照检查、组包和 MCP 传输。各层有包含关系，请勿相加。
- 一条规则可以对应多个父块。例如演示的中文约定分别取回正文、条件和例外。统计规则时按 memory_id 和 record_version 去重，统计父块时看 context_id。dense_hits 和 bm25_hits 是同一次检索的分支总数，每块都会携带该信息，不能跨块相加。

## 写入一个带来源的提案

以下示例针对独立试用项目。约定已提交 `docs/import-contract.md`，文件包含与演示一致的导入重试规则。请先在业务仓人工核对真实原文。服务核对文件身份，不判断引用是否足以支持结论。演示用的[原文](../examples/import_demo/contract.md)含适用条件与例外。若只想试用，可直接运行[全自动示例](demo.md)。

在已绑定的干净业务仓上，先生成只读可复查的请求。它保存在仓库外的临时私有目录里。一次任务只生成一次。若要调整正文，应在首次提交前完成。

```sh
umask 077
TX="$(mktemp -d)"
python - > "$TX/request.json" <<'PY'
import json
import subprocess
import uuid

def read(*args):
    return json.loads(subprocess.check_output(["cairn", *args]))

state = read("status")
source = read("source", "docs/import-contract.md")
identity = "import-" + uuid.uuid4().hex
request = {
    "project_id": state["project_id"],
    "workspace_id": state["workspace_id"],
    "expected_memory_revision": state["committed_memory_revision"],
    "code_snapshot": state["code_snapshot"],
    "change_id": identity,
    "idempotency_key": identity,
    "changed_paths": [source["path"]],
    "summary": "记录导入幂等约定",
    "operations": [{
        "op": "create",
        "record": {
            "kind": "BUSINESS_RULE",
            "title": "超时重试",
            "scope": {"modules": ["imports"]},
            "body": "同一批导入在超时后重试，必须复用原 batch_id 和原始内容。",
            "conditions": ["服务可能已提交数据，但调用方没有收到响应。"],
            "exceptions": ["如果内容发生变化，请分配新的 batch_id。"],
            "sources": [{**source, "kind": "design_document", "source_id": "contract"}],
        },
    }],
}
print(json.dumps(request, ensure_ascii=False, indent=2))
PY
cat "$TX/request.json"
```

核对后执行以下命令。若提交超时，先使用从原请求提取的 KEY 查询，再决定是否按原文件重放。新任务不能复用旧键。

```sh
KEY="$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["idempotency_key"])' "$TX/request.json")"
cairn capture "$TX/request.json"
cairn change-get "$KEY"
cairn closure check --key "$KEY" --change-id "$KEY"
```

示例让 change_id 与 key 相同，协议允许两者不同。closure check 要求同一绑定、变更 ID 和当前完整代码快照。后续提交或未提交改动均可能导致旧回执检查失配。历史回执仍可用 change-get 查询。核对载荷摘要可用[宿主示例](../examples/verify_closure.py)。代码是否完成和测试是否可信由宿主另行判断。

### 管理员核对

从回执 proposal_ids 取得待审 ID 赋给 PID。在与客户端隔离的受信终端查看完整内容、来源、目标、范围和提案摘要。核实预期记忆版本。确认后把 proposal_digest 赋给 DIGEST，把与本次审查对应的记忆版本赋给 REV。审批仅适用于审过的确切版本。若出现冲突，重新取数复核，不能自动替换版本号后批准。

```sh
cairn proposal show "$PID"
cairn status
# 仅经管理员决定批准后执行。否决时用 reject 替代 approve
cairn proposal approve "$PID" --digest "$DIGEST" --expected-revision "$REV"
printf '%s\n' '{"mandatory_only":true}' | cairn query -
```

提交后看到 PROPOSED 和 COMMITTED 表示候选已经持久化。原回执保留当时的处理结果，查询当前规则才能确认批准是否生效。默认发布到工作区。指定 publish_to 为 main 仍需管理审批，要求代码干净，不可提升精确快照事实。主线变更后遵循[重新绑定基线的规则](adr/0004-projection-and-review.md)。

### 写入约束

| 要表达的变更 | 约定 |
|---|---|
| 新记录 | create 提供完整的 record。精确快照 IMPLEMENTATION_FACT 和带条件 LESSON 满足策略时能在工作区直接接受。其余类型先提案 |
| 修订或补关系 | revise、add_relation 均提供 target_id、expected_record_version 和完整草稿。追加关系须保留已有来源和原意 |
| 替代和撤销 | propose_supersession 需同类完整新草稿，deprecate_proposal 不传 record。二者都绑定被修改记录的 ID 和版本，待审时旧规则仍有效 |
| 无知识变化 | 仅提交非空 noop_reason，省略 operations 和 wiki_changes，回执为 NO_KNOWLEDGE_CHANGE。需保留相同的身份、版本、快照和摘要 |
| 来源 | 用 `cairn source PATH` 核对当前 HEAD 里的常规文件。另填唯一 source_id 和 kind，按需填 symbol。未提交内容不能充当已验证来源。test_evidence 引用 test 文件，测试结果属于 client_reported |

`cairn schema` 无需绑定即可导出 16 份 JSON Schema。跨字段、权限、Git 祖先与内容检查还由服务执行。单次最多 32 项记录操作和 32 项页面操作，各自不能重复目标。客户端不能授予自己批准、身份或可信运行结果。混合提交可能同时出现 accepted_ids、proposal_ids 与 wiki_results，应分别核对。

## 有代码和测试依据的故障经验

`change_capture.operations[].record` 的 `LESSON` 可以带可选对象 `diagnosis`。用 `conditions` 描述触发条件，`body` 写修法，`exceptions` 写已知例外。下面是记录的一部分，使用时还需要标题和实际来源。

```json
{
  "kind": "LESSON",
  "conditions": ["已接收的经验引用的文件在 HEAD 改变"],
  "body": "从通过来源核验的记录中选择可选建议和导航。",
  "exceptions": ["硬规则仍随任务返回并标注需要复核。"],
  "diagnosis": {
    "symptom": "任务上下文同时展示过期提示和旧建议。",
    "cause": "结构化分组直接使用范围匹配结果，跳过了来源过滤。",
    "regression": "提交一次来源修改，检查建议退出、复核 ID 保留、硬规则仍能分页。",
    "cause_source_id": "code",
    "test_source_id": "test"
  }
}
```

对象内五项均必填。两个 ID 需在同一记录的 `sources` 分别指向 `code`、`test`。服务验证提交与文件摘要。测试的实际运行状态仍需另查执行记录。核验通过的内容随记录一起进入检索、版本、回执摘要和归档。修订时提供完整草案和 `expected_record_version`。发布到主通道仍需审批。普通经验可沿用旧格式，旧记录和请求的规范字节保持不变。部署新字段前应先升级所有读取该存储的进程。旧程序会拒绝含新字段的记录。

用 `make test-lesson-roundtrip` 在包含本地修复提交的副本中验证写入、独立会话读回和精确恢复。与集成测试相同，使用专用数据库。另设 `CAIRN_TEST_RESTORE_DSN` 可在第二个测试库验证投影重建。

## 经验清单与本次复核

在上述 diagnosis 中可增加 `verification`，通过 `context_get.lessons[].diagnosis.verification` 或定向读取得到。例子中的 test 来源需要补 `symbol` 字段，指向实际提交文件中的 `test_stale_optional_records_leave_advice_navigation_and_pagination`。

```json
{
  "verification": {
    "invariants": ["导航与可选建议都只使用来源仍有效的记录。"],
    "checks": [
      {
        "check_id": "stale",
        "failure_mode": "过期经验仍能从导航进入。",
        "exercise": "提交来源修改，再查原范围和导航。",
        "expected": "可选经验和导航项一起退出，保留复核提示。",
        "runner": "pytest",
        "test_source_id": "test"
      },
      {
        "check_id": "reconnect",
        "failure_mode": "客户端断线后沿用旧视图。",
        "exercise": "断线期间修改来源，重新连接并读取。",
        "expected": "客户端重新请求当前视图。",
        "gap": "尚无第三方客户端断线测试。"
      }
    ]
  }
}
```

每份计划有 1–6 项 invariants，1–8 项 checks，check_id 在同一计划内唯一。每项必须有 failure_mode、exercise、expected。选择 test_source_id 和 runner（pytest、node_test、unittest），或单独给出 gap。至少一项须定位主回归测试，测试来源须有 symbol。文本字段每项上限 256 字符。runner 与 symbol 用于定位，必须在当前仓库核实，禁止自动执行记忆中的指令。见[决策及信任边界](adr/0014-lesson-verification.md)。

`coverage.lesson_checks_omitted` 有值时表示因预算未装入的检查数。它只在有余量时返回。若 coverage.complete 为 false，按硬规则、范围和剩余缺口顺序补查，用 `memory_query` 携带 `kinds: ["LESSON"]`、原 scope 及续页游标核对同一记忆版本。

`change_capture` 可附上以下字段，与已有的记录或 Wiki 变更、或有理由的 noop_reason 一起提交。例子省略公共字段。将 ID 和版本替换为真实读值，另在 test_evidence 提供 source_id 为 run-a 的当前 HEAD 测试来源，路径、文件摘要和 symbol 与清单一致。

```json
{
  "lesson_reviews": [{
    "memory_id": "mem-example",
    "record_version": "0000000000000000000000000000000000000000000000000000000000000000",
    "results": [
      {"check_id": "stale", "status": "PASSED", "note": "执行指定用例，退出 0，1 项通过。", "evidence_id": "run-a"},
      {"check_id": "reconnect", "status": "BLOCKED", "note": "无第三方客户端环境。"}
    ]
  }]
}
```

每次最多复核 8 条不重复的经验，每条最多 8 个不重复的结果。PASSED 与 FAILED 必须有 evidence_id。NOT_RUN、BLOCKED、NOT_APPLICABLE 只填原因，不填证据 ID。每项 note 必填，最多 256 字符。有复核时 test_evidence 的来源 ID 必须唯一。服务按所读版本补齐漏报项为 NOT_RUN。回执的 lesson_reviews 和 test_validation 可从 change_get 重查，不会把历史结果视为本次测试。没有提交复核的经验不产生任何运行结论。

## 安排本地验证

已绑定的宿主可用 `cairn plan-checks request.json` 或 `cairn plan-checks -`。输入为 `cairn schema` 中的 CheckPlanningRequest，输出的 decisions 数组包含 CheckDecision。该 CLI 不执行命令、不读取测试日志、不写回记忆，不增加 MCP 工具。输入最大 2 MiB。以下字段由实际运行测试的宿主构造。

| 字段 | 含义 |
| --- | --- |
| `scope` | project_id、workspace_id、code_fingerprint、runtime_fingerprint。代码值为当前 CodeSnapshot.fingerprint。运行时值由宿主对测试器、依赖、选项、数据和环境做规范摘要，与检索指纹分开 |
| `targets` | 1 到 64 项。key 在本请求内唯一，宿主保留到原记录版本和 check_id 的映射。test 包含 runner、相对 path、symbol 和文件 content_sha256。expected_cases 是独立收集的完整测试实例 ID 摘要数组，含全部参数，最多 512 个。require_fresh 可强制重跑 |
| `observations` | 最多 512 项，由旧到新。每项有当时的 scope、test、origin（handoff 或 session）、原始证据 evidence_sha256、命令 exit_code 及 outcomes。各实例含 case 摘要和 status，取 passed、failed、skipped、error、unknown。使用一致的实例身份，勿把测试选择方式计入身份 |

同一文件整组执行时，把实测结果按对应入口归集。必须包括后续单例复跑、失败、中断和缺失，不能把不同运行拼成一次通过。同文件同运行器的更晚重叠实例、同一符号或无实例结果会覆盖旧观察。只允许完全匹配的最近一次完整运行给出 COVERED。宿主无法确认一次运行的覆盖范围或环境时，设 require_fresh 或不提供观察。不得根据历史正文、旧回执或不完整的日志判断跳过。

例如在已安装 Cairn 的 Python 环境中，以下程序演示如何在没有运行记录时请求计划。将参数替换为本项目实际文件和符号。期望实例留空会返回 RUN。要使用先前结果，请按上表补齐独立清单和记录，参见[参数化测试示例](../tests/unit/test_check_planning.py)。

```python
import os, sys
from pathlib import Path
from cairn.binding import load
from cairn.checks import CheckPlanningRequest, plan_checks
from cairn.code import snapshot
from cairn.safety import digest, sha

bound = load(Path(os.environ["CAIRN_CONFIG"]))
path = "tests/test_invoice.py"
scope = dict(
    project_id=bound.project_id,
    workspace_id=bound.workspace_id,
    code_fingerprint=snapshot(bound.repo).fingerprint,
    runtime_fingerprint=digest([sys.version, "example-no-reuse"]),
)
test = dict(
    runner="pytest",
    path=path,
    symbol="test_number",
    content_sha256=sha((bound.repo / path).read_bytes()),
)
request = CheckPlanningRequest.model_validate(
    dict(scope=scope, targets=[dict(key="number", test=test)])
)
print(plan_checks(bound, request))
```

返回项 keys 保留合并前各键。action 为 RUN、REVIEW_SOURCE 或 COVERED，reason 给出原因。COVERED 带原始证据摘要和来源。文件已变或缺失时先核实来源。代码指纹不符返回 REVISION_CONFLICT。任何建议都不能取代交付版本的强制验证。只使用交接基线的清单项在本次 lesson_reviews 报 NOT_RUN。详见[选择与验证边界](adr/0015-source-selection-and-checks.md)。

## 接手定位与最低回归

已绑定的本机宿主可运行 `cairn plan-handoff request.json` 或 `cairn plan-handoff -`。通过 `cairn schema` 查看 HandoffRequest 和 HandoffPlan。这个只读接口使用现有 Git 记忆和本地工作树，不启动测试、不调用外部服务。原 `plan-checks` 和 MCP 工具不变。以[安排本地验证](#安排本地验证)中的 Python 例子为起点，可直接增加以下调用。

```python
from cairn.handoff import HandoffRequest, plan_handoff

handoff = HandoffRequest(
    **request.model_dump(),
    memory_revision=bound.store.head(),
    task="核对 invoice 对重试的处理",
    roots=["src"],
    minimum_keys=["number"],
)
print(plan_handoff(bound, handoff).model_dump_json())
```

| 新字段 | 约定 |
| --- | --- |
| `memory_revision` | 最近读回的记忆提交。与当前水位不一致时重新读取 |
| `task`、`roots` | 任务文本与 1 到 8 个仓库相对路径，限定定位的候选 Python 文件或目录 |
| `focus` | 来自当前任务的 paths、modules 和 concepts，语义与 context_get 的 scope 一致 |
| `lessons` | 可选，最多 8 条有 diagnosis.verification 的适用经验。每项明确 memory_id 和 record_version，不接受正文替代 |
| `minimum_keys` | 本次交付不得缺少的目标键，1 到 64 项，必须逐项引用 targets。由宿主依据项目约定和变更范围提供，不从观察结果反推 |

输出的 `decisions` 保留原来的基线复用语义。交付阶段另看 `minimum` 和 `remaining`。只有本次会话同一输入的最近完整成功才会标记 SATISFIED。仅有交接通过时标记 RUN 和 HANDOFF_ONLY。REVIEW_SOURCE 要求先复核来源。未知参数清单、失败、中断及要求强制重跑时均保留未决。接口不签发验收结论。

`lessons` 展示经验版本、适用条件、例外、不变量、根因来源和边界。每个 boundary 连接原 check_id、触发方式和期望。VERIFY 可在当前 targets 中找到匹配节点，UNMAPPED 尚无对应入口，REVIEW_SOURCE 提示测试来源改变，ADD_REGRESSION 表示仍缺测试。原检查全绿也不会消除 gap。核对 `cause_worktree_matches` 和 `stale_lessons`，单列新增回归的实测结果。记录过期、版本冲突或读取期间工作树改变时须刷新。

`navigation.entries` 最多给出五个候选的当前路径、定义符号、起始行、文件摘要和排序依据。只读静态定义，不导入项目。确认调用点和契约后再修改。incomplete 指示未完整扫描，omitted 为已发现但未显示的候选数。详见[接手设计与限制](adr/0016-handoff-regression.md)。

### 从历史缺口核对新增断言

每条可用经验的 `examples` 最多列三条现有测试中的断言线索，含 `test`、`line` 和 `kind`。只看摘要匹配、至多 256 KiB 的 Python 文件，在同名且唯一的顶层 pytest 定义中定位比较、条件或 `pytest.raises`。不执行文件，不复制源码。委托给辅助函数的断言可能无法定位。位置不能证明代码路径可达。

`assertions` 按 `check_id` 对应带 gap 的 boundary。先核对记录的 exercise、expected、failure_mode、条件与例外。未指定新测试时，step 为 WRITE_TEST。宿主可在 HandoffRequest 增加可选 `regressions` 以反馈关联的新测试。完整调用见[带真实两次 pytest 的示例](../tests/integration/test_handoff.py)。

| 参数 | 宿主负责提供 |
|---|---|
| `files` | 同一批新测试的完整相对路径到 SHA-256 的映射，1 到 32 份未跟踪且未忽略的 Python 文件。运行起点测试时只向干净 HEAD 叠加这些文件 |
| `probes` | 1 到 16 条互不重复的映射。每条指明本次读过的 memory_id、record_version、带缺口的 check_id 与新节点 test（TestLocator）。同一函数只关联一个缺口 |
| `probes[].baseline` | 可省略。该节点在干净起点上的最近一次 CheckObservation。项目、工作区、环境与当前 scope 一致，code_fingerprint 使用 `cairn.regressions.baseline_fingerprint(head_commit, files)` |
| `probes[].current` | 可省略。当前完整工作树的最近一次 CheckObservation，scope 等于本次请求的 scope |

每侧只用本次会话对这一节点的最近一次完整执行，origin 为 session。用例身份须含参数，绑定完整输出与退出码。宿主负责验证 XML、命令、起点构造、测试全集、执行先后及原始证据。失败输出里若包含导入、收集、其他运行错误或缺失参数，标为错误或不完整，不能缩减为只剩有效用例。宿主未提供的执行或文件无法由接口还原。G12 评测宿主从 pytest XML 排除含 error、跳过或重复的整批执行。失败项限于可辨认的断言或预期异常未抛出，遇到缺失接口、延迟导入等其他失败会提示核对。错误消息可能来自自定义代码，仍需人工读回。

- REVIEW_SOURCE 要求核对文件或摘要。CHECK_ASSERTION 表示没有定位到可供复核的直接断言。
- RUN_BASELINE、RUN_CURRENT 表示还缺对应执行。CHECK_BASELINE、CHECK_CURRENT、CHECK_CASES 提醒检查失败、环境、版本、重复证据或实例身份，不拼接通过。
- NO_DIFFERENCE 表示两边都绿，检查是否真正触发预期风险。REVIEW_DIFFERENCE 只返回起点明确失败且当前通过的同一批中的 changed_cases 摘要，要求当前执行全部通过。仍要检查失败原因与新断言能否区分目标故障。它不会改变 minimum、remaining、记忆或原记录的回执。

`baseline` 和 `current` 标识两份代码快照，提交这对结果时没有时间字段。即使先跑当前版再回到起点验证，也可能得到 `REVIEW_DIFFERENCE`。若需核对实际先后，宿主要根据两份证据摘要定位到对应执行，比较起点完成和当前版开始的时钟。不能把不同参数实例的首次通过与首次失败拼成一次回归。见 [G12 的逐实例复核](evaluation/g12-results.md#从提示到有效断言)。

## 维护和读取 Wiki 正文

在上例的规则获批后，从 `memory_get` 或 `cairn query -` 的有效记录取得 memory_id、record_version 和所需的 source_id。为这个新闭环获取最新 status，使用新的 change_id 和 idempotency_key。保留 [ChangeRequest 的公共字段](#写入一个带来源的提案)，在请求中加入以下字段并替换示例 ID 和版本。只写页面时可以省略 operations。

```json
{
  "wiki_changes": [{
    "op": "create",
    "page_id": "import-retry",
    "title": "导入超时后如何重试",
    "kind": "workflow",
    "scope": {"modules": ["imports"]},
    "sections": [
      {"section_id": "retry", "title": "响应丢失", "body": "服务可能已经提交。用原 batch_id 和相同内容重试。"},
      {"section_id": "changed", "title": "内容变化", "body": "内容改变时，分配新的 batch_id。"}
    ],
    "references": [{
      "memory_id": "mem-REPLACE",
      "record_version": "0000000000000000000000000000000000000000000000000000000000000000",
      "source_ids": ["contract"]
    }]
  }]
}
```

将完整请求用 `change_capture` 或 `cairn capture -` 提交，按原键 `change_get` 核对回执。每个 wiki_results 项有 page_id、page_version、publication_status 和索引状态。页面与记录共用 durability 和 projection_status。顶层 index_status 反映整个发布视图。wiki_results 是写入时的不可变结果，页面标记 `NOT_INDEXED`。同步后用 `wiki_get` 检查当前页面是否 READY。未同步时仍可按 ID 读取有效正文。

```sh
cairn wiki get import-retry
cairn wiki get import-retry --section-id changed
cairn wiki get import-retry --view latest
cairn wiki get import-retry --page-version "$PAGE_VERSION"
```

把回执中对应的 page_version 赋给上面的 PAGE_VERSION，可指定要核对的整页版本。MCP 的 `wiki_get` 以 `{"page_id":"import-retry","section_id":"changed"}` 读取章节。省略 section_id 取整页。page.sections 包含正文，page.references 返回确切记录版本和服务核验过的完整 sources。page.page_version 是整页 SHA-256，按单节读取也相同。可选 page_version 用于检查读到的版本，不能用它任意回看历史。缺页、缺节或没有已发布版时返回 NOT_FOUND。正文均标记 `authority=false`，规则、条件和例外仍从 context_get 或 memory_get 获取。

### 修订和待审依赖

- 页面在当前工作区内以 page_id 标识，标题可变。kind 可取 overview、concept、module、workflow、decision、lesson。显式填写 scope，全局用 `{}`。每页含 1–32 个有稳定 section_id 的章节，每节正文最多 32768 字符，按 NFC 和 LF 规范化后合计最多 64 KiB，含完整来源的规范化单版对象最多 128 KiB。每页至少一个引用，最多选 32 个来源，整个请求最多选 64 个。来源为记录持有的已提交文件，填写 source_ids，不能传入任意文件作为正文存储路径。
- 每个引用只选一种目标。有效记录使用 memory_id 加 record_version。同批记录操作可用从零开始的 `operation_index`，例如 `{"operation_index":0,"source_ids":["contract"]}`。独立待审提案可用 proposal_id 加 source_ids，要求同一工作区、代码快照和适用的基础记录版本。记录版本变化、来源不属该记录或对应文件在 HEAD 中已变更，写入会报 SOURCE_UNVERIFIED。校验只能证明引用关系和文件内容，解释是否正确仍需人工判断。
- 引用待审提案时页面保存为 PENDING，默认读取保留之前仍适用的 PUBLISHED 页面。审批不会自动发布草稿。批准后获取正式记录的新版本，替换草稿中的提案引用，再提交更新。拒绝或撤销后也须重新核对依据。默认读取发现已发布页的依赖失效时返回 WIKI_STALE。用 `view="latest"` 读取最近一次提交供编辑，待审或失效时 current 为 false。来源比较已提交的文件内容。精确快照记录还要匹配工作区指纹，包括未提交的变更。
- 更新前用 latest 取**整页**。保留稳定 ID 和未改章节，只编辑需要调整的内容。将引用里的 sources 转回 source_ids，使用上述写入形状，去掉服务生成的字段。将 op 改为 update，加上 `expected_page_version`，值取读到的 latest_page_version，并将此次读取的 memory_revision 填入 expected_memory_revision。旧版本会报 REVISION_CONFLICT，重新读取并核对后再提交。不要把单节响应当整页覆盖。没有知识变化时走 noop_reason。
- `CAIRN_WIKI=1` 只控制旧导航。可用专用测试库在含基线提交的本地仓库执行 `make test-wiki-roundtrip`，查看[实际请求与断言](../tests/integration/wiki_case.py)。它在隔离副本演练管理审批和两个独立 stdio 会话，不写当前项目记忆。

## 九个 stdio 工具

`cairn serve --transport stdio` 由宿主启动，使用 SDK 的初始化、工具发现和调用。结果同时提供 structuredContent 和等值 JSON 文本。客户端检查 isError 及 error_code。CLI 普通错误以退出 1 和 stderr JSON 返回，参数解析错误退出 2。context 的预算阻塞仍会完整输出 ContextPack 并退出 0，必须检查正文状态。

| 工具 | 最小输入或契约 | 关键输出 |
|---|---|---|
| project_status | `{}` | 项目、工作区、代码快照、提交与投影及索引版本、到期提示、Wiki 复核清单 |
| context_get | ContextRequest，必填 task、phase | 上文的 ContextPack |
| memory_query | MemoryQuery，允许 `{}` | items、total_count、next_cursor、complete |
| memory_get | memory_id，可限制 record_version | 一条活动记录及可能的来源复核提示 |
| wiki_get | page_id，可选 section_id、page_version、view | 有版本的整页或章节、来源、当前性与最新编辑版本 |
| change_capture | ChangeRequest | 持久回执和三个分开的提交、投影、索引状态 |
| change_get | idempotency_key | 原始回执及当前就绪信息 |
| archive_status | `{}` 或 job_id | 作业、上次有效成品、调度和待处理任务 |
| archive_request | kind 为 full_snapshot 与稳定的 idempotency_key | 仅显式启用时排队，随后以 archive_status 核对 |

`project_status.wiki` 与 CLI `status` 的同名对象包含页数 `total`、需复核页数 `needs_review`、布尔值 `truncated` 和至多 32 项 `items`。先列需复核的页，两组内按页面 ID 排序。每项包含 `page_id`、`kind`、`latest_page_version`、可空的 `published_page_version` 及 `review_reasons`。仅给出定位信息。用 `wiki_get` 查正文，编辑前取最新整页版本。

| 复核原因 | 操作 |
|---|---|
| PENDING_REFERENCES | 最新稿仍待审，核对提案结果及正式记录再提交 |
| SOURCE_OR_RECORD_CHANGED | 已发布页有引用失效，先核查本次改动涉及的来源和记录，再局部修订 |
| REBASE_REQUIRED | 先处理工作区基线，重新取得状态 |

`change_get` 保留原始写回的身份、请求摘要和记忆版本。`projection_status`、`index_status` 和 `archive_due` 随当前水位与调度状态重新计算。恢复到独立根或控制库后，即使回执原件逐字节相同，也要重新查看这些字段。

审批、修复、同步、基线推进和恢复只有管理入口。不要把本机账户的 shell 能力授予不受信客户端。可参考[服务端工具表](../src/cairn/server.py)、[独立 Node 读取](../examples/read_context.mjs)及[实测兼容性](evaluation/compatibility.md)。

## 常见失败

| 结果 | 操作 |
|---|---|
| PROJECT_NOT_BOUND、SCOPE_DENIED | 检查私有绑定、权限、项目标识、根和工作区。不要改写他人的绑定 |
| VERSION_UNRESOLVED、REBASE_REQUIRED | 检查祖先、索引、脏状态和主线变化，核对后显式推进或重新绑定兼容工作区 |
| REVISION_CONFLICT、IDEMPOTENCY_KEY_REUSED | 查原回执与当前版本。新任务使用新标识。相同任务的未知结果只按原载荷重放 |
| SOURCE_UNVERIFIED、SECRET_DETECTED | 回到已经提交的真实来源核对，先移除敏感信息。不要将原载荷贴到日志中 |
| MEMORY_NOT_READY、投影 PENDING | 检查实例和迁移，必要时运行 repair 后核对状态。已持久的回执可以按原键重查。未确认时单列记忆写回阻塞 |
| INDEX_LAG、INDEX_UNAVAILABLE、ATLASRAG_MAINTENANCE | 检查结构化视图与范围，在维护窗口同步，不尝试公网补查 |
| ARCHIVE_STORAGE_FULL、ARCHIVE_CORRUPT | 不切换存储。核对空间、登记摘要和上次有效成品。保存失败证据后处理原作业 |

禁止默认记录完整上下文、原始对话或敏感请求。出现代码已完成但工具不可用时，应保留业务测试结果并报告 MEMORY_CLOSURE_BLOCKED，不猜测记忆提交成功。
