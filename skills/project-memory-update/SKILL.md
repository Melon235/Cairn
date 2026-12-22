---
name: project-memory-update
description: 在已绑定 Cairn 的项目中完成独立功能、缺陷修复、重构或机械变更后，报告完成前执行知识影响检查，写回增量或有原因的 no-op 并重查回执。未完成计划和只读咨询不写入。
---

# 核实完成状态并写回

1. 查看真实 diff 和测试结果。调用 `project_status` 获取项目、工作区、记忆水位和代码快照。需要时调用 `context_get`、`memory_get`。将实际改动路径、来源变化与 wiki.items 中需复核的页面对照。提交前对照项目最低回归和宿主最新计划，在生产及测试均为交付版本时补跑缺项。对适用的历史缺口，按原 check_id 单列新增测试、边界和对照的断言、起点与交付结果。REVIEW_DIFFERENCE 只指出待核的差异。任何失败、中断、未执行或已废止的约定须如实列出。
2. 为本次变更保留稳定 change_id 和 idempotency_key。根据发现的工具 schema 构造 `change_capture`。规范类提交候选。修复可复现故障时按[请求说明](references/workflow.md)核对触发条件、症状、原因、修法、边界和回归检查。来源齐全且 schema 支持时写 `LESSON.diagnosis`。不能通过参数自行批准，不能把测试声明当作可信运行证明。
3. 只维护受影响的记录和章节。用 `wiki_get` 的 latest 视图读取整页，保留其他章节和稳定 ID。核验记录版本和来源，以 expected_page_version 提交 wiki_changes。新规则须经审批。批准后重新绑定正式版本，不将待审内容写成生效规则。
4. 对使用过且仍有效的 verification 清单，按读取版本和 check_id 逐项对照输出。schema 支持时在同次请求的 lesson_reviews 报告实际结果、证据和未验原因。仅本次在交付版本实跑且有匹配 test_evidence 的用例才能报 PASSED 或 FAILED。同一份有效结果可关联多个对应检查。只沿用交接证据时填 NOT_RUN 并注明来源和范围，不能把 COVERED 算作本次执行。新知识可在 diagnosis.verification 留下有依据的步骤和缺口。不要把本次通过结论写成长期事实。
5. 没有可复用知识时写清 noop_reason，仍可报告本次清单结果。禁止上传凭证、完整私密日志、会话或隐藏推理。不要为记录而提交业务代码。
6. 调用 `change_capture` 后用原键 `change_get`。超时先查回执，再决定是否原样重试。冲突时重读并核实，不自动覆盖。
7. 分别报告代码完成状态、receipt_id、knowledge_effect、durability、projection_status 和 index_status。核对 lesson_reviews，列出失败、阻塞、未执行及不适用的检查。另列 wiki_results 的版本与发布状态，按需用 `wiki_get` 重查实时索引。工具缺失或无法确认时报告 `MEMORY_CLOSURE_BLOCKED`，保留最小脱敏交接。

见[请求说明](references/workflow.md)。

带可信事件的宿主可以参考[事件清单](references/events.json)。事件只用于选择流程，授权仍由宿主和服务核对。
