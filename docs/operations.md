# 安装与运行

本指南针对 Linux 或 WSL 中单机、同一受信系统账号的部署。Cairn 只提供本地 stdio 工具和管理 CLI。业务代码留在原仓库。项目规则和回执写入单独的本地 Git，PostgreSQL 承担可重建的读取投影以及需要独立备份的归档控制数据。

## 安装

准备 Git、Python 3.11、uv 和 GNU Make。本轮提交仅存在于本地专用分支。已有对应的干净副本可从 `uv sync` 开始。否则从本地仓库克隆到新目录，或指定带相同分支的已验证 bundle 作为克隆来源。首次准备环境需要访问依赖源，只有缓存完整时才可加 `UV_OFFLINE=1`。安装不会更改全局客户端设置。

```sh
INSTALL_ROOT="$(mktemp -d)"
git clone --no-local --single-branch --branch codex/cairn-g2-g5 "$HOME/projects/Cairn" "$INSTALL_ROOT/Cairn"
cd "$INSTALL_ROOT/Cairn"
git rev-parse HEAD
uv sync --frozen
export PATH="$PWD/.venv/bin:$PATH"
cairn --version
cairn --help
make verify
```

开发环境包含静态检查和测试工具。独立安装时，下面的步骤用锁文件装运行依赖，再装由本地源码构建的 wheel。每次使用新的环境目录。源码包同时携带指南、演示、三个技能、评测、测试和锁文件，wheel 仅提供服务、CLI 和 SQL 迁移。

```sh
make package
RUNTIME="$(mktemp -d)"
UV_PROJECT_ENVIRONMENT="$RUNTIME/env" uv sync --frozen --no-dev --no-install-project
uv pip install --python "$RUNTIME/env/bin/python" --no-deps dist/cairn_project_memory-0.1.0-py3-none-any.whl
uv pip check --python "$RUNTIME/env/bin/python"
"$RUNTIME/env/bin/cairn" schema
```

这里的临时目录仅供验收使用。长期部署可把 RUNTIME 指向持久且私有的新目录，使用其中 cairn 命令的绝对路径。不要依赖其他虚拟环境中的可编辑安装。发行包在本地生成，未发布到 PyPI。

## 准备测试库

只体验演示时，可选以下任一方式。

1. 有本机 Docker 的 Unix socket 时，先准备 postgres:17.8-alpine 镜像，执行 `make demo-docker`。[脚本](../scripts/demo_postgres.sh)在 127.0.0.1 的随机端口启动独立数据库，使用随机临时凭据和内存数据目录。它不会自动拉取镜像。正常退出或捕获中断时只停止自己启动的容器。强制终止主机或脚本可能需要手动核对容器状态。
2. 已有本机 PostgreSQL 时，准备一个空的专用测试库，角色需能创建 schema 和表。通过受信环境设置 CAIRN_DSN。若当前 OS 账号已经能用本地 socket 创建并访问数据库，可用下列命令。名称已存在时改用新的空库。

```sh
createdb cairn_sandbox
export CAIRN_DSN=postgresql:///cairn_sandbox
make demo
make test-clean-install
```

不要把凭据写进仓库、示例配置、命令参数或公开日志。密码认证可用本机的受保护连接配置，或将完整 libpq 连接信息注入服务进程环境。测试和评测会写入数据库，不触碰生产库。独立测试库中的临时存储 ID 和归档作业不会自动清除。

## 绑定业务项目

另备持久的专用 PostgreSQL 库并在受信环境设置 CAIRN_DSN。以下假设业务仓在 `$HOME/projects/shop`，已有一次提交，且项目 ID 为 shop。实际使用时换成自己的根目录和名称。项目与工作区 ID 以英文字母或数字开头，后续可含连字符和下划线，最多 96 字符。

```sh
umask 077
REPO="$HOME/projects/shop"
STORE="$HOME/.local/share/cairn"
export CAIRN_CONFIG="$HOME/.config/cairn/shop-dev.json"
cairn project bind --project shop --workspace dev --repo "$REPO" --home "$STORE"
cairn migrate
cairn repair
cairn status
```

- 新注册文件必须不存在，默认位置是 ~/.config/cairn/binding.json。--config 放在子命令之前。绑定文件仅所有者可读写，不能置于业务仓。数据根也应与业务仓分开，路径避免符号链接和上级跳转。
- 首次绑定写入 `.cairn/project.yaml`，只含公开项目标识和策略版本。遇到已有不一致标识会停止。服务不代为暂存或提交业务改动。分支名没有授权意义。另一个 worktree 可用同一个项目和数据根，配新的工作区 ID 与配置文件。
- migrate 安装 001–004 四份幂等 SQL。repair 从独立 Git 强制重建 PG 视图。核对 committed_memory_revision 和 projected_memory_revision。缺少可选检索端时，indexed_memory_revision 为空且有 INDEX_UNAVAILABLE，不影响已就绪的结构化读取。
- 多个工作区会共享项目主线和回执键空间。主线审批后出现 REBASE_REQUIRED 时，先核实旧覆盖和新规则，再显式执行 `cairn rebase --expected-revision "$REV" --code-commit "$CODE"`。这里 REV 是当前记忆提交，CODE 是完整业务 HEAD，命令只推进记忆工作区的基线。同一记录发生冲突或祖先不可解析时，保留原库，在兼容代码上人工复核。

[命令与 MCP](interface.md)有一次完整的提交、审批和回执核对示例。[绑定与状态模型](adr/0003-contracts.md)解释代码指纹与来源的区别。

### 从 003 升级

停写后用旧版生成并复验归档，备份绑定、数据根和独立 PostgreSQL 控制库。切换到新版并依次运行 `cairn migrate`、`cairn repair` 和 `cairn status`。迁移结果应为 4，投影和 Git 提交应一致。004 只新增可重建的 wiki_pages 表，旧回执和旧导航保持原状。升级前没有正文的工作区仍为空。漏迁移会导致 MEMORY_NOT_READY。

新正文使用工作区路径 `channels/workspaces/<workspace_id>/wiki/<page_id>.json`。含页面的归档在清单中标识 source_schema 2，覆盖历史正文、待审稿与来源。旧版程序不识别新增路径。若要回退，停写并保留新数据根和数据库，使用升级前备份及匹配的旧程序、绑定路径和控制库在隔离环境恢复。回退副本不含升级后的写入，不要在活动源上重置 Git 或让两版共同写入。

可用 `make test-upgrade` 在隔离环境演练。保留本仓完整历史、当前本机混检配置及可写的测试库与集合。另提供 `CAIRN_TEST_MIGRATION_DSN` 指向未初始化的专用控制库、`CAIRN_TEST_ATLAS_ORIGINAL_ROOT` 指向干净的 AtlasRAG 328aaafa 源码。命令用旧版发布一个真实索引，执行迁移和投影修复，核对原回执、原索引父块及两种归档。普通部署升级无需运行该演练。

## 接入客户端

在启动客户端的受信环境提供 CAIRN_CONFIG 和 CAIRN_DSN。将[配置示例](../examples/mcp.toml)中的 command 改成当前安装的绝对路径，手动合入所选客户端的配置。不要覆盖其他服务。客户端启动 `cairn serve --transport stdio`，标准输入和输出只承载协议。直接在终端启动后等待消息是正常行为。

可按需把 [skills](../skills) 下三个目录放进目标项目的 .agents/skills，按项目规则合入[短指引](../examples/AGENTS-bridge.md)。技能只描述读取、提交、归档的调用时机。是否实际触发取决于宿主。清单发现、实际协议往返、结构化事件选择的证据见[兼容性记录](evaluation/compatibility.md)。脚本不替用户安装全局技能或启动额外对话。

只在确有需要时把额外变量名加入宿主的 env_vars。配置项属于进程，修改后需要重启该服务实例。

| 可选设置 | 行为 |
|---|---|
| CAIRN_ALLOW_ARCHIVE_REQUEST=1 | 允许客户端排队完整快照，实际处理仍由独立 tick 完成 |
| CAIRN_RELATIONS=1 | 开启限定关系查询与一跳导航，最多八个邻居。关系完整性检查始终执行 |
| CAIRN_WIKI=1 | 先运行 `cairn wiki build`。仅在版本、来源与文件匹配时提供导航，过期后重建。独立的 `wiki_get` 正文读取无需此开关 |
| CAIRN_ARCHIVE_DAYS、CAIRN_ARCHIVE_CLOSURES、CAIRN_ARCHIVE_TIMEZONE | 默认依次为 7、30、UTC。用同一组策略启动服务、管理命令与调度。天数按完整 24 小时计 |

## 可选本机混检

基础部署可以跳过本节。混检另需本地分支 codex/cairn-g2-rerank 上固定版本的 AtlasRAG、独立 Python、支持原生 BM25 的专属 Milvus、独立的 AtlasRAG 数据库和 CUDA。不要指向现有问答部署。先在另一个目录准备专用检出及模型依赖。

```sh
export CAIRN_ATLAS_ROOT="$HOME/projects/atlasrag-for-cairn"
git clone --no-local -b codex/cairn-g2-rerank "$HOME/projects/AtlasRAG" "$CAIRN_ATLAS_ROOT"
git -C "$CAIRN_ATLAS_ROOT" switch --detach 4ab49bd38b2c30f9d25e9f8c9b3dea4eb396f3e4
(
  cd "$CAIRN_ATLAS_ROOT"
  uv sync --frozen --no-dev --group indexing-embedding
)
export CAIRN_ATLAS_PYTHON="$CAIRN_ATLAS_ROOT/.venv/bin/python"
```

CAIRN_ATLAS_DSN 必须是该专用库的 postgresql URI，指定用户、127.0.0.1 和 cairn_atlas_ 前缀的数据库名，无额外查询参数。CAIRN_MILVUS_URI 仅允许 http://127.0.0.1 加端口，CAIRN_MILVUS_COLLECTION 为 cairn_ 前缀的小写标识。预先把[指定版本的两个模型](acceptance.md#实测环境)放在上游识别的本地缓存中。先完成 Atlas 库迁移，再在已绑定的 Cairn 环境执行同步。以下假设已注入上述三项值。

```sh
(
  cd "$CAIRN_ATLAS_ROOT"
  ATLASRAG_POSTGRES_DSN="$CAIRN_ATLAS_DSN" "$CAIRN_ATLAS_PYTHON" -m alembic upgrade head
)
cairn index sync
cairn status
```

宿主进程需要传递全部五个 CAIRN_ATLAS_* 与 CAIRN_MILVUS_* 变量，使用自定义缓存时还需 HF_HOME。预留足够工具超时，示例中的 60 秒面向基础部署。适配器的独立进程上限为检索 180 秒、构建 900 秒。默认推理只使用本机固定模型，无 Web 回退。维护、版本落后或依赖异常时检查 degradation_reasons。水位相同不能证明此刻服务可用。完整同步生成新的私有导出和索引批次，旧文件和向量需另行核算容量。同步内容包括当前有效的原始记忆与已发布 Wiki 章节，见[双类型检索约定](adr/0012-wiki-evidence.md)。

### 增量同步与全量恢复

`cairn index sync` 默认以当前工作区的上一次成功发布为基础。命令输出的 `documents` 是当前文档总数，`built_documents` 是这次新建的数量，`reused_documents` 是本次复核后保留的数量。首次同步、后端或构建管线切换时会重新构建。没有索引内容变化时，保留批次 ID，更新记忆水位，不创建导出目录。每次仍会检查当前来源并核验索引，耗时会随文档量增加。

记忆以 ID 和记录版本匹配。章节以页面 ID、章节 ID 和导出内容的精确摘要匹配。编辑一节时，未变章节能复用原文档。改变页标题可能影响该页所有章节。切换到新页面版本时，范围、来源和审批状态以当前记录为准。新映射可能仍引用早期批次的物理文档。不要仅根据目录日期或批次 ID 清理旧索引。

服务在专用库和向量集合中复核每份文档与对应行的非向量字段，核对通过后原子发布完整映射。核验失败保留原水位。复核不逐值检查稠密向量。发现索引异常时先排查依赖与源数据，再在维护窗口执行 `cairn index sync --full` 强制重建。它跳过旧映射，仍执行来源、版本、导出、索引和发布校验。恢复归档后首次同步也不复用原部署的物理文档。旧程序无法读取带复用位置的映射，回退前请参考[增量发布约定](adr/0013-incremental-publication.md)。

### 同一 MCP 会话的重复查询

stdio 服务收到第一条有效的语义检索请求时才启动专属 AtlasRAG 进程。一个进程最多处理 16 次请求，空闲 60 秒、运行环境改变或宿主关闭时回收。CLI 查询和索引构建仍使用单次进程。在宿主启动环境设置 `CAIRN_ATLAS_WORKER_REUSE=0` 可关闭复用。设置 `CAIRN_ATLAS_TIMINGS=1` 可在上下文中获得 `retrieval_timings`，默认省略。诊断信息也计入字节预算。

每次请求都会核实依赖版本、代码快照、发布清单、候选范围及授权。请求各自取得 GPU 锁，新建数据库连接和专用通信通道，用完释放模型权重。进程复用保留了已导入的库和运行时初始化状态。没有跨请求的检索答案缓存。并发占用或进程失败时，本次保留结构化结果并标明索引不可用，服务不会自动重放已发送的请求。

在专用空测试环境运行 `.venv/bin/python -m evaluation.maintenance` 可测同一会话下的新建、重复查询、无变化同步、修改一节及读回。它使用本机 BGE，拒绝带 `CAIRN_RERANK_ENV` 运行。用后应按测试环境的留存要求处置索引。

成功重排的前缀会按记忆版本和页面版本轮选父证据，优先展示不同来源。检索语义版本变为 `local-v2-source-rounds`，沿用已核验的构建索引。RRF 降级仍按融合顺序返回。参见[选择与验证边界](adr/0015-source-selection-and-checks.md)。

### 可选的 LLM 重排

本轮上游提交仅在本地。把[安全关闭的模板](../examples/rerank.env.example)复制到仓库外新的私有文件。目录 0700、文件 0600，归服务账号所有，禁止链接和 shell 展开。不要覆盖已有配置。用本机隐藏输入工具填写 Key。也可在明确授权复用时保留空 API_KEY，增加 CAIRN_RERANK_KEY_FILE 指向另一个同端点、同权限的完整私有配置绝对路径，只取其 Key。

获得具体出站与费用授权后填写 DATA_SCOPE（精确 project/workspace，以逗号分隔，不支持通配符）、MAX_REQUESTS、MAX_COST_USD 与 ALLOW_REMOTE。只有值为 1 且满足全部限制才允许发送。超时为 1–60 秒，HTTP 总尝试数为 1 或 2。核对[重排契约与计价假设](adr/0011-bounded-ranking.md)。CLI 和 MCP 需由各自的受信启动环境显式传入 CAIRN_RERANK_ENV 绝对路径，重启相应进程。参见[独立 MCP 示例](../examples/mcp-rerank.toml)。无需改动现有开发客户端路由。

移除 CAIRN_RERANK_ENV 并重启可回到 BGE。保留路径并关闭授权可检验纯 RRF 降级。普通 make 回归不继承该路径。仅在独立验收环境获准外发合成 shop/dev 数据时使用 `make test-rerank-live` 和 `make test-wiki-atlas-live`。切勿把命令放入自动回归。

另一个显式付费目标 `make test-session-rerank-live` 在同一进程运行两次不同范围的合成查询，验证规则副本折叠、候选隔离和改源后不再发出请求。此目标最多四次 HTTP 尝试，需事先取得相应授权。对本项目真实代码的 `make test-lesson-atlas` 仅用离线模型，在独立恢复后验证重新构建和读回。

## 归档和恢复

默认每满 7 天或累积 30 次不同功能闭环到期，任一满足即可。有理由的 no-op 也计数，幂等重试只计一次。需要独立调度时，用管理员选择的系统调度器在服务启动时及每小时调用一次 `cairn maintenance tick --due-only`。使用绝对命令路径和同一私有配置，每次只处理一个请求或到期检查。项目未代为启用常驻服务或定时器。检查 NOT_DUE、busy、作业状态与错误，不以命令返回成功推断包已发布。

```sh
cairn archive status
cairn maintenance tick --due-only
# 或按新的稳定键手工创建一个里程碑快照
cairn archive create --project shop --key milestone_1
```

从返回值取得 arc- 开头的 archive_id 赋给 ID。仅把 PUBLISHED 且 verified=true 的作业作为已登记成品。中断后用原 ID 重试，不能用当前最新提交代替原截止点。必要时先排除空间不足或连接问题。归档不自动删除历史，也不改变规则效力。

```sh
cairn archive status "$ID"
# 仅中断或失败时
cairn archive retry "$ID"
cairn archive verify "$ID"
```

**请一起备份**受信配置文件、记忆数据根、完整归档目录和 PostgreSQL 控制数据。PG 中 archive_jobs、archive_requests、archive_events 和 archive_catalog 不能仅靠 repair 重建。原部署按数据根路径和项目识别登记成品。仅支持在此信任域内通过原绑定和登记 ID 校验及恢复。散列用于检查完整性，无跨组织签名。外部业务仓、完整外部文档、凭据和模型另行备份。

从原绑定发起恢复，选择新根，父目录要已存在。禁止嵌套在现有业务仓、活动数据根或 Git 工作树中。目标不存在或为空均可。下面的例子复用相同路径的兼容业务仓并创建独立的恢复配置。不要覆盖原配置。

```sh
NEW_HOME="$HOME/.local/share/cairn-recovered"
NEW_CONFIG="$HOME/.config/cairn/shop-restored.json"
cairn archive restore "$ID" --target "$NEW_HOME"
cairn --config "$NEW_CONFIG" project bind --project shop --workspace dev --repo "$REPO" --home "$NEW_HOME"
# 若要在另一专用控制库激活，先在这个终端切换 CAIRN_DSN，再运行以下命令。
cairn --config "$NEW_CONFIG" migrate
cairn --config "$NEW_CONFIG" repair
cairn --config "$NEW_CONFIG" status
printf '%s\n' '{"mandatory_only":true}' | cairn --config "$NEW_CONFIG" query -
```

新库能重建投影，但不继承原根的发布登记。核对 `archive status`，根据恢复后实际需要安排下一次归档。先前登记仍需由原绑定和原控制库验证。演练不安装系统定时器。

核对 RESTORED、cutoff_memory_revision、record_sets、golden_queries 和回执。含 Wiki 正文时还要核对 wiki_pages 页数，并在重新绑定后用 `cairn wiki get PAGE_ID` 比对正文与来源。恢复不会自动切换服务，先用新配置检查规则、来源和代码祖先，再由管理员显式切换。旧游标失效，语义索引与可选导航需重建。版本化正文直接从归档恢复。目标目录成功发布而数据库提交失败时，先保留两个根和原归档，核对新 Git 后显式绑定并 repair，或另选空根重试。详细上限和故障处理见[全量归档约定](adr/0007-full-archive.md)。

### 在恢复副本上验证导航与混检

启用 `CAIRN_WIKI=1` 时还需为当前代码快照生成导航。仅重建向量索引时，即使能按版本取回整页、混检也有命中，`context` 仍可能报告 `WIKI_UNAVAILABLE`。如要验证两项能力，先确认控制库和绑定都属于恢复副本，并按[本机混检配置](#可选本机混检)准备另一个已迁移的空 AtlasRAG 库与新集合。不要复用原部署的写入目标。

```sh
cairn --config "$NEW_CONFIG" wiki build
cairn --config "$NEW_CONFIG" index sync --full
cairn --config "$NEW_CONFIG" status
```

核对导航返回的代码指纹、记忆版本与记录数，确认同步新建了预期文档。用恢复后的代码快照重发相同查询，检查 `retrieval_mode`、`degradation_reasons` 和证据顺序，并按原版本读回记录、页面和回执。需要验证重排时，另查 `ordering` 与实际分值。只使用结构化记忆和版本化 Wiki 正文的部署可省略以上两项重建。
