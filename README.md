# Cairn

**Codex Cloud 开发与测评**　从 [Cloud 迁移与交接说明](https://github.com/Melon235/Cairn/blob/codex/cairn-p1/CLOUD.md) 接手。参看 [P1.1–P1.5 交付记录](evaluation/development/flash/P1.md)和 [Yard 连续构建方案](evaluation/development/flash/construction/trial/PLAN.md)。原 P1.5 试点在第 38 位冻结，已有[独立重判](cloud/codex/Cloud-05.md)和[断网压力测试](cloud/codex/Cloud-07.md)。P1.7 从[已安装客户端与成品验证](cloud/codex/Cloud-08.md)推进到[真实工单验收与综合评估](cloud/codex/Cloud-11.md)。[P2 正式验证建议](cloud/codex/P2-readiness.md)列出独立盲测和跨主机恢复尚需的条件。

本分支在之前的公开快照上按阶段发布 P1 的实现和可离线复算的评测材料。原始本地开发历史与私有工作日志不随分支发布。可在安装依赖后执行 `make verify`，用 `.venv/bin/python -SB -m evaluation.development.flash.multifile.tally` 复算[多文件试验](evaluation/development/flash/multifile/results/README.md)。报告中的历史提交号用于标识原始版本。需要从这些提交提取旧源码的对照实验需另备相应的 Git 历史。

**给编程客户端用的本地项目记忆服务。** 当另一个会话接手工作时，它可以查明哪些规则仍然有效、规则来自哪个提交、上次改动有没有成功写回。Cairn 通过 MCP stdio 和 CLI 提供记忆读写，审批和恢复使用本机管理 CLI。

例如，导入服务可能已经写入数据，但客户端没有收到响应。团队决定重试时必须沿用原批次号。下一位开发者可以在改代码前读回这条规则、适用条件和例外。即使有人刚提出按订单号去重，旧规则也会持续生效，直到新提案通过明确审查。

**本地历史导入**　[可选的批量核验与摘要复用](docs/history-index.md)面向经常切换版本或重新启动的项目。原有 `cairn dsh-index` 可作为对照。中文问题检索英文源码时可以[显式启用技术词表](docs/history-terms.md)。

**工作区 Wiki**　用 `change_capture.wiki_changes` 把流程解释和来源随记录一起保存。下个会话可通过 `wiki_get` 或 `cairn wiki get PAGE_ID` 读取整页或指定章节。待审稿不会替换有效正文。规则仍查 `context_get` 和 `memory_get`。完成索引同步后，可按范围检索已发布章节和原始记录。见[写入和读取示例](docs/interface.md#维护和读取-wiki-正文)。

**来源与维护**　来源变更后，任务上下文排除过期建议，仍保留硬规则并标记 `NEEDS_REVIEW`。可把故障触发条件、根因、修法和回归测试写成[有来源的经验](docs/interface.md#有代码和测试依据的故障经验)。[增量同步](docs/operations.md#增量同步与全量恢复)只构建发生变化的文档或章节。见[验证结果和适用范围](docs/acceptance.md#阶段与证据)。

**DeepSeek Harness**　[原生 dsh 插件](integrations/dsh/README.md#flash-专用入口)默认且仅支持 `--preset flash`，主会话与压缩固定到官方 `deepseek-flash`，召回使用本机 BM25。默认 `off` 仍提供规则、历史依据和补读。用 `shadow` 旁路核对，或在批准的工作区显式用 [`assist`](integrations/dsh/README.md#在本轮验证和交付) 核对定义、接口和最低测试。改动后旧验证失效，交付时单列缺口。插件不自动写回或审批。见 [P0 验收结果和证据](evaluation/development/flash/RESULTS.md)。

[36 道新多文件题的三组复测](evaluation/development/flash/multifile/results/README.md)中，off 与旧版各有 28 道严格合格，新版 assist 为 32 道。新版比旧版在 34 道题上更快。包含 5 个通信恢复结果与 1 道重建记忆的题，证据和计费条件未全部达到。参见[单轮核对计时](evaluation/development/flash/latency/README.md)和[结构化交付配置](integrations/dsh/README.md#可选的结构化答复)。

[大型项目构建测试方案](evaluation/development/flash/construction/README.md)包含可运行的千文件合成工程。局部检查通过后，遗漏入口适配器的预置版本仍有 3,072 个成品用例失败。真实项目的插件收益尚待验证。

**既有检索实验**　旧版实验用过自动、向量与混合检索。新版插件拒绝这些配置，历史指标可离线复算。Linux 可[复用项目读取进程](integrations/dsh/README.md#在同一个工作区复用读取进程)。见[36 道新 PR 的等入口三组实测](evaluation/development/dsh_equal/README.md)、[30 道多文件 PR 的分层结果与耗时](evaluation/development/dsh_multifile/README.md)、[18 道公开 PR 的入口和成本对照](evaluation/development/dsh_retrieval/README.md)、[早期本地检索与上下文验证](evaluation/development/dsh_local/README.md)。[此前 Django 对照](evaluation/development/dsh_memory/README.md)使用旧版词法路径，不能说明当前混合检索配置的实际任务收益。

**跨会话验证**　把上次故障的风险、可观察行为、测试位置和证据缺口保存在[经验清单](docs/interface.md#经验清单与本次复核)。下一个会话可按记录版本提交复核结果，回执标明客户端报告和漏报项。历史结果不代表本次验证。

[安装与操作](docs/operations.md) · [动手演示](docs/demo.md) · [命令与 MCP](docs/interface.md) · [版本验收](docs/acceptance.md) · [试点数据](docs/evaluation/pilot.md) · [设计记录](docs/adr/0001-memory-authority.md)

## 运行一次完整演示

在 Linux 或 WSL 上准备好 Git、Python 3.11、uv 和 Make。以下方式使用本机 Docker 启动一次性 PostgreSQL，在仓库根目录运行。

```sh
uv sync --frozen
# 如果本机尚未缓存该镜像
docker pull postgres:17.8-alpine
make demo-docker
```

演示创建独立 Git 仓库和 SQLite 导入服务。三个会话依次提出规则、读取已批准的规则并实现超时重试、提交待审的替代提案。随后触发到期归档，在构建时中断进程，经独立维护命令重试，再恢复到空数据根。最后一行的 `step` 为 `restored`，会报告回执相等且不含截止点之后的新写入。

演示使用真实 PostgreSQL、官方 MCP SDK 和脚本化管理审批，无需 GPU、模型账号或外部 API。结束后移除本次演示容器和临时文件。已设好专用临时库 `CAIRN_DSN` 时可直接运行 `make demo`，该模式在数据库中保留测试投影和作业记录。见[演示说明](docs/demo.md)和[临时库的准备方式](docs/operations.md#准备测试库)。

没有数据库时，可先运行 `.venv/bin/cairn --help`、`make verify` 和 `make eval-memory-recorded`。

## 三个可以单独检查的结果

| 要回答的问题 | 取得证据 |
|---|---|
| 开始工作前，哪些约束适用 | `context_get` 核对项目、工作区、代码快照和作用域，优先给出完整规则与出处。超预算时明确阻塞，提供固定查询补读 |
| 功能完成后，记忆是否持久化 | `change_capture` 提交增量或说明无变化的理由。用同一个键调用 `change_get` 取回回执。审批、Git 发布、PG 投影和索引各有自己的状态 |
| 换环境后，能否取回同一份记忆 | 管理端将完整 Git 历史和截止点文件写入归档，经隔离恢复、重建 PG 和集合比对后发布。恢复时验证登记摘要，只写入新根，切换需单独绑定 |

```mermaid
flowchart LR
    Client["编程客户端与 Skills"] -->|stdio| MCP["9 个 MCP 工具"]
    MCP --> S["Cairn 服务"]
    Admin["本机管理员 CLI"] --> S
    S -->|核对代码和来源| Code["业务 Git"]
    S -->|记录、Wiki 正文、提案、回执| Memory["独立记忆 Git"]
    Memory -->|重建投影| PG["PostgreSQL"]
    PG -->|范围与版本| S
    Memory -.->|可选| Wiki["派生导航"]
    PG -.->|可选维护同步| Index["本机 AtlasRAG 与 Milvus"]
    Index -.->|受限证据| S
    Memory -->|固定截止点| Snap["全量归档"]
    Snap --> Check["隔离恢复与比对"]
```

**部署边界**　面向同一受信主机。绑定配置、数据根和凭据留在业务仓外。只读核对代码提交，首次绑定会创建公开的 `.cairn/project.yaml`。审批与恢复仅在本地管理入口。归档不含外部业务仓、凭据、模型或向量库。未安装系统定时器，周期执行需要运维人员另行安排。见[归档恢复指南](docs/operations.md#归档和恢复)。

## 能力与证据

- **客户端**　[三个项目技能](skills)涵盖任务前读取、功能结束写回和归档检查。[兼容性记录](docs/evaluation/compatibility.md)列出 Python SDK、独立 Node 客户端和 Codex 的测试范围，包括实际 MCP 调用及跨会话维护。
- **索引**　基础使用只需要 Git 和 PostgreSQL。本地混检需另备[固定提交的 AtlasRAG、CUDA 模型和 Milvus](docs/operations.md)。默认离线 BGE。获单独授权后可启用[有界 LLM 排序](docs/adr/0011-bounded-ranking.md)，失败时保留 RRF 顺序。依赖离线时保留结构化读取并报告降级。没有 Web 回退。
- **评测**　在[28 个历史任务](docs/evaluation/pilot.md)上，版本组的规则召回率从原文组的 84.13% 增至 95.24%，精确率从 67.09% 降至 58.25%。固定清单通过 7/28，对照为 6/28。试点未测生成式编码解决率。
- **开发任务**　另用 20 个独立编码会话比较旧版与完整新版。两组在相同的 10 个历史子任务中各合格 7 项，未观察到合格率提升。新版在两次会话交接中检索到了前一题写入的 Wiki 正文和来源。见[验收说明](docs/acceptance.md#阶段与证据)和[全部结果](evaluation/development/results.csv)。
- **跨会话验证**　[跨会话实作和归档](docs/evidence/g6-g8.jsonl)已在隔离项目验证。[分项检查](evaluation/development/behavior_v2/README.md)用真实锁竞争、独立响应流及浏览器回环连接复核旧题。[G9 场景调研](docs/evaluation/g9-scenarios.md)后完成了[两组各 12 次实作](docs/evaluation/g9-results.md)，两组各合格 11 题。
- **检索来源与重复验证**　已重排的父块按记忆或 Wiki 版本轮选。`cairn plan-checks` 用宿主提供的测试证据判断当前输入是否已核验，保留主动复跑。见[设计边界](docs/adr/0015-source-selection-and-checks.md)和[调用示例](docs/interface.md#安排本地验证)。[G10 新一批 12 对任务](docs/evaluation/g10-results.md)两组首交均合格 10 题，观察到的返工从 8 轮降至 1 轮。新版运行的既有测试也较少，不能据此推断普遍提效。
- **接手与最低回归**　[`cairn plan-handoff`](docs/interface.md#接手定位与最低回归)列出当前代码入口、交付前待跑的最低回归和有来源的故障边界。[G11 的 12 对实作](docs/evaluation/g11-results.md)中，G10 和 G11 分别确认合格 8 题和 9 题，各有 2 题因自动审批未能封存。双方都交付的 8 对均跑齐 46 个最低实例，未观察到稳定的覆盖、返工或时间收益。
- **故障经验与断言**　[接手时可关联新增测试](docs/interface.md#从历史缺口核对新增断言)，对照起点和交付版的同一参数实例。[G12 的 12 对实作](docs/evaluation/g12-results.md)将本地封存与宿主写回分开，24 份都完成封存。G11 和 G12 各合格 11 题，均检出 12 个历史风险。有效断言分别检出 50/55 和 49/55 个预置故障，未观察到稳定的交付收益。
- **复现**　`make package` 生成 wheel 与源码包。`make test-clean-install` 在新环境只装运行依赖和 wheel，执行完整演示。`make verify-release` 另需[实测服务和宿主](docs/acceptance.md)。各阶段测试、失败及独立复核见[工作记录](worklogs)。
