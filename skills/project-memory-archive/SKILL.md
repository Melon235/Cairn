---
name: project-memory-archive
description: 在已绑定 Cairn 的项目中，用户明确要求全量归档、里程碑或服务提示到期时核实授权并检查归档能力。普通功能写回和要求摘要时不触发。不得删除历史或自行启用定时器。
---

# 检查完整快照能力

先调用 `archive_status`。当前版本返回 `NOT_IMPLEMENTED` 时报告归档未完成并停止。没有可恢复性证据时不得声称已归档。工具缺失应据实说明。

见[验证边界](references/workflow.md)。
