---
name: project-memory-update
description: 在已绑定 Cairn 的项目中完成独立功能、缺陷修复、重构或机械变更后，报告完成前执行知识影响检查，写回增量或有原因的 no-op 并重查回执。未完成计划和只读咨询不写入。
---

# 核实完成状态并写回

1. 查看真实 diff 和测试结果。调用 `project_status` 获取项目、工作区、记忆水位和代码快照。需要时调用 `context_get`、`memory_get`。
2. 为本次变更保留稳定 change_id 和 idempotency_key。根据发现的工具 schema 构造 `change_capture`。规范类提交候选，条件性经验需注明条件。不能通过参数自行批准，不能把测试声明当作可信运行证明。
3. 没有可复用知识时写清 noop_reason。禁止上传凭证、完整私密日志、会话或隐藏推理。不要为记录而提交业务代码。
4. 调用 `change_capture` 后用原键 `change_get`。超时先查回执，再决定是否原样重试。冲突时重读并核实，不自动覆盖。
5. 分别报告代码完成状态、receipt_id、knowledge_effect、durability、投影和语义索引状态。工具缺失或无法确认时报告 `MEMORY_CLOSURE_BLOCKED`，保留最小脱敏交接。

见[请求说明](references/workflow.md)。

带可信事件的宿主可以参考[事件清单](references/events.json)。事件只用于选择流程，授权仍由宿主和服务核对。
