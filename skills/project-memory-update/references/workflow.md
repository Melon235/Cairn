# 请求说明

从 project_status 拿 project_id、workspace_id、code_snapshot 和 committed_memory_revision，将最后一项用作 expected_memory_revision。添加 change_id、idempotency_key、summary，并在 operations 与 noop_reason 中选一项。

记录来源由 `cairn source 相对路径` 提供真实提交和文件摘要，再填写 source_id 与 kind。工作区的未提交文件不能冒充提交中的来源。规范草案等待管理员在受信 CLI 复核。发生错误时不要把新内容放进之前已提交的键。

可选的本地验收命令为 `cairn closure check --key "$KEY" --change-id "$CHANGE_ID"`。使用当前绑定的工作区和当前代码指纹检查对应的持久回执。代码或未提交改动变化后检查会失败。仅检查记录存在与版本匹配，不能证明候选获批、测试正确、语义索引就绪或 agent 自动调用过技能。
