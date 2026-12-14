# S4 · 受控证据检索

基线 `fe73fb4`，实施和独立审查的精确模型 / effort UNKNOWN。范围见[任务简报](../docs/planning/implementation-plan.md)与[ADR 0006](../docs/adr/0006-local-evidence.md)。开始前通过真实 MCP context_get 读取 S3 工作区经验，记忆提交 `bbe9df1a2ec6a4498170c50bc20133794362afbd`，INDEX_UNAVAILABLE。

实现服务侧范围、导出、独立进程、维护窗口、水位和上下文证据回填，新增 002 迁移和显式 make 目标。AtlasRAG 保持 328aaaf，未改动任何上游文件。使用独立 PG 17.8 数据库、Milvus 2.6.20、pymilvus 2.6.17、CUDA 本地 Qwen 0.6B 和 BGE v2 m3。模型 revision 分别为 `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3`、`953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`。

| 命令 | 退出 | 观察 |
|---|---|---|
| Alembic upgrade head | 0 | 临时专属库。单容器 Milvus 启动后退出，改用独立 etcd + MinIO + Milvus，通过健康检查 |
| make verify | 0 | 19 个源文件类型检查，31 单元、52 契约通过 |
| make test-integration | 0 | 先回归 40 项，44.91 s |
| pytest tests/integration/test_index.py | 0 | 随后新增 5 项，40.25 s，真实 PG 与合成 worker，覆盖发布失败、查询期间写入、改版、篡改和维护 |
| make test-atlasrag-integration | 0 | 1 条组合用例，142.23 s，真实模型与服务，0 跳过 |

真实验收先在同一集合写入另一工作区，再对当前工作区写入两个模块并保留一个候选。请求里故意带另一工作区词。Dense 和 BM25 各命中一个允许的子块，有融合与重排分数，唯一父块内容、来源和当前版本吻合。维护期间仅返回结构化规则，撤销后不再命中旧版本，扩大模块范围后依然只返回另外一个可见记录。把 Milvus 端口切换至拒绝服务的回环地址，真实同步失败且旧水位保留。查询端检测到配置与水位不匹配并降级。未跑大型语料、热更新或生产性能测试。

初审树 `9f46fd0d5cae8bd46128157971033855723bbdfc`，CHANGES_REQUIRED。检索中发生撤销且检索失败，原实现会展示旧硬约束。已让两条路径都复查代码与记忆版本，加入撤销和编辑竞态回归。make test-integration 退出 0，47 passed in 58.12s。另一处问题是短片段可能脱离因预算被省略的经验。已强制绑定整条版本，按语义排序可选分组。make verify 通过 83 项，pytest test_index.py 和 test_context.py 通过 17 项，17.95 s，包含短片段与长条件的测试，无跳过。

复验树 `2144f6cfe6b3b3c5ac216ef8e3d613950de0b6a1`。独立 make verify 83 项通过，PG 加模拟适配器 8 passed in 6.33s，真实模型集成 1 passed in 140.61s；随后发现 Part I 的分块与模式版本名不符合固定基线，CHANGES_REQUIRED。已引用上游 chunker-v7 默认值、改为 schema-v1，拒绝不同构建指纹发布和旧水位使用，增加版本漂移负例与真实指纹断言。

附加打包检查基于上述复验树。沙箱中 uv 缓存锁只读；宿主临时副本 uv build --offline --wheel 退出 0，含 worker 和两份 SQL。离线 pip 从约束解析缺 cryptography，改用锁文件 uv sync --offline --frozen --no-install-project --no-dev，再装 wheel。uv pip check 核对 31 包，仓库外版本、index --help 和 schema 命令均退出 0。最终发行复现留在 S8。

最终复核 PASS。树 `44ffc00d4c437f38390ba1b01cff9cb644438be5`，相对基线的二进制 diff SHA-256 `c632046ff85400643864b7a5f932e82f2db6a1a844c8e4c6470ce2550e0f587f`。独立验证和实施者各自 make verify 退出 0，83 项通过。独立验证上游构建指纹和旧水位拒绝，三个问题关闭。实施者在最终树重跑 test_index.py，9 passed in 7.23s，真实 test-atlasrag-integration，1 passed in 144.94s，退出 0，0 跳过。额外上游固定版本回归使用 Python -B -m pytest -p no:cacheprovider，沙箱挂起终止 143，宿主 12 个相关文件 256 passed in 22.70s，退出 0，原仓未改。自用工作区与集成测试数据隔离，不因后者成功而声称自用经验已建立索引。下一阶段 S5 全量归档及独立恢复。

项目闭环使用隔离部署的真实 MCP 服务。对干净代码提交 `e17c0d92232da427b81c527513ff9a29ff4b6519` 执行 context_get 和 change_capture，再在新进程用 change_get 和 memory_get 核对来源及正文，退出 0。回执 `rcpt-56003878f1f64e7c88114575ce5c54c7`，记忆提交 `e10e154c8a6c95722e2bb0ac27fcc52ce4220f01`，工作区经验 `mem-ef4c9f1b320e446d97d867c6f165b527`，UPDATED / COMMITTED，投影 READY，索引 PENDING。S4 gate PASS。
