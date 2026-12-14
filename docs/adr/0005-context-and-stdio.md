# ADR 0005 · 受限查询和 stdio 传输

S3 锁定 mcp 与 mcp-types 2.3.0。传输和协商交给 SDK，所有工具使用同一个受信项目绑定。只注册八个工具，禁止通过客户端切换 repo、审批或恢复。返回 structuredContent 和等价的紧凑 JSON 文本。错误经过统一映射，工具正文属于不可信输入。

## 范围与版本

context_get 需要 task、phase，可传 scope、code_snapshot、token_budget 和 include_proposals。服务自行核实本地快照。全局规则总是可见，显式路径、模块、概念任一匹配即选中。星号匹配单段，双星号可跨越零或多段。没有命中且仍有未提供维度的硬规则单列 unresolved_scope_count，提示补足范围。BUSINESS_RULE 和 ENGINEERING_CONVENTION 属于硬约束，已接受的决策、经验、实现事实和术语分组返回。

memory_query 不带 scope 时枚举本视图当前有效的完整集合。每页按稳定 ID 排序。HMAC 游标签入项目、工作区、记忆提交、视图内容摘要、代码指纹、完整筛选和位移。任何不匹配均要求从头查询。密钥是服务端本地运行数据，恢复后原游标失效。memory_get 可再限定 record_version。

## 预算与证据

默认预算 6000，以紧凑单份 JSON 的 UTF-8 字节数作保守 token 估计，包含元数据，非模型计费量。先放完整硬规则。规则放不下则返回 MANDATORY_CONTEXT_OVERFLOW、complete=false 和可直接提交给 memory_query 的 mandatory_query。即使元数据本身超预算也要报告阻塞和 metadata_overflow。不得在未补读时声称已读完整。

S3 只有结构化读取。冲突检测限定同目标的多个提案或过期基础版本，来源过期提示核实文件在当前 HEAD 的摘要，不能自动裁定业务含义。命令 `cairn context -` 和 `cairn query -` 从 stdin 接收 JSON。

## 接入

使用 `cairn serve --transport stdio`，从进程环境注入 CAIRN_CONFIG、CAIRN_DSN。参考 [MCP 示例](../../examples/mcp.toml)。把 [skills](../../skills) 下需要的三个目录复制到项目 .agents/skills，保留已有内容，确认宿主发现工具后再按需合并[桥接示例](../../examples/AGENTS-bridge.md)。

`make test-codex-discovery` 仅在已安装 Codex CLI 的宿主运行。使用独立临时 HOME、CODEX_HOME、项目和本地服务做库存检查，不启动对话或请求模型。真实工具调用由 `tests/integration/test_mcp.py` 的官方客户端执行。工具发现、模型自行决定调用和任务成功率分开验证。移除配置片段即可停用，原始记忆独立保留。
