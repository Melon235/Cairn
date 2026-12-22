# 复核本地 dsh 诊断

## 只读复核已交付结果

Cairn 根目录，Python 3.11。只读本仓库的脱敏计量、固定清单和结果，离线重新计算分子、分母和字节。`initial-22025.json` 保留开发中第一版混合检索出现偏差时的可见名单，独立核对分数，不混入最终汇总。此步骤不会重做检索。

```sh
V="$PWD/evaluation/development/dsh_local"
python3 -IB "$V/check.py"
.venv/bin/python -IB -m pytest -q "$V/test_boundary.py"
```

## 重新进行本地验证

需要完整的本地 Git 历史含 `02cddac`、已安装的 `@deepseek-ai/dsh 0.2.2-rc.1`、Node 22、缓存的 Python 依赖和 [本机检索环境](../../../docs/operations.md)。使用隔离的临时服务和本机缓存，保留现有部署。以下步骤不需要开发或模型凭据。运行期间不要启用 shell 追踪。专用库连接由宿主在进程内提供，不能写入仓库或命令行。

```sh
set -eu
umask 077
export C="$PWD"
export V="$C/evaluation/development/dsh_local"
export B="$C/evaluation/development/dsh_memory"
export G="$C/evaluation/development/dsh_pr"
export UV_OFFLINE=1 UV_PYTHON_DOWNLOADS=never HF_HUB_OFFLINE=1
export HF_HUB_DISABLE_TELEMETRY=1 TRANSFORMERS_OFFLINE=1 PYTHONDONTWRITEBYTECODE=1
unset CAIRN_RERANK_ENV DEEPSEEK_API_KEY
mkdir -p "$C/.runtime"
export W="$(mktemp -d "$C/.runtime/dsh-memory-local-XXXXXXXX")"
mkdir "$W/empty" "$W/proof"
```

用 `R` 指定本机只读的公开 Django Git 镜像，须包含[已冻结的两题祖先](../dsh_memory/frozen.json)。`CAIRN_DSH_TEST_BIN` 指向受信任的本机 dsh 可执行入口。`bases.py` 创建只含两题起点及各自 2,048 个可达提交的独立对象库。它检查目标提交不在对象库中。`pg.py` 只管理本次 `W` 对应的临时 PostgreSQL。`seed.py` 收集 1,800 个历史提交并核对重复导入。`fixture.py capture` 复用两题原来的已审阅材料。不要运行旧的对照、作答或判分脚本。

```sh
python3 -IB "$G/bases.py" 2
python3 -IB "$G/pg.py" up
.venv/bin/python -IB "$G/seed.py" 22025 22040
.venv/bin/python -IB "$B/fixture.py" capture
```

在独立 AtlasRAG 副本检出 `4ab49bd38b2c30f9d25e9f8c9b3dea4eb396f3e4`，用 `uv sync --offline --frozen --no-dev --group indexing-embedding` 安装本地缓存。准备专用 Milvus、PostgreSQL 和 GPU。每题指定不同的 `CAIRN_ATLAS_DSN` 和 `CAIRN_MILVUS_COLLECTION` 并对空的专用 Atlas 库执行 Alembic 迁移。另需提供 `CAIRN_ATLAS_ROOT`、`CAIRN_ATLAS_PYTHON`、`CAIRN_MILVUS_URI` 和 `HF_HOME`。本次使用独立 Milvus 2.6.20 实例，单集合 flush 速率设为 4。默认速率下批量同步可能需要数小时。不要在现有服务上改限速。

下面命令在根目录按题执行，将 `Q` 依次设为 `22025`、`22040`。切换题号时同时切换专用 Atlas 库和集合。每次同步需从新库开始，重用同题已有文档时构建数会变化。输出目录应为空或只含此前另一题的结果。

```sh
.venv/bin/python -IB - <<'PY'
import json, os, subprocess, sys
from pathlib import Path
w, v, q = Path(os.environ["W"]), Path(os.environ["V"]), os.environ["Q"]
assert q in ("22025", "22040")
case = w / "cases" / q
pg = json.loads((w / "pg.json").read_bytes())["pg"]
assert "@127.0.0.1:" in pg
env = dict(os.environ, CAIRN_DSN=pg + "dsh_source_" + q,
           CAIRN_CONFIG=str(case / "private/config.json"))
for action in ("index", "original", "lexical", "preflight", "atlas-required"):
    if action == "index":
        argv = [Path(sys.executable).with_name("cairn"), "index", "sync"]
        name = f"index-{q}.json"
    else:
        argv = [sys.executable, "-IB", v / "probe.py", w / "cases", q, action]
        name = f"actual-{q}-{action}.json"
    with (w / "proof" / name).open("xb") as f:
        subprocess.run(argv, cwd=case / "base", env=env, stdout=f, check=True)
PY
```

`preflight` 调用真实读取器，其他三个配置走本地 dsh。宿主对每个题面只接收一次首包请求，并只允许按版本补读已送达地址。dsh 端只使用临时 profile、私有 Unix socket 和绑定到 `127.0.0.1` 的固定响应端点，收不到 Cairn 和 Atlas 连接参数。首包进入请求后，脚本依次补读存在的 W1、E1 和 D1 首段。核对 W1 正文、来源、版本、断言行和跟踪事件。旧版只收首包。脚本不编辑 Django，不运行其代码。

若要核对第二题额外的 [字段字节表](size-22040.json)，可在同一临时项目根下用 `cairn dsh-recall --host-json --retrieval MODE`，分别取 `lexical` 和 `atlas-required`。在标准输入提交 `{"task":"完整冻结题面","max_bytes":3800,"details":true,"check_root":"tests"}`，用冻结文件的 `tasks["22040"]["task"]` 替换示意题面。对 `display` 的每个字段值按 `json.dumps(value, ensure_ascii=False, separators=(",", ":"))` 的 UTF-8 长度计数。`facts` 只计可见 `evidence` 中每段 `text` 的 UTF-8 字节和 `splitlines()` 行数，包含经验。完整原文只在本机内存中处理。

## 合成验证及归档

在独立合成项目环境提供专用 `CAIRN_DSN`。向量目标另用第三套专用 Atlas 库和集合。恢复目标各需一个不同且空白的 `CAIRN_TEST_RESTORE_DSN`。详情见[插件验证说明](../../../integrations/dsh/README.md)。

```sh
make verify test-integration test-dsh test-dsh-host
make test-dsh-carry > "$W/lexical-control.log"
make test-dsh-atlas > "$W/atlas.log"
make test-dsh-carry-atlas > "$W/carry.log"
make test-dsh-semantic > "$W/semantic.log"
make test-atlasrag-integration
make test-wiki-roundtrip
# 给经验恢复、普通恢复、混合恢复依次提供不同的空白 CAIRN_TEST_RESTORE_DSN
make test-lesson-atlas
# 换至另一个空的恢复目标后执行
make test-dsh-restore
# 换至另一个空的恢复目标后执行
make test-dsh-restore-atlas
make test-clean-install test-portability
python3 -IB "$V/check.py" --collect "$W/proof" "$W/carry.log" "$W/semantic.log" "$W/atlas.log" > "$W/recomputed.json"
```

正式的本地字节表使用 `test-dsh-carry-atlas` 记录的旧版原配置与本轮严格混合检索。`test-dsh-carry` 单独检查不具备本地 GPU 时的纯词法路径。旧版和新版使用同一套动作。每个动作窗口只统计两边完全相同的 28 次请求。新版检查恢复地址时另有一次请求，完整字节单列。路径、计时和 dsh 会话标识长度可能使字节数略有差异。提交中不包含私有原文、服务连接信息、模型凭据及业务项目工作区。

本轮还单独核对了共享存储的向后兼容性。`make test-upgrade` 需要空白 `CAIRN_TEST_MIGRATION_DSN`、本地可达的旧 Cairn `4d63de4` 与 G1 `da4e3da`，以及另一份 `328aaafae4c7c4b0afb0b60271bdd6957a2d5481` 的只读 AtlasRAG 源码副本作为 `CAIRN_TEST_ATLAS_ORIGINAL_ROOT`。保持 `CAIRN_RERANK_ENV` 未设置。不要对现有部署运行迁移测试。

验证结束或提前中断后，用 `python3 -IB "$G/pg.py" down` 回收对应的专用 PostgreSQL，按所属标签回收本轮单独创建的 Milvus、etcd、MinIO、卷、网络和临时副本。保留脱敏计量和复核所需的私有证据，避免清理共享服务。
