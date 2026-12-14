# 验收与故障注入

S0 制定的命令目标，执行证据见对应 worklog。所有阶段保留上阶段回归；未运行项不能记为通过。

| 阶段 | 拟实现 make 目标 | 故障或输入 → 预期 |
|---|---|---|
| S1 | lint、typecheck、test-unit、test-contract | 重排键、换行 → 稳定散列；越界路径、符号链接、伪造字段、secret、无祖先、陈旧 ref → 发布前拒绝 |
| S2 | test-integration、test-failure-injection | 同 key 同 payload → 相同引入提交；异 payload → 冲突。两工作区更新 → main 隔离。ref 前失败不可见，ref 后或 PG commit 前后失败可重放，outbox 不重复 |
| S3 | test-contract、test-integration | 官方客户端初始化、工具列表、上下文、capture、change_get。候选无效力，超预算整条分页或阻塞。新写入不污染旧分页。工具失联单列 closure BLOCKED |
| S4 | test-atlasrag-integration | 真实模型和存储，混合命中与父级来源可核验。撤销后旧索引、另一工作区、Milvus 故障、维护时不可误报就绪，不发 Web 请求 |
| S5 | test-archive-roundtrip、test-failure-injection | 独立 tick、7 天或 30 次 closure、重试固定 cutoff、后续写入隔离。各构建状态中断、并发、磁盘满、损坏保留 last-good。恶意路径、超限、旧敏感内容和非空目标拒绝。恢复逐项比对记录、绑定、关系、提案、回执，语义重建分开测 |
| S6 | test-contract | 关系错端点、跨范围、替代环拒绝，链式替代不因一跳截断复活。集合分页等于完整集合。过期 Wiki 不进入上下文 |
| S7 | eval-skills、eval-memory | 指令性文档仅作数据，验证伪造审批、注入、项目越权防护。技能正负例和服务不可用分开统计 |
| S8 | verify 做离线检查，test-clean-install 验证包内演示，verify-release 串行运行完整发布验收 | 清洁安装、真实 CLI 帮助、跨进程读写读、提案、到期、中断重试、恢复与核对 |

临时 Git、假时钟、可控故障和测试替身可验证确定性行为。真实 PG、SDK、AtlasRAG、模型和宿主分别提供证据，替身不计入真实集成。

## 最小消融预注册

按时间固定任务前代码和可见事实。A 用原文和 AtlasRAG，B 用相同检索加类型化版本，C 在 B 上开关系，D 在 B 上单开概览。相同输入事实、solver、工具、时点及预算，禁用未来答案。包含跨模块、替代、移动、修复与低知识需求对照。按任务配对报告样本量、失败、当前规则精确率和召回、过期误用、来源、可执行检查、时间及可观测成本。小样本仅作试点，区分检索、确定性任务检查和真实编码模型任务解决率，禁止据此虚报增益。
