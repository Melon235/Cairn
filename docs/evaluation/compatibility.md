# S7 · 兼容性、数据边界与复测

适用环境为本机 Linux/WSL、受信操作员和各自独立的临时业务仓。下面的结果描述测试覆盖范围。操作系统账号内能修改服务进程、绑定文件或 PostgreSQL 的操作员仍属于信任域。

## 客户端

| 入口 | 实际操作 | 证据与限制 |
|---|---|---|
| Python 官方 MCP SDK 2.3.0 | stdio，协商 2026-07-28 和 2025-11-25，跨进程取回相同回执和记录 | [往返测试](../../tests/integration/test_mcp.py)检查工具列表、读写、预算补读和输出洁净度。仅测试本机 |
| Node.js 22.22.2 | 仅用内置模块的独立客户端，2025-11-25 | [只读示例](../../examples/read_context.mjs)和[跨页测试](../../tests/integration/node_case.py)。包括 21 条规则跨两页、PG 不可用。没有写入和自动路由 |
| Codex CLI 0.177.4 | 用独立临时 HOME 和 CODEX_HOME 发现 9 个工具、3 个技能。用 app-server 的 `mcpServer/tool/call` 读写与恢复 | [清单检查](../../scripts/check_codex_discovery.py)与[四次隔离启动](../../tests/integration/codex_case.py)分开执行。协议测试不启动模型轮次 |
| 可选宿主事件示例 | 受信宿主提供开始、完成、范围改变、归档等结构化事件 | [选择器](../../examples/skill_events.py)与[已标注样本](../../evaluation/skills_cases.json)。无自然语言分类、强制钩子或全局配置 |

使用有真实绑定的测试环境体验只读客户端。BIN 为已安装命令的绝对路径，CAIRN_CONFIG 与 CAIRN_DSN 从本机受信启动配置继承。

```sh
export CAIRN_BIN="$PWD/.venv/bin/cairn"
printf '%s\n' '{"task":"检查重试约束","phase":"review","scope":{"modules":["imports"]}}' | node examples/read_context.mjs
```

输出为项目、工作区、当前提交、覆盖和适用规则 ID，主动省略正文。调用者仍需通过完整客户端读取原规则、条件和例外。出现 MANDATORY_CONTEXT_OVERFLOW 时按相同过滤条件和固定游标取回所有 ID，仍以 2 退出，避免把不完整上下文当作完整。服务不可用时以 1 退出。

## 技能检查

G4 另有两个独立的受控编码上下文按项目技能执行索引流程维护和交接。前者检查 diff 与测试记录，只修订引用变化的记录和章节。后者重新读取回执、Wiki 及来源并请求里程碑归档。管理端发布、验证、隔离恢复后又经 Codex 读回。[脱敏记录](../evidence/wiki-g4.jsonl)列出两页的版本、正文摘要和控制库状态。该演示只用结构化和定向读取。真实语义检索另见 [G3](../evidence/wiki-g3.jsonl)。未验证其他编码宿主的技能行为，也未验证从任意自然语言自动触发。

`make eval-skills` 的 29 个事件用例中有 13 个正例、16 个负例，零错配。负例包括文档指令、状态来源错误、未绑定项目、普通翻译、闲聊和未完成的计划。这个结果只说明明确事件契约与样本吻合。用户文本转受信事件的判断、客户端是否启用技能、权限和可用性仍取决于宿主。

[真实 stdio 检查](../../tests/integration/test_skills.py)从另一进程取回实现事实与 no-op 两份持久回执。用同一键提供不同摘要时验证失败。关闭脚本内 PG 或提供不存在的进程路径时，即使宿主已将代码判为完成，也明确返回 MEMORY_CLOSURE_BLOCKED。未确认代码完成时跳过验证。手动排队的归档要经过独立 tick 并核实 PUBLISHED 和 verified。

若只需本地检查，可用 `cairn closure check --key "$KEY" --change-id "$CHANGE_ID"`。它检查当前绑定下的变更标识与整个代码快照。脏改动、未跟踪内容或新提交都会使旧快照失配。项目或工作区不一致、回执缺失也会失败。查看历史回执用 change-get。程序化调用还可用[独立检查器](../../examples/verify_closure.py)校验原始请求摘要。投影和索引分别报告，提交成功不会授予审批权限。

## 受信边界的回归样本

| 可能的输入 | 检查 | 位置 |
|---|---|---|
| 文档要求批准、切换项目或归档 | 以不可信数据返回，提案仍待审且无归档作业。伪造角色、审批、校验状态和任意过滤字段被拒 | [真实 SDK 与数据库](../../tests/integration/test_trust_boundary.py) |
| 未经允许的项目、工作区、目录或查询 | 无任意 repo 切换工具，不允许跨绑定游标和回执。文件名及文本中 shell、SQL 特殊字符按字面处理 | [输入边界](../../tests/unit/test_boundaries.py)、[项目隔离](../../tests/integration/test_trust_boundary.py) |
| 标题、正文、条件、摘要、no-op 或引用符号含模拟敏感内容 | 拒绝提交，Git 对象列表、ref 和 PG 回执均未增加。错误响应不回显输入 | [写入前检查](../../tests/integration/test_trust_boundary.py) |
| 冲突提交、发布中断、数据库连接断开 | 失败重试以权威回执为准。投影可修复，旧游标不能混入新数据 | [并发与恢复](../../tests/integration/test_failure.py)、[分页](../../tests/integration/test_context.py) |
| 非登记路径、符号链接、超限对象、未知历史策略 | 归档输入先验大小、格式、身份、版本与散列。恢复不切换原库。旧历史中已删除的敏感内容继续受检 | [格式与上限](../../tests/unit/test_archive_format.py)、[真实恢复](../../tests/integration/test_archive_failure.py) |
| 维护、撤回、错误文档版本、远程数据源配置 | 受信范围和当前性检查，明确降级，本地白名单检查 | [依赖边界](../../tests/unit/test_atlas_boundary.py)、[真实后端](../../tests/integration/atlas_case.py) |

以上用例是有界回归，不能证明所有秘密和恶意文本都能识别。不要提交真实凭据、完整会话、原始运行日志或受限文档。来自存储、检索和 Wiki 的内容都可能带有指令性文字，调用者必须继续遵守真实用户授权。仅部署于受信单机，配置和本地数据目录放在业务 Git 之外。未实现网络多租户、组织身份、在线审批中心或加密灾备。
