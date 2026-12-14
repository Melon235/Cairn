# S2 · 写回和恢复

基线 `25fbf4e`。任务边界见[实施路线](../docs/planning/implementation-plan.md)、[ADR 0004](../docs/adr/0004-projection-and-review.md)。实现及独立审查的精确模型 / effort UNKNOWN。

变更涉及 changes、mutations、views、service、db、001_projection.sql、binding、cli、锁文件与测试。单一写入流程支持 no-op、五种有界操作、候选审核、显式基线更新和水位恢复。业务仓外独立数据目录，测试数据库为回环临时 PG 17.8，未接触既有数据库。

| 命令 | 退出 | 实际观察 |
|---|---|---|
| `uv sync --offline` | 0 | psycopg 3.3.6，未使用外部服务 |
| 初次 `pytest -q tests/integration/test_capture.py` | 4 | 应用服务尚未创建 |
| `make verify` | 0 | lint、mypy 14 源文件、24 单元、43 契约，0 跳过 |
| `make test-integration` | 0 | 20 passed，0 跳过，18.77 s |

测试证据位于 tests/integration/test_capture.py、test_policy.py、test_failure.py。真实 Git、PG、CLI，合成业务仓和可控故障。测试 ref 及 PG commit 前后中断，另用进程异常退出与两进程重试核实回执。包含 PG 写故障、无 DSN、重复投影和 outbox 唯一、审批摘要与版本冲突、双工作区覆盖、跨项目隔离、撤销、拒绝和快照过滤。

尚未执行 MCP、AtlasRAG、真实归档。知识维护 BOOTSTRAP_NO_MCP。下一任务 S3 锁定 SDK，验证 stdio 客户端、受限查询、预算、候选与真实 closure，未提供归档能力前明确拒绝。

## 初审与修复

初审树 `0840f0f4c97850a30c490bf714c6bf1cc2847d36`，CHANGES_REQUIRED。独立合成数据和项目回归复现兄弟分支继承生效或撤销、跨提交追加关系的来源矛盾、失效关系阻断撤销、脏快照覆盖宽范围经验、断库重复请求无法重取已提交结果。按 ADR 0004 逐项修复。修复后 `make verify` 退出 0，67 项通过，`make test-integration` 退出 0，26 passed in 22.38s，无跳过。

复验树 `dbe2c5858253661205d2a93677381a68ddaf6ae3`，基线至复验树的 binary diff SHA-256 为 `2e1c972460d9239b40c3116b5c8a359b6b0eec175e78003524520f16905933bf`。独立审查 PASS。复验 git diff --check、make verify、make test-integration 退出 0，24 单元、43 契约、26 集成通过。另独立重放 8 项回归全部通过。未测物理断电、PG 集群。五类阻塞均已关闭。S2 gate PASS。
