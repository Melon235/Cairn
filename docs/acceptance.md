# Cairn 0.1.0 · 验收与支持范围

本版本面向单机项目记忆。实际运行结果按阶段记录，完整命令和修正见[工作日志](../worklogs)。[演示](demo.md)使用固定的业务代码和脚本化审批。[评测](evaluation/pilot.md)单独使用历史工程任务，二者都不衡量自主编程成功率。

## 实测环境

| 组件 | 版本与状态 |
|---|---|
| 基础工具 | Linux / WSL，CPython 3.11.16，Git 2.43.0，uv 0.12.8，GNU Make。当前包只声明 Python 3.11 |
| 运行库 | Pydantic 2.13.5，psycopg 与 psycopg-binary 3.3.6，mcp 和 mcp-types 2.3.0。锁文件见 [uv.lock](../uv.lock) |
| 客户端 | Python 官方 SDK 通过 stdio 协商 2026-07-28、2025-11-25。Node.js 22.22.2 独立只读客户端使用 2025-11-25。Codex CLI 0.177.4 通过隔离工具和技能清单检查 |
| 存储 | 专用 PostgreSQL 17.8，Cairn schema 迁移 001–003。演示业务数据使用 Python 内置 SQLite。全量归档由本地文件和 PG 登记信息共同支持 |
| 可选语义层 | [AtlasRAG 固定版本](https://github.com/Melon235/AtlasRAG/tree/328aaafae4c7c4b0afb0b60271bdd6957a2d5481)，专属 PG 和 Milvus 2.6.20，pymilvus 2.6.17，PyTorch 2.13.0+cu126，Transformers 5.19.0，CUDA 0，RTX 3070 Laptop 8 GiB |
| 向量与重排 | 本地 Qwen/Qwen3-Embedding-0.6B，revision `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3`。BAAI/bge-reranker-v2-m3，revision `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`。权重预先缓存。无联网下载、生成、Query Rewrite 或 Web 检索 |
| 实施与复核 | 当前会话串行实现，每阶段有独立复核。实际模型标识与 effort 未提供可核实信息，记为 UNKNOWN。未测试账户对指定开发模型的调用权限 |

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

## 复验入口

从干净源码副本按[指南](operations.md)安装，使用专用测试服务，保留完整依赖环境。遇到基础设施缺失应报告未执行或阻塞。单项未覆盖的部分不能用其他命令代替。

| 命令 | 所需环境和覆盖 |
|---|---|
| `make verify` | 仅本机开发依赖和 Git。Ruff 检查及格式、严格 mypy、单元和契约 |
| `make eval-memory-recorded` | 离线复算公开观测。真实冷启动采集另用 `make eval-memory`，需固定上游完整历史与本机模型服务 |
| `make test-integration` | 专用 CAIRN_DSN。临时 Git、PG、真实 stdio。普通索引故障测试使用合成端口。包含 test-failure-injection、test-archive-roundtrip 与 eval-skills 子集 |
| `make test-portability` | 另需 Node.js，21 条规则跨页读取、服务不可用 |
| `make test-codex-discovery` | 本地 Codex CLI，仅列出 8 工具与 3 技能，不启动模型会话 |
| `make test-clean-install` | 专用 CAIRN_DSN 和 uv。检验源码包、wheel 内容及安装，确认 18 个帮助入口和 14 份 Schema，随后从包内演示执行[完整流程](demo.md) |
| `make test-atlasrag-integration` | 全部[专属服务](operations.md#可选本机混检)。真实本地模型、发布水位、恢复后重建与中文多父块 |
| `make verify-release` | 顺序运行上表七个目标。离线复算不包含重新采集。Docker 演示、上游历史样本测试和人工检查另行执行 |

[演示事件](evidence/demo.jsonl)来自本机一次实际 Docker 演示。承载归档作业的子进程按设计退出 73，整体脚本退出 0。在同一截止点上第二次尝试通过，归档含三份回执，重建的 PG 视图与原始集合相符。示例 ID 仅用于交叉核验，不可在其他服务上直接调用。

## 保留的边界

- 仅支持受信本地用户、Git SHA-1 和可解析的工作区基线。未实现网络多租户、组织身份、签名审批或远程访问控制。能用同一系统账号执行管理 CLI 的程序属于信任域。正文和检索结果可能含指令，不会获得权限。敏感信息扫描会有漏报和误报。
- 不自动还原任意历史代码版本，不猜测分叉、根路径迁移或存在覆盖冲突的工作区。缺祖先、不完整 checkout、未合并索引、gitlink、assume-unchanged 和 skip-worktree 等场景见[快照约束](adr/0003-contracts.md)。快照采集期间应避免并行编辑。忽略文件不在指纹内。未提交内容不能用作已验证的代码来源。
- Git 发布、PG 投影和语义索引分开推进。无跨存储原子提交。PG、磁盘或客户端故障要查真正回执和水位。规则冲突检查有明确范围，不能判断任意自然语言矛盾。来源能证明所引用的字节，无法证明业务真实性或测试执行。
- 关系和 Wiki 默认关闭。[关系约束](adr/0008-related-navigation.md)包括范围维度上限、复杂路径判定、替代链长度和 Wiki 体积。没有全代码图或生成式整理。结构化读取预算以紧凑 JSON 字节估计。试点观测到多列规则、预算阻塞和缺失文件名。
- [归档](adr/0007-full-archive.md)覆盖可达记忆 Git 历史、工作区绑定、提案、审查、记录、关系、回执和已保存的引用。每个 Git 对象最多 2 MiB，至多 24000 对象、展开合计 128 MiB，成品最多 8192 文件、224 MiB。不备份外部代码仓、原始外部文档、凭据、模型、向量库或运行控制表。必须另备可信登记、配置与源码。仅接受当前信任域的登记成品。无自动删除、异机灾备、加密归档、强制物理擦除或物理断电测试。
- 未启动用户的系统调度器、全局客户端集成、生产库或在线服务。未测试所有宿主、真实模型对技能的自主触发、CPU 推理、远程服务、超大历史、长时负载或实际编码任务解决率。测试里时钟和磁盘耗尽可以注入，真实进程中断、数据库恢复与 GPU 检索另有记录。
