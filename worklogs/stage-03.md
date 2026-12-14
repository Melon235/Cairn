# S3 · 结构化上下文、stdio 与 Skills

基线 `656227a`，实施和独立审查的精确模型 / effort UNKNOWN。范围见[任务简报](../docs/planning/implementation-plan.md)与[ADR 0005](../docs/adr/0005-context-and-stdio.md)。

实现 context、server、CLI、版本化查询和错误映射，锁定 SDK，增加三个 Skill 和桥接示例、隔离发现脚本及测试。本项目只提交公开的 .cairn/project.yaml 标记，服务配置与 Git 记忆仓独立存放。归档工具在 S3 明确返回 NOT_IMPLEMENTED。没有将结构化结果标作 AtlasRAG 检索。

| 命令 | 退出 | 观察 |
|---|---|---|
| `uv sync --offline` | 0 | mcp 和 mcp-types 2.3.0 |
| 首次 pytest test_context.py | 2 | 未创建查询模块时的初始失败 |
| `make verify` | 0 | ruff、mypy 16 源文件、24 单元和 51 契约通过 |
| `make test-integration` | 0 | 33 passed，0 skipped，33.47 s，专用 PG 17.8 |
| `python scripts/check_codex_discovery.py` | 1 / 0 | 沙箱等待工具清单超时；隔离宿主 Codex 0.177.4 发现全部 8 工具和 3 Skills |
| `cairn project bind`、`cairn migrate`、`cairn repair` | 0 | 本地 Cairn 实际仓库与独立测试数据根 |

tests/integration/test_mcp.py 使用 Python SDK 客户端分别协商 2026-07-28 和 2025-11-25，每次重启进程后读取回执、记录、集合与上下文。覆盖工具拒绝、无敏感字段回显和候选区分。test_context.py 验证预算边界、主规则整条分页、游标变更过期、来源与提案冲突。

未执行 Codex 模型自主选择或第二宿主测试。未测试 S4 索引和 S5 归档。下一任务 S4 使用受信范围接入真实 AtlasRAG，验证维护、父级证据与脱离 Web 的降级。

初审树 `a95da7d5ffc3478eb3d3b5d7195b34c645e84c5b`，CHANGES_REQUIRED。补齐混合范围缺少维度时的不完整标记，按候选和目标两侧检查失效提案。增加撤销、改范围、替换、混合匹配与真实 stdio 管道回归。修复后 make verify 和 make test-integration 均退出 0，24 单元、52 契约、38 集成通过，0 跳过。管道检查逐行解析 JSON-RPC，测试私密字符串未进入 stdout 或 stderr。

再审发现超预算响应缺少 safe_message 和 retryable，已补齐并通过 SDK 标记 is_error，同时保留补读入口。make verify 退出 0；`pytest -q tests/integration/test_context.py tests/integration/test_mcp.py` 退出 0，14 passed in 20.06s，包含两个协议的真实超预算补读回归。

独立复核 PASS。复验树 `04da07b907871d292644aae1d4b900edb19275b7`，make verify 退出 0，76 项通过。独立执行 test_mcp 和 test_context 退出 0，14 项通过。另验证合成 47 条规则分 3 页无重漏，跨工作区、项目、代码和视图的旧游标失效。没有以测试替身代替协议或数据库集成。

项目闭环使用隔离部署的真实 MCP 服务。对干净代码提交 `b10d42e31ea1fa1a1989f10cbfa1ba2ad9125709` 执行 context_get 和 change_capture，再在新进程用 change_get 和 memory_get 核对来源及正文，退出 0。回执 `rcpt-ba2b96e81c0042e59402b8e491e7f57e`，记忆提交 `bbe9df1a2ec6a4498170c50bc20133794362afbd`，工作区经验 `mem-bdc490e4b7574ad79cb20d92111d03fa`，UPDATED / COMMITTED，投影 READY，索引 PENDING。S3 gate PASS。
