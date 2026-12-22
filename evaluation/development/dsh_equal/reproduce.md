# 等入口对照的复算与复现

## 从已提交数据复算

在 Cairn 仓库根执行。只需 Python 3.11 标准库，不加载模型，不依赖新项目的工作树或本机服务。脚本启用断言并拒绝覆盖输出。`results.json` 中的 `selection_sha256` 对紧凑编码求值，下面的 `sha256sum` 对提交的文件字节求值。

```bash
set -eu
V="$PWD/evaluation/development/dsh_equal"
out="$(mktemp -d)"
sha256sum "$V/selection.json"
python3 -IBS "$V/score.py" "$V/selection.json" "$V/evidence" "$out/results.json"
cmp "$V/results.json" "$out/results.json"
python3 -IBS "$V/diagnostics.py" > "$out/diagnostics.json"
cmp "$V/diagnostics.json" "$out/diagnostics.json"
```

每个项目的 `evidence/*.json` 有本次建库、版本和索引身份、路径摘要目录、各题封顶值和按时间顺序的查询记录。`score.py` 重做调度、三条检索路径、容量和正式展示数、模型复用、父块、可见字节和重复次序校验，再计算分数。主分只使用 `phase=primary`。复算能验证证据内在一致性，无法从摘要反推原文或独立证明物理设备执行。重做投影须使用隔离环境。

[补充诊断](diagnostics.py) 仅做事后描述。`D` 和 `S` 表示父块来自向量、Atlas BM25，`DS` 表示两者都有。`lexical` 表示也进入本地词法候选队列，`no_parent` 表示没有对应的入选父块。`POSITIVE` 和 `NONPOSITIVE` 指 BGE 归一化分数是否大于 0.5，`UNSCORED` 指未重排。`overlap` 的键是命中同一道题同一路径的组别组合，`none` 表示三组均未展示。`median_delta_ms` 是按题计算热查询墙钟差值后取中位数。

## 冻结版本

| 项目 | 标识 |
|---|---|
| 本地分支起点 | `b0cd367f9661b42085bd0f37a6cbdd33c09908ff` |
| 词法保护与入口上限 | `5175babfc3936e08a3be710de2aa822f14e2b669` |
| 向量独立路径和按需重排 | `922c158f0f8ef29f08e26a55b65883ea9e274e27` |
| 静态记忆与最终产品 | `0f9ee31fdbee95f59d382a34577615c15f0dd40f` |
| 协议、取样、测量与判分 | `31fb51d5d168d2f2f652e00f94a660a1384cc65c` |
| 第二次封存 | `5fa3fb95f0965402d523adbe7f89d0ce8af5c70e` |
| `selection.json` 的文件 SHA-256 | `e076b51888cc28a6ba8e8d44c5f550d7c38fc73157a24350f8d10f62f30e9a65` |
| 只读 AtlasRAG | `4ab49bd38b2c30f9d25e9f8c9b3dea4eb396f3e4` |
| Qwen/Qwen3-Embedding-0.6B | `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3`，1,024 维 |
| BAAI/bge-reranker-v2-m3 | `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e` |
| 索引流水线 | `91562c1705cc9f7cac47cf8447422afccc225bf2904aff3bb490d5c356c853f1` |

宿主为 Linux、Git 2.43.0、Python 3.11.16、Node 22.22.2、dsh 0.2.2-rc.1、NVIDIA GeForce RTX 3070 Laptop GPU 8 GiB、驱动 576.28。容器使用本地 PostgreSQL 17.8 Alpine，Milvus 2.6.20 standalone，etcd 3.5.25，MinIO RELEASE.2024-12-18T13-15-44Z。Milvus 使用 2 个 CPU、3,200 MiB 内存上限，集合 flush 速率上限 4。测试使用专用独立回环端口。未清空系统页缓存，未独占整台机器。墙钟测量可随硬件及后台负载变化。

## 从公开历史重建样本

从 [selection.json](selection.json) 读取 `repository`、`tip` 和起点 `base`。[skipped.json](skipped.json) 保存未达到分层要求的项目和尝试过的窗口。仅从对应的公开仓库获取固定 tip 的单分支祖先，禁用钩子、凭据、全局 Git 配置、过滤和子模块。第一次取材对默认分支使用 `--no-checkout --single-branch --no-tags --no-recurse-submodules --depth=2304`，需要重取时必须锁定原 tip。不要让当前默认分支代替冻结历史。仅作静态解析，禁止在被测项目中安装依赖或运行项目代码。

以下变量均为绝对路径。`C` 指 Cairn 受信任的仓库根，`V` 同上，`PY` 指装有该版本 Cairn 的虚拟环境解释器，`D` 是本次重建专用的全新私有目录。`p` 依次为 `sqlfluff`、`pylint`、`networkx`，`mirror` 为无 checkout 的本地 Git 副本，`tip` 为对应的固定提交。

```bash
umask 077
"$PY" -IB "$V/sample.py" "$p" "$mirror" "$tip" "$D/$p" > "$D/$p.audit.json"
# 对 audit 中 requests 顺序核对 GitHub 只读 PR 元数据，生成 confirmed 文件
"$PY" -IB "$V/sample.py" "$p" "$mirror" "$tip" "$D/$p" --confirm "$D/$p.confirmed.json"
```

确认文件是 12 项 JSON 数组，每项只保留 `repository`、`number`、`merged`、`merged_at`、`merge_commit_sha`。GitHub 的仓库、PR 编号、已合并状态、带时区的合并时间和提交号都要核对。原运行使用 GitHub 只读 PR 信息接口，未请求补丁。可从封存条目的 `repository` 和 `cases` 的 `pr`、`merged_at`、`commit` 还原已核对的记录，`merged` 为真。隔离副本仅包含起点和祖先，`queries.json` 只包含题号、标题和标题哈希，`judge.json` 仅供封存和事后判分。对三项目重新封存后必须相同。

```bash
python3 -IBS "$V/seal.py" "$D/selection.json" "$D/sqlfluff" "$D/pylint" "$D/networkx" \
  --protocol 31fb51d5d168d2f2f652e00f94a660a1384cc65c
cmp "$D/selection.json" "$V/selection.json"
```


## 真实本地测量

使用专用的本地 PostgreSQL、Milvus、缓存模型与只读锁定的 AtlasRAG 环境，参见 [运行说明](../../../docs/operations.md) 和 [dsh 集成](../../../integrations/dsh/README.md)。AtlasRAG 的隔离副本执行 `uv sync --offline --frozen --no-dev --group indexing-embedding`。每个项目用全新的 Cairn 库与 Atlas 库、集合、配置与 home，Atlas 单独迁移到 `20260928_0001`。项目间重新创建本轮的临时 Milvus 栈，未修改工作区外的部署。不要连接已有业务库或使用原用户的 dsh profile。

只传入受信任的路径和本次专用的 `CAIRN_CONFIG`、`CAIRN_DSN`、`CAIRN_ATLAS_ROOT`、`CAIRN_ATLAS_PYTHON`、`CAIRN_ATLAS_DSN`、`CAIRN_MILVUS_URI`、`CAIRN_MILVUS_COLLECTION`，并指定 `HF_HOME` 为已有本地模型缓存。`HOME` 为空的私有目录，禁用在线依赖、模型下载和遥测，不传入模型服务凭据。以下是运行器各步的等价命令。每个项目的 `source` 和 `tests` 由 `freeze.json` 读取，`slot` 依既定顺序取 0、1、2，`CLI` 指与 `PY` 同目录的 `cairn`。

```bash
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export UV_OFFLINE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
f="$D/$p"
export CAIRN_CONFIG="$f/binding.json"
(
  cd "$f/base"
  "$CLI" project bind --repo "$f/base" --project "$p" --workspace study --home "$f/home"
  "$CLI" migrate
  "$CLI" dsh-index --source-root "$source" --tests-root "$tests" --package-tests \
      --commits 256 > "$f/publication.json"
  "$PY" -IB "$V/check_facts.py" "$f" "$f/facts.json"
  "$CLI" index sync > "$f/synced.json"
  "$PY" -IB "$V/verify_index.py"
  "$PY" -IB "$V/triplet.py" "$f" "$f/run" --slot "$slot"
)
python3 -IBS "$V/audit.py" "$f"
```

服务端从相同工作树和允许的当前记录构建索引。建库墙钟不进入读请求耗时。每次客户端从真实 dsh 插件的 `profile` 取得配置，经过 `fetchMemory` 和 `render`，测量完整首包。未运行编码模型，未记录对话。测量不是 dsh 完整生成回合耗时。只在三项目均完成盲核后执行导出和计分。

```bash
python3 -IBS "$V/seal.py" "$D/evidence" "$D/sqlfluff" "$D/pylint" "$D/networkx" \
  --selection "$D/selection.json"
python3 -IBS "$V/score.py" "$D/selection.json" "$D/evidence" "$D/results.json"
```

新建工作区的记录 ID、代际、时间和部分哈希可不同。原始版本逐条核对，导出时移除记忆 ID，路径改用项目内带项目名的短摘要，并核对没有碰撞。原始回执、查询、裁判和命令退出码只在本机私有证据目录保存，交付文件不含凭据、对话或第三方代码。


## 交叉核验与合成控制

以下复核在协议之外，只核对数据完整性和工程边界，不更改样本、分数或判定。`verify_paths.py` 强制选择文件的原始 SHA-256，直接读取上述三个 Git 副本的提交标题、第一父关系和文件名。它不导入取样、判分或产品模块。`mirrors` 指包含 `sqlfluff`、`pylint`、`networkx` 三个无 checkout 副本的父目录。脚本逐题检查精确标签及测试路径摘要，核对展示、命中、前三、前五和字节汇总。`boundaries.py` 使用临时目录、合成 UTF-8 文件和带 BOM 的行号，核实 2 MiB 含边界、超限、12 MiB 读取预算、同大小内容漂移和 16 项缓存淘汰。

```bash
python3 -IBS "$V/verify_paths.py" "$V" "$mirrors"
"$PY" -IB "$V/boundaries.py"
"$PY" -IB -m pytest -q "$V/test_equal.py"
node --check "$V/measure.mjs"
```

[合成控制汇总](engineering.json) 的 `fixture` 来自 [fixture.py](fixture.py)。先用它在空目录构建夹具，再使用 `project=fixture`、`source=freight`、`tests=tests`、`commits=3` 和 `slot=0` 执行相同导入、同步、测量和盲核。`semantic` 和 `large_constant` 来自 `make test-dsh-semantic`。`encoder_auto`、`legacy_fallback` 和两项零请求检查来自 `make test-dsh-atlas`，`reader_reuse` 来自 `make test-dsh-reader-atlas`，`synthetic_carry` 来自 `make test-dsh-carry test-dsh-carry-atlas`。这两项携带量检查中的 `original` 来自旧版 `02cddac`，回环生成动作由夹具指定，不与 36 个 PR 的三组首包比较混算。


## 本次运行的校验记录

`results.json` 的文件 SHA-256 为 `a10dc3eeb32251f03182bf5abc600babb00638ef234b8b6451f195be863c7dad`，三个脱敏证据文件的字节摘要记录在其中的 `evidence` 字段。独立路径核验和重新计分均退出 0。正式的三次投影、三次读回和测量均一次完成，没有换题、补跑或丢弃慢请求。以下是本机记录的步骤号，便于和私有命令日志对照。

| 步骤 | 范围 | 退出码 |
|---|---|---|
| 02、03 | 首次类型检查、修复复核 | 1、0 |
| 09、10 | 首次定位集成、修复复核 | 1、0 |
| 11–19 | 本地回归、模拟生成回环、合成预演、恢复和协议检查 | 均为 0 |
| 20–31、35 | 公开历史、样本隔离、封存与从头重建样本 | 均为 0 |
| 32–34、36–41 | 事实导入、索引、读回及盲核，含 36b 的独立合成边界检查 | 均为 0 |
| 42、43 | 首次判分、独立路径复核及复算 | 0、0 |
| 44、44b、44c | 追加合成复核中断，拆分读取器与宿主重验 | 143、0、0 |
| 45c、46 | 合成记录、交付报告及最终回归校验 | 0、0 |
| 47 | 回收专用服务并按本轮标签核对容器、网络和卷均为零 | 0 |
