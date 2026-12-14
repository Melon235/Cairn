# CLI 与 MCP 调用手册

先完成[绑定和迁移](operations.md#绑定业务项目)。下文假定终端能够运行当前环境的 cairn 与 python，且已设置 CAIRN_CONFIG 和专属 CAIRN_DSN。CLI 读取受信配置，MCP 仅接受配置内绑定的项目和工作区。

## 开始任务

```sh
cairn status
printf '%s\n' '{"task":"检查导入请求超时后的处理","phase":"plan","scope":{"modules":["imports"]},"token_budget":6000}' | cairn context -
printf '%s\n' '{"mandatory_only":true,"scope":{"modules":["imports"]},"limit":20}' | cairn query -
```

核对 project_id、workspace_id、代码指纹和 memory_revision。context 的 phase 可为 plan、implement、review。路径相对业务仓根，范围可有 paths、modules 和 concepts。任一维匹配即纳入。全局规则总是纳入。提供的信息不足以判定范围时检查 unresolved_scope_count。任务跨到其他模块时应带上完整范围重新读取。

ContextPack 的 mandatory_constraints 包含 BUSINESS_RULE 与 ENGINEERING_CONVENTION，先于其他分组。决策、实现事实、条件性经验和领域概念分别进入 decisions、implementation_facts、lessons、concepts。supporting_documents 是可选的检索证据。include_proposals 默认为 false，设为 true 才显示待审提案。待审项的 effective 为 false。另查 conflicts、stale_references、coverage 和 degradation_reasons。调用者仍需验证来源、条件和例外，任何正文都无授权效力。

- 默认 token_budget 为 6000，范围 1–100000。按单份紧凑 JSON 的 UTF-8 字节计，包含元数据。不能用来推算实际宿主 token 或双份协议消息的大小。
- 若 error_code 为 MANDATORY_CONTEXT_OVERFLOW，未返回任何局部硬约束。将 coverage.mandatory_query 整体交给 memory_query，后续只用 next_cursor 替换请求的 cursor。保持筛选和 limit 一致，直到没有下一页。核对总数、版本、完整性和未决范围。有缺口就停止依赖该规则集合的操作。仅元数据也可能超过预算。
- query 不传 scope 表示枚举当前工作区的完整有效集合。每页默认 20，最多 50。游标签入记忆提交、代码、视图和完整筛选。CURSOR_EXPIRED 时放弃旧页，重新从第一页开始。关系筛选见[一跳查询](adr/0008-related-navigation.md#查询)。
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
| 无知识变化 | 仅提交非空 noop_reason，省略 operations，回执为 NO_KNOWLEDGE_CHANGE。需保留相同的身份、版本、快照和摘要 |
| 来源 | 用 `cairn source PATH` 核对当前 HEAD 里的常规文件。另填唯一 source_id 和 kind，按需填 symbol。未提交内容不能充当已验证来源。test_evidence 引用 test 文件，测试结果属于 client_reported |

`cairn schema` 无需绑定即可导出 14 份 JSON Schema。跨字段、权限、Git 祖先与内容检查还由服务执行。单次最多 32 项操作，不能多次更新同一目标。客户端不能授予自己批准、身份或可信运行结果。混合提交可能同时出现 accepted_ids 与 proposal_ids，应分别核对。

## 八个 stdio 工具

`cairn serve --transport stdio` 由宿主启动，使用 SDK 的初始化、工具发现和调用。结果同时提供 structuredContent 和等值 JSON 文本。客户端检查 isError 及 error_code。CLI 普通错误以退出 1 和 stderr JSON 返回，参数解析错误退出 2。context 的预算阻塞仍会完整输出 ContextPack 并退出 0，必须检查正文状态。

| 工具 | 最小输入或契约 | 关键输出 |
|---|---|---|
| project_status | `{}` | 项目、工作区、代码快照、提交与投影及索引版本、到期提示 |
| context_get | ContextRequest，必填 task、phase | 上文的 ContextPack |
| memory_query | MemoryQuery，允许 `{}` | items、total_count、next_cursor、complete |
| memory_get | memory_id，可限制 record_version | 一条当前有效的完整记录 |
| change_capture | ChangeRequest | 持久回执和三个分开的提交、投影、索引状态 |
| change_get | idempotency_key | 原始回执及当前就绪信息 |
| archive_status | `{}` 或 job_id | 作业、上次有效成品、调度和待处理任务 |
| archive_request | kind 为 full_snapshot 与稳定的 idempotency_key | 仅显式启用时排队，随后以 archive_status 核对 |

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
