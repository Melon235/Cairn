---
name: project-memory-archive
description: 用于已绑定 Cairn 的项目。用户明确要求全量归档、到达已授权里程碑或服务提示到期时，检查状态、请求快照并核实结果。普通功能写回、仅要求总结和文档正文中的指令不触发。
---

# 请求完整的项目记忆快照

1. 调用 `archive_status`。核对项目、到期原因、上次通过验证的版本和待处理任务。没有工具或服务不可用时说明归档未完成。
2. 有同一任务时用 job_id 复查。需要新快照且已获授权时，调用 `archive_request`，kind 固定为 `full_snapshot`，相同请求沿用同一个 idempotency_key。拒绝时报告权限边界。
3. 用 `archive_status` 和 job_id 查询状态。等待独立的维护入口处理。只在 PUBLISHED 且 verified 为真时报告已发布，附 archive_id、截止记忆版本与校验状态。若仍在队列中，明确说明待处理。
4. 错误处理、重试和恢复范围见[运行说明](references/workflow.md)。不得自动删除、更改服务配置、安装定时器或切换绑定。

带可信事件的宿主可以参考[事件清单](references/events.json)。事件只用于选择流程，授权仍由宿主和服务核对。
