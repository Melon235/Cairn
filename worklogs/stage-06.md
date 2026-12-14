# S6 · 关系与 Wiki

基线 `192e91c`，实施与复核的模型及 effort UNKNOWN。任务为[实施路线](../docs/planning/implementation-plan.md)的 S6。开始前真实 MCP context_get 读到 `04345bc92f027fda5239ae60b0d4d6a63483c31b`，3 条经验，完整，语义索引不可用。

实施见[ADR 0008](../docs/adr/0008-related-navigation.md)。新增 relations、scopes、wiki，调整 context、views、mutations、db、errors、cli。复用 PostgreSQL 001 的边投影。不启用全局开关。完整关系分页与一跳上下文分离，Wiki 可随时从当前版本重新生成。契约和集成用例位于 tests/{contract,integration}/test_relations.py。

| 命令 | 退出 | 范围 |
|---|---|---|
| make verify | 0 | 修正变量命名和可空分组类型后，29 源文件 strict mypy，46 单元、69 契约通过 |
| make test-integration | 0 | 旧 85 项在专用 PG 通过，110.10 秒 |
| pytest -q tests/integration/test_relations.py | 0 | 新 7 项单跑，18.32 秒，含官方 MCP SDK stdio 与 CLI |

以上均无跳过。用例验证同一规则的十个邻居按 3 条分页与完整集合相等，普通一跳只取八条且二跳不串入。历史三次替代后仅最新规则有效，再停用后无当前结果。破坏 PG 边投影会拒绝，repair 后可重新查询。核查四种开关组合、Wiki 篡改、代码与记忆变化、链接替换以及预算不足。使用临时合成业务仓，无外部代码图或生成式摘要。此阶段不评估增益。

初审树 `b3d65172db3ed8e0b4830b71fc8809db9fa5aea0`。实施者合跑 make test-integration 92 passed in 126.92s，独立复核 make verify 115 项和真实专项 7 项通过，均退出 0。额外探针发现三处 P1，CHANGES_REQUIRED。普通修订能用同 ID 偷换已审批关系的引用，Wiki 每个模块重复完整来源和范围，路径笛卡尔积在锁内增长过快。已锁定历史替代边的完整来源，在 capture、审核两处检查。模块改为锚点，限额 16 MiB，加入线性增长测试。对新写入限制每维 128 项，对存量记录保留读取，优先用集合验证，复杂模式最多比较 256 对。新增自动接受与审核重绑定、旧提案、旧大范围读取、交集位于末项、超限及渲染失败回归。第一次修复后专项 12 passed in 23.58s。将范围上限移至新写入契约后 make verify 退出 0，46 单元、73 契约通过。
