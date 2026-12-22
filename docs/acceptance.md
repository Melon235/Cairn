# Cairn 0.1.0 · 验收与支持范围

本版本面向单机项目记忆。下表 S0–S8 为版本发布时的记录。[G1](adr/0010-versioned-wiki.md) 在此基础上新增工作区 Wiki 和 004 迁移。实际运行结果按阶段记录，S0–S8 的命令和修正见[发布日志](../worklogs)。[演示](demo.md)使用固定的业务代码和脚本化审批。[评测](evaluation/pilot.md)单独使用历史工程任务，二者都不衡量自主编程成功率。

## 实测环境

下表记录原版 S0–S8 的依赖与环境。G1 起使用 004 迁移，G2 起上游固定在本地分支的 4ab49bd3，另有需单独授权的可选 [LLM 重排](operations.md#可选的-llm-重排)。原版表中的上游提交只用于历史对照和迁移演练。

| 组件 | 版本与状态 |
|---|---|
| 基础工具 | Linux / WSL，CPython 3.11.16，Git 2.43.0，uv 0.12.8，GNU Make。当前包只声明 Python 3.11 |
| 运行库 | Pydantic 2.13.5，psycopg 与 psycopg-binary 3.3.6，mcp 和 mcp-types 2.3.0。锁文件见 [uv.lock](../uv.lock) |
| 客户端 | Python 官方 SDK 通过 stdio 协商 2026-07-28、2025-11-25。Node.js 22.22.2 独立只读客户端使用 2025-11-25。Codex CLI 0.177.4 通过隔离工具和技能清单检查 |
| 存储 | 专用 PostgreSQL 17.8，Cairn schema 迁移 001–003。演示业务数据使用 Python 内置 SQLite。全量归档由本地文件和 PG 登记信息共同支持 |
| 可选语义层 | [AtlasRAG 固定版本](https://github.com/Melon235/AtlasRAG/tree/328aaafae4c7c4b0afb0b60271bdd6957a2d5481)，专属 PG 和 Milvus 2.6.20，pymilvus 2.6.17，PyTorch 2.13.0+cu126，Transformers 5.19.0，CUDA 0，RTX 3070 Laptop 8 GiB |
| 向量与重排 | 本地 Qwen/Qwen3-Embedding-0.6B，revision `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3`。BAAI/bge-reranker-v2-m3，revision `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`。权重预先缓存。无联网下载、生成、Query Rewrite 或 Web 检索 |
| 实施与复核 | S0–S8 串行实现，每阶段有独立复核。实际模型标识与 effort 未提供可核实信息，记为 UNKNOWN。未测试账户对指定开发模型的调用权限 |

## 阶段与证据

| 阶段 | 交付和已执行验证 |
|---|---|
| [S0](../worklogs/stage-00.md) | 仓库审计、固定上游入口、初始风险与阶段退出条件。45 个定向上游测试 |
| [S1](../worklogs/stage-01.md) | 记录编码、工作区绑定、脏快照、独立 Git CAS 与来源。包括拒绝未发布对象 |
| [S2](../worklogs/stage-02.md) | PG 投影、幂等与审核。覆盖并发、错误版本、ref 与事务前后故障 |
| [S3](../worklogs/stage-03.md) | SDK 双协议、工具与技能清单、回执、作用域和溢出补读 |
| [S4](../worklogs/stage-04.md) | 本机模型实际构建、Dense/BM25 混检、融合重排、父子来源、维护、失联与撤回 |
| [S5](../worklogs/stage-05.md) | 时钟和次数阈值、并发、中断重试、损坏拒绝、空根恢复、语义索引重建 |
| [S6](../worklogs/stage-06.md) | 一跳关系、生命周期闭包、受限查询、可验证导航、开关组合与历史数据限制 |
| [S7](../worklogs/stage-07.md) | 技能 13 个正例和 16 个负例、边界与移植测试，28 个历史任务各两次检索、四组配对和双重放 |
| [S8](../worklogs/stage-08.md) | 安装、CLI 帮助、文档命令、跨进程读写读、到期中断与恢复。最终复核和项目回执见该日志 |
| [G1](adr/0010-versioned-wiki.md) | 版本化正文、可核验来源、独立进程读回、审批隔离与升级恢复。见[实际读写事件](evidence/wiki-g1.jsonl) |
| [G2](adr/0011-bounded-ranking.md) | 固定本地 AtlasRAG 4ab49bd3。官方 deepseek-flash 的真实候选重排、拒绝出站和替身超时分别见[排序记录](evidence/rerank-g2.jsonl) |
| [G3](adr/0012-wiki-evidence.md) | [同一查询](evidence/wiki-g3.jsonl)命中已发布章节和原始记忆，保留独立规则及一跳来源，变更后排除失效证据 |
| [G4](evaluation/compatibility.md) | [真实 Codex 调用和交接](evidence/wiki-g4.jsonl)、局部修订、固定截止、独立恢复与旧版迁移。使用临时测试审批与归档阈值 |
| [G5](evaluation/development.md) | [冻结验证版](evidence/delivery-g5.jsonl)覆盖真实接口、混检、恢复后重建和兼容性。十项开发任务两组各合格 7 项，见[逐题结果](../evaluation/development/results.csv)和[逐次读取](evidence/development-g5.jsonl) |
| P0 与 P1 | 来源复核、规则副本折叠、故障经验、同一服务进程的查询复用及文档增量同步。见[分项证据](evidence/p0-p1.jsonl)。上下文体积回放和本机计时均不更新 G5 评分 |

## 复验入口

从干净源码副本按[指南](operations.md)安装，使用专用测试服务，保留完整依赖环境。遇到基础设施缺失应报告未执行或阻塞。单项未覆盖的部分不能用其他命令代替。

| 命令 | 所需环境和覆盖 |
|---|---|
| `make verify` | 仅本机开发依赖和 Git。Ruff 检查及格式、严格 mypy、单元和契约 |
| `make eval-memory-recorded` | 离线复算公开观测。真实冷启动采集另用 `make eval-memory`，需固定上游完整历史与本机模型服务 |
| `make test-integration` | 专用 CAIRN_DSN。临时 Git、PG、真实 stdio。普通索引故障测试使用合成端口。包含 test-failure-injection、test-archive-roundtrip 与 eval-skills 子集 |
| `make test-wiki-roundtrip` | 专用 CAIRN_DSN，本地 Git 包含 4d63de4e 提交。两次启动官方 MCP 服务端，核验有来源的页面创建、更新、重放、冲突和读回 |
| `make test-lesson-roundtrip`、`make test-lesson-atlas` | 本地 Git 包含 a9014ad。前者用三个会话核对实际故障经验、来源和归档。后者还用第四个会话实测本机混检，需专属 AtlasRAG。另设 CAIRN_TEST_RESTORE_DSN 可验证跨库恢复 |
| `make test-portability` | 另需 Node.js，21 条规则跨页读取、服务不可用 |
| `make test-codex-discovery` | 本地 Codex CLI，仅列出 9 工具与 3 技能，不启动模型会话 |
| `make test-codex-workflow` | 本地 Codex app-server 与专用 PG。真实工具调用、技能流程、到期归档和隔离恢复。另设 CAIRN_TEST_RESTORE_DSN 使用第二个投影库 |
| `make test-clean-install` | 专用 CAIRN_DSN 和 uv。检验源码包、wheel 内容及安装，确认 19 个帮助入口和 16 份 Schema，随后从包内演示执行[完整流程](demo.md) |
| `make test-atlasrag-integration` | 全部[专属服务](operations.md#可选本机混检)。真实本地模型、发布水位、恢复后重建与中文多父块 |
| `make verify-release` | 串行执行 verify、eval-memory-recorded、test-integration、test-portability、test-codex-discovery、test-codex-workflow、test-clean-install、test-atlasrag-integration。离线复算不包含重新采集。Wiki 和故障经验往返、迁移、性能及付费验证另跑 |
| `make test-upgrade` | [独立空库与原依赖](operations.md#从-003-升级)。原版与 G1 的数据和归档、旧索引免重建读回 |
| `make test-rerank-live`、`make test-wiki-atlas-live` | 专用服务与单独批准的模型、预算和数据出站。分别验证实际排序及 Wiki 和原始记忆混检 |
| `make test-session-rerank-live` | 同样需明确批准。一个 MCP 进程内验证两组范围的排序与去重，修改来源后再查降级行为，含重试最多四次 HTTP 尝试 |
| `.venv/bin/python -m evaluation.maintenance` | 专用测试服务，无外部排序配置。四份文档、三次同步、五次本地查询。输出工具往返、阶段耗时、实际文档版本变化及预算 |
| `.venv/bin/python -m evaluation.replay_context B` | 私有交接中的原始 B 组目录。核对十份响应的字节和摘要，保持原排序且不填补空位，离线计算删去过期项与重复章节时的体积 |

[演示事件](evidence/demo.jsonl)来自本机一次实际 Docker 演示。承载归档作业的子进程按设计退出 73，整体脚本退出 0。在同一截止点上第二次尝试通过，归档含三份回执，重建的 PG 视图与原始集合相符。示例 ID 仅用于交叉核验，不可在其他服务上直接调用。

## 保留的边界

- 仅支持受信本地用户、Git SHA-1 和可解析的工作区基线。未实现网络多租户、组织身份、签名审批或远程访问控制。能用同一系统账号执行管理 CLI 的程序属于信任域。正文和检索结果可能含指令，不会获得权限。敏感信息扫描会有漏报和误报。
- 不自动还原任意历史代码版本，不猜测分叉、根路径迁移或存在覆盖冲突的工作区。缺祖先、不完整 checkout、未合并索引、gitlink、assume-unchanged 和 skip-worktree 等场景见[快照约束](adr/0003-contracts.md)。快照采集期间应避免并行编辑。忽略文件不在指纹内。未提交内容不能用作已验证的代码来源。
- Git 发布、PG 投影和语义索引分开推进。无跨存储原子提交。PG、磁盘或客户端故障要查真正回执和水位。规则冲突检查有明确范围，不能判断任意自然语言矛盾。来源能证明所引用的字节，无法证明业务真实性或测试执行。
- 关系查询和派生导航默认关闭。版本化正文定向读取独立可用。[关系约束](adr/0008-related-navigation.md)包括范围维度上限、复杂路径判定、替代链长度和 Wiki 体积。没有全代码图或生成式整理。结构化读取预算以紧凑 JSON 字节估计。试点观测到多列规则、预算阻塞和缺失文件名。
- [归档](adr/0007-full-archive.md)覆盖可达记忆 Git 历史、工作区绑定、提案、审查、记录、关系、回执、版本化 Wiki 和已保存的引用。每个 Git 对象最多 2 MiB，至多 24000 对象、展开合计 128 MiB，成品最多 8192 文件、224 MiB。不备份外部代码仓、原始外部文档、凭据、模型、向量库或运行控制表。必须另备可信登记、配置与源码。仅接受当前信任域的登记成品。无自动删除、异机灾备、加密归档、强制物理擦除或物理断电测试。
- 用户的系统调度器、全局客户端集成和生产库保持原状。未覆盖所有宿主、模型对任意自然语言的技能自动触发、CPU 推理、超大历史或长期负载。测试里时钟和磁盘耗尽可以注入，真实进程中断、数据库恢复与 GPU 检索另有记录。远程调用限已批准的排序端点与数据范围。[开发任务比较](evaluation/development.md)和原始检索试点分开统计。
