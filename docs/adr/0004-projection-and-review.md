# ADR 0004 · 发布、投影、审核与基线

S2 实现。小型单机 v1 采用全量派生 PostgreSQL 投影。用专属数据库和 `cairn_v1` schema。外部配置 `CAIRN_DSN` 只传给本地服务，禁止放入项目文件。运行 `cairn migrate` 安装可重入的 SQL 迁移，再用 `cairn repair` 初始化或修复。变更回退需保留 Git 和原数据库，使用新数据库重放。

## 一次变更

`cairn status` 取得绑定、代码快照与预期记忆版本。`cairn source design.md` 计算实际提交的文件引用，另填 source_id、kind。根据 `cairn schema` 的 ChangeRequest，通过 `cairn capture -` 输入 JSON。相同请求重试必须重用原 payload，超时先 `cairn change-get KEY`。每个项目内键与 change_id 都不能复用来覆盖旧数据。

进入项目文件锁后取得 PostgreSQL 会话 advisory lock，缺少数据库或迁移时不发布。Git 发布包含回执核心，读取时从首次引入文件的提交补充版本。PG 事务重建各视图的记录、关系、回执，同步水位和唯一 outbox。提交后投影失败可返回 COMMITTED / PENDING，重查能从 Git 恢复。读取或原请求重放可重建投影，若同水位的实际内容与 Git 不符则停止服务该视图并要求修复。没有分布式 exactly-once 保证。

## 管理入口

- 普通操作不能写入权限字段。事实只适用精确快照，经验需条件，其他规范先提案。提交 test 引用只能证明文件身份，测试结论是 client_reported。
- 管理员先用 `cairn proposal show ID` 核对完整内容与来源，再执行 `cairn proposal approve ID --digest DIGEST --expected-revision REV` 或 reject。审批绑定提案内容、工作区、目标范围、代码快照、基础记录版本和当前发布版本，审计事件记录 OS 身份。业务规范需要设计、决策或需求引用。来源分类仍由人工核对，散列不能判断文档权威。
- 仅受信的本机管理员应运行管理命令。相同 OS 账号可运行 CLI 的程序也有此能力，角色提示本身没有隔离效果。普通 stdio 工具不提供审核、恢复或 main 写入。
- main 批准要求干净代码，且不接受精确快照事实晋升。工作区固定基线。main 发生变更后，旧工作区须明确执行 `cairn rebase --expected-revision REV --code-commit HEAD_SHA`。检测到同 ID 的覆盖冲突或祖先不兼容拒绝自动合并，使用新工作区按来源重新审核。
- 当前策略优先可恢复性，随历史增多投影写入和基线加载成本会上升。待实测再决定增量优化。归档与索引在后续阶段维护独立水位。

## 复核收紧的边界

- 有效规则及其撤销事件都记录操作时的代码提交。兄弟分支即使有共同注册基线，也必须核对适用事件的祖先关系。
- 脏快照可新增精确适用的经验，不能替换、撤销或覆盖较宽范围的经验。此类变更需在确认代码版本后重提。
- 追加关系可以保留原来已验证的同一来源，或在当前提交刷新同内容引用。必须校验保留的历史来源及新增来源。撤销允许保留已失效的历史引用，避免旧约束无法撤回。
- PG 离线时文件锁内只允许按完全相同的 payload 从 Git 回读已有回执，投影状态标记 PENDING。缺少 PG 锁绝不执行新写入。
