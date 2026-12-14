# S5 · 可校验的全量归档与独立恢复

基线 `7b1b569`，实施与独立复核的精确模型及 effort UNKNOWN。按[任务简报](../docs/planning/implementation-plan.md)与[ADR 0007](../docs/adr/0007-full-archive.md)实现。开始前真实 MCP context_get 读取 `e10e154c8a6c95722e2bb0ac27fcc52ce4220f01`，经验两条，完整，语义索引不可用。

新增 archive_models、archive_jobs、schedule、history、archive_files、archive_verify、archives、003 SQL；接通 CLI、MCP 和归档 Skill。PG 保留受信 catalog 与作业状态。没有启动后台定时器或删除任何成品。

| 命令及证据 | 退出 | 结果 |
|---|---|---|
| make verify | 0 | 26 源文件 strict mypy，41 单元、52 契约通过 |
| make test-integration | 0 | 专用 PG，74 passed in 99.72s |
| make test-archive-roundtrip | 0 | 上述测试中的 25 项单独重跑，44.06 s |
| pytest tests/integration/atlas_case.py::test_restored_store_rebuilds_semantics | 0 | 真 GPU、独立 PG 与 Milvus，1 passed in 98.78s |
| CLI migrate / maintenance tick --due-only / archive create / verify | 0 | 自用数据根 S4 截止点初次未到期。手动归档 `arc-959a148bd66621f6a2461aed1cac3ade6df25c05b178502772265651809218c8`，28 个 Git 对象、7 个快照文件、2 个回执与 2 条来源 |
| CLI archive restore、project bind、change-get | 1 / 0 | 首次路径检查把空 .git 占位目录判为仓库。修正后独立目录绑定成功，读回 S4 原回执和同一提交，投影 READY |

以上 0 跳过。时钟测试检查 7 天前 1 微秒、边界、停机 35 天补一次、30 次不同 closure、重放、重复检查。跨工作区样本含 main、两次替代、关联事实、待审提案、peer 经验与 no-op。故障测试使用真实子进程在 REQUESTED、PINNED、BUILDING、VERIFYING、VERIFIED、目录重命名后和 PUBLISHED 后分别退出 73，再由进程外重试。并发两键同 cutoff 共用成品。磁盘不足为注入 ENOSPC，另测篡改、旧策略与旧历史敏感内容、链接、文件权限、输入和展开上限。

恢复分层验证。代码仓和原 source 暂时不可用的合成场景由 CLI 验证并还原。真实语义场景先验证结构化集合，单独 index sync 后通过本地混检取得原发票规则，映射目录与原部署隔离。外部仓库、控制表与模型不在包内。未执行物理断电、异机灾备、远程调度或超大历史性能测试。

初审树 `14c9197d714313c283d649b03e87aac09796d293`，CHANGES_REQUIRED。独立执行 93 项离线测试和 25 项归档集成通过，另以合成探针复现七项风险。修复跨数据根目标污染、陈旧成功覆盖损坏事件、旧失败作业阻塞新截止点、生产者版本标签不兼容、同截止点策略切换的时间水位、状态多次读取不一致、历史根缺策略与布尔版本混淆。补充历史来源集合和恢复时安全扫描失败登记。新增恢复与验证交错、磁盘复读、不一致状态、旧引用与跨版本、失败重试、策略切换及历史身份负例。中途 make test-archive-roundtrip 29 passed in 44.90s，make test-failure-injection 30 passed in 28.39s。追加并发和目标测试单跑 6 passed，22 deselected。修复后 make verify 退出 0，46 单元与 52 契约通过。

复审树 `6fdd7660c2c5a11c7e492535093b5b61aeb87cc9`。实施者 make test-integration 84 passed in 109.35s，make test-failure-injection 36 passed in 53.45s，退出 0。独立 make verify 98 项、归档专项 35 项、额外 11 项回归通过。独立探针另发现续跑时只核对内存中的成品，可能在磁盘已改变时登记，CHANGES_REQUIRED。已把发布前的磁盘总摘要检查移到正常与重试路径的共同出口，加入测试，强制损坏成品不得登记及推进 last_good。make verify 退出 0，98 项通过。

最终独立复核 PASS。树 `3d6e293e7b5c3a579cacf13352e0a3adf3f35454`，实施者 make test-archive-roundtrip 36 passed in 58.82s。真实 GPU 恢复后重建用例在 `6fdd7660` 启动，1 passed in 116.87s。复核者独立从最终树导出临时副本，原探针、对应测试及前七项回归合计 13 passed in 6.23s，退出 0、无跳过。磁盘损坏返回 ARCHIVE_CORRUPT，进入 FAILED，保留原 last_good。复核的最后一次增量未重复整套集成与 GPU。

项目闭环使用隔离部署的真实 MCP 服务。对干净代码提交 `e5a7041b740244a6be97b78215fb872cabd20922` 执行 context_get 和 change_capture，再在新进程用 change_get 和 memory_get 核对来源及正文，退出 0。回执 `rcpt-fe39eba81a734acf9e31c580e5cd8355`，记忆提交 `04345bc92f027fda5239ae60b0d4d6a63483c31b`，工作区经验 `mem-98a7e78d1f694ccea594d761a60e90f0`，UPDATED / COMMITTED，投影 READY，索引 PENDING。S5 gate PASS。
