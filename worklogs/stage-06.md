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

独立复核 PASS。最终树 `cf93423093cb16099208c3d8b387b6e4a59f7410`，实施者 make test-integration 97 passed in 132.33s。独立 make verify 119 项，专用 PG 12 项 27.33 秒，0 跳过，退出 0。复核的原始 1024 模块历史输入由 7830561 B 降至 126370 B；513 对 513 条路径末项相同的单次样例从 0.647 秒降至 0.000243 秒，仅作回归观察。原来源替换探针拒绝。实施者在自用绑定运行 wiki build、双开关 context 和 S5 旧归档 verify 退出 0，3 条导航，与完整经验集合一致。此阶段未重复 GPU 路径。

项目闭环使用隔离部署的真实 MCP 服务。对干净代码提交 `32ed7f12a2f3f55517a27c6324b8b0cbbdb9f66a` 执行 context_get 和 change_capture，再在新进程用 change_get 和 memory_get 核对来源及正文，退出 0。回执 `rcpt-11a458a1e5e0453f912395099ee98f3a`，记忆提交 `efe0f3e77dab9a24b0a73a78875d7fc7aaab197b`，工作区经验 `mem-b88d0d856f124e9482292afb02379d11`，UPDATED / COMMITTED，投影 READY，索引 PENDING。S6 gate PASS。
