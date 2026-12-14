# 请求说明

从 project_status 拿 project_id、workspace_id、code_snapshot 和 committed_memory_revision，将最后一项用作 expected_memory_revision。添加 change_id、idempotency_key、summary，并在 operations 与 noop_reason 中选一项。

记录来源由 `cairn source 相对路径` 提供真实提交和文件摘要，再填写 source_id 与 kind。工作区的未提交文件不能冒充提交中的来源。规范草案等待管理员在受信 CLI 复核。发生错误时不要把新内容放进之前已提交的键。
