# S7 · 可信边界、移植检查与配对试点

基线 `8884f57`，实施和独立复核模型、effort UNKNOWN。按[任务简报](../docs/planning/implementation-plan.md)和[试点协议](../docs/adr/0009-paired-pilot.md)推进。开始时真实 MCP context_get 返回记忆提交 `efe0f3e77dab9a24b0a73a78875d7fc7aaab197b` 下 3 条经验，另 1 条因 6000 字节预算省略，无硬规则。改用 32000 字节补读，4 条齐全，项目自身语义索引仍未启用。

## 实现

增加 evaluation/pilot 下的时序采集、真实历史 Git 与 PG 重放、可执行清单和配对统计。examples 下的事件选择与回执核验供有可信事件的宿主参考。Skill 各自声明事件。CLI 和 service 增加 closure check。验收代码在 tests/contract/test_pilot.py、tests/integration/test_skills.py 和 test_trust_boundary.py。未安装全局配置。

| 命令或探针 | 退出 | 结果 |
|---|---|---|
| make verify | 0 | 29 源文件 strict mypy、46 单元和 78 契约通过 |
| make test-codex-discovery | 0 | 隔离清单 Codex CLI 0.177.4，发现 8 项工具和 3 个技能，未发起模型会话 |
| make eval-skills | 0 | 5 passed in 10.37s，可信事件正例 13、负例 16，零错配。真实 SDK 更新与 no-op 两个回执，缺 PG 及找不到进程两种情况分别报告写回阻塞，服务状态不变 |
| pytest -q tests/integration/test_trust_boundary.py | 0 | 9 passed in 6.77s，含不可信指令、伪造审批、身份边界、SQL 与 shell 特殊字符、六个位置的模拟敏感信息 |
| Python 临时历史与恢复探针 | 0 | 28 个父提交逐一验证，44 次写入、41 次程序化批准和 19 条关系。归档前后当前规则 24 条且全集相等 |
| python -m evaluation.pilot.collect | 1 | 首轮首批 16 个 READY，transition 截取从第 55 行开始，缺少代码围栏开头，PG 标记 PARSE 失败。约 8 分钟，未产生任何任务成绩 |
| 上游 MarkdownParser、CanonicalChunker 预检 | 143 / 0 | 沙箱内异步检查未结束，完成宿主验证后终止该重复进程。原始 44 段中只有 transition 失败。改从第 54 行开始，原始数据 SHA 重新计算，复验 44 段均成功 |
| 空白集合重新执行 collect、部分排名重放 | 运行中 / 0 | 首批 17 段成功入库，535.90 秒。前两项各两轮四组共 16 份重放通过范围和预算检查 |

上述通过的测试均无跳过。测试隔离库中的审批是脚本模拟，验证程序按可信标注处理，不代表人工复核时间。严格范围、索引、恢复等各自有命令证据。测量进行期间先审查方法与安全边界，完整结果另行复验。未在此次试点调用收费生成服务，也没有可用的模型自主触发或真实编码任务解决率。

## 方法复核与增量验证

初始方法树 `1492f8d4a8a90061cbad06c18036394a458a6549`，CHANGES_REQUIRED。独立复核者核对 28 个父提交和 44 个来源摘要，运行 make verify 46+78、两个 PG 专项 14 passed in 24.24s。P1 为漏报、多报减少却反计为负。已增加 lower_is_better 控制胜负和反向回归，原始差值仍保留。P2 为随机记录编号可能影响同分可选材料的预算取舍。仅在隔离重放时以来源定位固定新记忆编号。复核者验证 44 个位置互异，并核对 72 个任务时点文件。对 A 组完整度与预算增加复算，对代码移动增加独立的精确快照检查。方法修正复核通过，最终成绩另审。

- 调整导入时一次 Ruff I001 失败，整理后 make verify 退出 0，29 源文件 strict mypy、46 单元与 81 契约通过。make test-integration 退出 0，111 passed in 165.18s，含先前专项，未跳过。
- 前 12 题各两次检索共用同一批缓存，两个独立 Git/PG 重放各 96 个输出，除耗时外摘要相同 `6c96ee323a845e07ca6d027b1393718f438de153bc8430eaa9b908fd6a8c74be`。
- 独立 Node.js 22.22.2 stdio 客户端 make test-portability 初跑 1 passed in 3.75s，增加 21 条规则的跨页补读后 1 passed in 9.38s。退出 0，未跳过，实际协议 2025-11-25。对服务不可用、覆盖不完整分别使用退出码 1、2。
- evaluation.pilot.check_examples 退出 0。上游原始变更 T08 52 项、T18 2 项、T21 1 项、T27 30 项全部通过，无跳过。使用各自原始代码和当时的测试，不能计为 Cairn 解决了 85 项任务。

## 最终试点

从空白集合再次执行 python -u -m evaluation.pilot.collect，退出 0。6 批 44 段均已发布。28 个任务各两轮共 64 次实际检索，其中 60 次有向量和 BM25 双命中，另外 4 次是 T27、T28 的对照。使用和 S4 相同的固定本机模型、专属 PostgreSQL/Milvus。初次调用重放时宿主审核超时，尚未启动。重试后连续执行两次 python -u -m evaluation.pilot.run --cache，每次指定独立的输出和临时 Git/PG 存储，均退出 0。

首套观测摘要 `c4b397c1d27777339e77d1d5bfd223f55365266477fb9e5e876364e86decf737`，第二套 `f5b155a0fb6bb71bf545ec6beccf59c5b39d8c40376495e32d0c4fc68d7ba02f`。各自归档前后规则相等，独立运行的时间和版本摘要不同。从每套 rows 中仅删除 arms 下各组的 seconds，两套 digest 均为 `f262c5f60009f8e6aee9e21046e3b6f9094a38dfd88ac04adbf425e94836266d`，224 份输出零差异。原始采集结果与 GPU 排名共用，未把二次重放算为新样本。

- [试点](../docs/evaluation/pilot.md)和[兼容性](../docs/evaluation/compatibility.md)列出工作量、局限、重复与失败。A/B/C/D 分别通过 6、7、7、7 个任务的确定性清单。B 的召回率提高，精确率下降，存在硬规则预算阻塞。没有生成式编码和业务测试解决率。只上传首套去掉正文的测量数据、任务来源与复算代码。
- 最终 make verify 退出 0，Ruff、strict mypy 29 源文件、46 单元、93 契约全部通过。新增错误时序、未来材料、错误完整性、摘要变化和归档计数回归。make eval-memory-recorded 与 python -m evaluation.pilot.run --recorded --verify-origins 均退出 0。未重跑 GPU 的离线检查与首次采集分开报告。

最终独立复核 PASS。树 `462844580b3306ea7aaf92c6dd6a470bad18aa87`，二进制 diff SHA-256 `667f6f9e5b72f8ae24a5630e2801f50fa7c9ad8cfcb1cd6695b8095d38b7cc68`。独立 make verify 46+93、两种 recorded 检查、PG 专项 14 passed in 15.83s 和 Node 1 passed in 7.80s 均退出 0，无跳过。复核者独立核对 44 个索引输入、72 个任务时点文件、64 次检索、288 个父块、292 个子块映射、两次重放、28 行 CSV 和全部 15 项配对统计。用实际排名和等长模拟元数据重建 168 份结构化上下文，峰值 11999 字节，各字段吻合。未重新采集 GPU 或全量测试。采纳用词建议，将报告中的独立任务数改为不同任务数。代码提交上 CLI closure check 退出 0。用 32000 字节复读全部 5 条项目经验，完整。下一步为 S8 发行包和演示。

项目闭环使用隔离部署的真实 MCP 服务。对干净代码提交 `7c2b2dca1803bffa24f2bd1b5b53b8a66af10e0c` 执行 context_get 和 change_capture，再在新进程用 change_get 和 memory_get 核对来源及正文，退出 0。回执 `rcpt-755d346e102344aa85af8a4e5f614564`，记忆提交 `8515b57aca6df73b94825dc98ef18d7e3fa19adb`，工作区经验 `mem-bcd971a4fcea4dc3b51400e791d1677c`，UPDATED / COMMITTED，投影 READY，索引 PENDING。S7 gate PASS。
