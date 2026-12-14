# 安装与运行

本指南针对 Linux 或 WSL 中单机、同一受信系统账号的部署。Cairn 只提供本地 stdio 工具和管理 CLI。业务代码留在原仓库。项目规则和回执写入单独的本地 Git，PostgreSQL 承担可重建的读取投影以及需要独立备份的归档控制数据。

## 安装

准备 Git、Python 3.11、uv 和 GNU Make。在干净的源码目录执行。首次准备环境需要访问依赖源，只有缓存完整时才可加 `UV_OFFLINE=1`。安装不会更改全局客户端设置。

```sh
git clone https://github.com/Melon235/Cairn.git
cd Cairn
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
- migrate 安装当前三份幂等 SQL。repair 从独立 Git 强制重建 PG 视图。核对 committed_memory_revision 和 projected_memory_revision。缺少可选检索端时，indexed_memory_revision 为空且有 INDEX_UNAVAILABLE，不影响已就绪的结构化读取。
- 多个工作区会共享项目主线和回执键空间。主线审批后出现 REBASE_REQUIRED 时，先核实旧覆盖和新规则，再显式执行 `cairn rebase --expected-revision "$REV" --code-commit "$CODE"`。这里 REV 是当前记忆提交，CODE 是完整业务 HEAD，命令只推进记忆工作区的基线。同一记录发生冲突或祖先不可解析时，保留原库，在兼容代码上人工复核。

[命令与 MCP](interface.md)有一次完整的提交、审批和回执核对示例。[绑定与状态模型](adr/0003-contracts.md)解释代码指纹与来源的区别。

## 接入客户端

在启动客户端的受信环境提供 CAIRN_CONFIG 和 CAIRN_DSN。将[配置示例](../examples/mcp.toml)中的 command 改成当前安装的绝对路径，手动合入所选客户端的配置。不要覆盖其他服务。客户端启动 `cairn serve --transport stdio`，标准输入和输出只承载协议。直接在终端启动后等待消息是正常行为。

可按需把 [skills](../skills) 下三个目录放进目标项目的 .agents/skills，按项目规则合入[短指引](../examples/AGENTS-bridge.md)。技能只描述读取、提交、归档的调用时机。是否实际触发取决于宿主。清单发现、实际协议往返、结构化事件选择的证据见[兼容性记录](evaluation/compatibility.md)。脚本不替用户安装全局技能或启动额外对话。

只在确有需要时把额外变量名加入宿主的 env_vars。配置项属于进程，修改后需要重启该服务实例。

| 可选设置 | 行为 |
|---|---|
| CAIRN_ALLOW_ARCHIVE_REQUEST=1 | 允许客户端排队完整快照，实际处理仍由独立 tick 完成 |
| CAIRN_RELATIONS=1 | 开启限定关系查询与一跳导航，最多八个邻居。关系完整性检查始终执行 |
| CAIRN_WIKI=1 | 先运行 `cairn wiki build`。仅在版本、来源与文件匹配时提供导航，过期后重建 |
| CAIRN_ARCHIVE_DAYS、CAIRN_ARCHIVE_CLOSURES、CAIRN_ARCHIVE_TIMEZONE | 默认依次为 7、30、UTC。用同一组策略启动服务、管理命令与调度。天数按完整 24 小时计 |

## 可选本机混检

基础部署可以跳过本节。混检另需固定版本的 [AtlasRAG](https://github.com/Melon235/AtlasRAG/tree/328aaafae4c7c4b0afb0b60271bdd6957a2d5481)、独立 Python、支持原生 BM25 的专属 Milvus、独立的 AtlasRAG 数据库和 CUDA。不要指向现有问答部署。先在另一个目录准备专用检出及模型依赖。

```sh
export CAIRN_ATLAS_ROOT="$HOME/projects/atlasrag-for-cairn"
git clone https://github.com/Melon235/AtlasRAG.git "$CAIRN_ATLAS_ROOT"
git -C "$CAIRN_ATLAS_ROOT" switch --detach 328aaafae4c7c4b0afb0b60271bdd6957a2d5481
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

宿主进程需要传递全部五个 CAIRN_ATLAS_* 与 CAIRN_MILVUS_* 变量，使用自定义缓存时还需 HF_HOME。预留足够工具超时，示例中的 60 秒面向基础部署。适配器的独立进程上限为检索 180 秒、构建 900 秒。内置推理只使用本机固定模型，无 Web 回退。维护、版本落后或依赖异常时检查 degradation_reasons。水位相同不能证明此刻服务可用。完整同步生成新的私有导出和索引批次，旧文件和向量需另行核算容量。见[适配器约定](adr/0006-local-evidence.md)。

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
cairn --config "$NEW_CONFIG" status
printf '%s\n' '{"mandatory_only":true}' | cairn --config "$NEW_CONFIG" query -
```

核对 RESTORED、cutoff_memory_revision、record_sets、golden_queries 和回执。必要时取完后续页。恢复不会自动切换服务，先用新配置检查规则、来源和代码祖先，再由管理员显式切换。旧游标失效，语义索引要重建，Wiki 也要重新生成。目标目录成功发布而数据库提交失败时，先保留两个根和原归档，核对新 Git 后显式绑定并 repair，或另选空根重试。详细上限和故障处理见[全量归档约定](adr/0007-full-archive.md)。
