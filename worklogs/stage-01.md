# S1 · 领域契约与权威存储

基线 `a345473`。按[任务简报](../docs/planning/implementation-plan.md)实现 S1。串行实现和独立审查的精确模型与 effort UNKNOWN。

- pyproject.toml、uv.lock、.python-version、Makefile、.gitignore 建立锁定的 3.11 工程。
- src/cairn 的 models、safety、binding、code、git、store、errors、cli 与包入口实现[契约](../docs/adr/0003-contracts.md)。测试在 tests/conftest.py、unit 和 contract。
- 初始 `uv sync --offline` 退出 0，缺少 binding 时的初始 pytest 退出 2。首次 mypy 退出 1，补齐 schema 类型标注。首次完整 `make verify` 退出 0，ruff 检查与格式、mypy 9 源文件、15 单元及 31 契约测试通过，0 跳过。使用真实临时 Git、并发 CAS、CLI 子进程和合成记录，无 PG 或模型。
- 限制为本地同一信任域，未承诺并发编辑业务文件时的事务快照。仍未实现 capture、PG、MCP、索引和归档。知识维护 BOOTSTRAP_NO_MCP。
- 下一任务 S2 在既有契约上加幂等与审批、PG 原子投影和恢复。重点复测 ref 前后、事务前后、重查与工作区隔离。

## 复核依据

初审树 `24d467092e4f69f6162733f27ba0b5f653367c23`。追加手动检查均退出 0。对临时 bare 仓连续发布 20 个 receipt 路径后，逐个核实引入提交并运行 `git fsck --strict`。在含中文、空格和 & 的目录注册两工作区，确认独立基线、0600 配置和未变的业务 HEAD。含敏感值的批量更新没有发布其中的安全文件。

初审 CHANGES_REQUIRED。复现并修复未发布提交和 tree 读取、绑定失败的副作用、规范化后超长、转义后敏感值漏检、双斜杠根目录、索引隐藏改动与 gitlink、首次发布中断重试。两批新增回归修复前分别为 4 failed 和 5 failed。修复后 `make verify` 退出 0，23 单元、32 契约通过。

复查补充拒绝符号链接 .git 及来源 tree ID，新增回归先失败。最终 `make verify` 退出 0，24 单元、32 契约通过。

复验树 `6996d8294c215eec5f82699db7e1e866c62913f6`。独立审查 PASS。复核者对 git archive 固定树独立运行 make verify，退出 0，56 项通过、0 跳过。另用临时仓独立重放八项并核对已发布历史、绑定重试、linked worktree 与 NFC 边界，退出 0。后续阶段依赖未计入 S1。S1 gate PASS。
