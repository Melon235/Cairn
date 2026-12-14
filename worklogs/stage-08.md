# S8 · 可安装包、运行指南与交付验收

基线 `8fac046e96beb7682ea1a79634db93b9e75db0dc`。按[任务简报](../docs/planning/implementation-plan.md)完成。实施和独立复核由不同会话承担，精确模型与 effort UNKNOWN。开始前真实 MCP context_get 读取 `8515b57aca6df73b94825dc98ef18d7e3fa19adb`。6000 字节下四条经验可读，一条省略，无硬规则。改用 32000 字节补齐五条，INDEX_UNAVAILABLE。自用绑定与试验部署分离。

## 交付

- README、[操作](../docs/operations.md)、[接口](../docs/interface.md)、[演示](../docs/demo.md)、[版本验收](../docs/acceptance.md)及脱敏[事件](../docs/evidence/demo.jsonl)。
- Makefile、pyproject.toml、MANIFEST.in、scripts/check_clean_install.py 与 demo_postgres.sh。服务端仅在 src/cairn/cli.py 补充已有命令的帮助，无新增生产权限或迁移。
- examples/import_demo 的真实 SQLite 写入、超时重试、脚本化提案与审批，跨进程 MCP 与恢复核对。tests/contract/test_release.py 检查文档、证据和运行条件，tests/integration/atlas_case.py 增加中文多父块验证。

## 增量验证

| 命令或路径 | 退出 | 结果与修正 |
|---|---|---|
| Python check_ledger.py、check_retries.py | 0 | 各两个用例，覆盖重复、冲突、提交后丢响应与重试次数 |
| python -I examples/import_demo/run.py --keep | 1 / 0 | 初次核对固定规则时没有显式填充来源中的 symbol=null 等默认字段，字典相等断言失败。补齐完整数据后复验，规则和来源、候选、回执与空根恢复通过 |
| Ruff format --check | 1 / 0 | 示例异常处理修改后有一处格式问题，格式化复验通过 |
| uv lock --offline --check、uv build --offline | 0 | 44 个锁定包，生成 0.1.0 sdist 和 wheel。无外部包发布 |
| UV_OFFLINE=1 make test-clean-install | 0 | 新临时环境，不使用开发依赖或可编辑安装。31 包一致，18 个帮助入口和 14 份 Schema，包内示例完整运行。中断的归档子进程退出 73 符合设计 |
| git archive 候选树 `bc7ee4ac367add7dd97df5c8708ee21dab8b2802`，uv sync --frozen 后 make verify-release | 0 | Ruff、strict mypy 29 源文件，46 单元、93 契约、111 PG 集成 142.60 秒、独立 Node 1 项 7.51 秒、两项真实 GPU 206.81 秒。另有离线试点、隔离 Codex CLI 清单与干净安装，零跳过 |
| make demo-docker | 0 | 首次演示通过。另跑事件契约时 1 failed、2 passed、1 deselected，发现 F3 输出遗漏 effect。改为直接输出回执和待审状态，并附归档提案数。重新实跑 Docker，退出 0，测试 3 passed、1 deselected。两次前后 PG 容器清单一致 |
| 操作和接口指南中的 shell 片段 | 0 | 全新临时业务仓与配置，实际运行绑定、迁移、修复、读取、生成请求、提交、查收、审批、归档、验证和空根绑定。记忆截止点 `62a000a5b9db38c1b96b8bd57a6cb0d6da500d82`，恢复前后规则全量查询相同 |
| AtlasRAG 干净副本 uv sync --offline --frozen --no-dev --group indexing-embedding、uv pip check、Alembic 迁移 | 0 | 102 个包兼容。固定提交单独检出，迁移到新建的专用测试库，使用独立 Milvus 集合。未改上游源文件 |
| 安装版 cairn index sync、status、context | 0 / 探针 1 / 0 | 手册恢复库的中文规则同步成功。首个读回断言只允许一个父块，实际返回三块。改为逐个核对正文、条件和例外。单规则单版本，三个不同父块，Dense 3、BM25 2，RERANKER，完整覆盖、5648 字节，无降级。新增真实 CLI 多父块 pytest，1 passed in 57.80s，退出 0 |

测试均使用本机专属服务与预置模型。--keep 仅用于私有临时演示根。没有使用收费模型、向公共包索引发布、安装用户定时器或修改用户客户端配置。生产数据、外部灾备和自主编程解决率的限制见[验收边界](../docs/acceptance.md#保留的边界)。

## 最终树与独立复核

基线至审核树 `1e97ca9417cf67cc57e44ef2f3db0ab968d883bb` 的二进制 diff SHA-256 为 `4d17bdbf5e0593a8963d58ed1e1472fb2615b709ebcdeb4d866603dec761dfde`。22 个文件，1459 行新增，31 行删除。代码提交 `f5faf76242cb3ec8851044d49f3536aaa0d70ea5` 与该树一致。

- 实施者在该树的空白导出目录中，重新执行离线 uv sync --frozen 与 make verify-release。退出 0，0 跳过。Ruff 112 个文件，strict mypy 29 个源文件，46 单元、97 契约、111 PG 集成 149.21 秒、1 Node 移植 8.83 秒、3 真实 AtlasRAG 用例 304.57 秒，共 258 个 pytest 用例。使用新建的独立上游环境、真实 CUDA 模型、PG 和 Milvus。另有离线试点复算、Codex 清单发现、wheel 安装与演示。解包 sdist 后另跑 make verify 与 make eval-memory-recorded 也均退出 0。
- 发布前检查覆盖 38 份 Markdown 和 136 个本地链接。22 个变更文件人工检查及扫描中只有 Docker 脚本 URI 内的环境变量插值触发通用特征，值在本机每次随机生成，文件未含凭据。
- 独立复核 PASS。复核者在 Git 树和解包的源码包分别执行 make verify、make eval-memory-recorded，均退出 0，无跳过。离线 make package 首次因沙箱缓存只读退出 2，宿主重试退出 0。独立 test-clean-install 使用新环境和专用 PG，31 个包、18 个帮助页、14 份 Schema。另行遍历全部 26 个帮助入口，均退出 0。
- 独立真实演示在 `a68872b4334313940513da5869532e670af7bde7` 中断并按截止点重试成功，验证 3 回执、2 提案、1 关系和 5 来源，不包含第四份回执。另从 sdist 用 --keep 运行并按指南复验 5 条命令。公开事件与 Docker 运行逐字节一致。复核者没有独立重复 GPU、Docker、Codex 发现或整套 PG。没有遗留阻塞项。采纳两项文档建议，首页说明审批和恢复的管理边界，初始矩阵补齐三个发行验收目标。
- 代码提交上的自用工作区新归档 `arc-cd456e9262a9c700b09d451c2e12e8dd636901b2be527111d95c25a5b45ae0a9` 通过 create、verify。仅将本部署四张归档控制表的数据导入新的专用空库，使用原登记文件与空目标恢复。恢复的 64 个可达 Git 对象、15 个截止点文件、6 份回执与 6 条来源通过校验，快照 SHA-256 `d9c9b6c6433b6b82723b19b39938c454b40b9a464b4de487ce9953884087a156`。较早 S4 截止点的两份回执另在空库验证。此操作是在同一信任域内验证备份边界，不提供外来包导入。另做私有验收资料留存，初次查找新版目录标识失败，识别 S3 旧格式后按原文件复核成功。私有资料不随源码发布。
- 下方回执中的 PENDING 是写回时的索引状态。随后在独立临时部署对 6 条项目经验执行 `cairn wiki build` 和 `cairn index sync`。`cairn closure check` 返回 COMMITTED、投影 READY、索引 READY。启用 Wiki，以 32000 字节预算读取，获得 STRUCTURED+HYBRID，6 条经验、6 条导航、5 个经重排的证据块，覆盖完整，零省略，无降级。三项命令和读回断言均退出 0。此项为临时验收，使用方需在自己的部署中准备服务并同步。

项目闭环使用隔离部署的真实 MCP 服务。对干净代码提交 `f5faf76242cb3ec8851044d49f3536aaa0d70ea5` 执行 context_get 和 change_capture，再在新进程用 change_get 和 memory_get 核对来源及正文，退出 0。回执 `rcpt-01541e36e8d34d28b8bf95692d571408`，记忆提交 `4f2503e0311e9867fa3da3273c0a5e4d877c2f34`，工作区经验 `mem-099d57f842774a9088164f042cd5c01f`，UPDATED / COMMITTED，投影 READY，索引 PENDING。S8 gate PASS。
