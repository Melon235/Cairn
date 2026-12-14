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
