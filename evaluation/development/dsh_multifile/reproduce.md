# 复算与本机复测

## 只复算现有结果

在交付版本的 Cairn 仓库根目录运行。前三条复算和表格校验使用 Python 标准库及 `cmp`，不启动模型、数据库或第三方项目。不要加 `-O`，核验依赖断言。

```bash
V="$PWD/evaluation/development/dsh_multifile"
python3 -IBS "$V/score.py"
python3 -IBS "$V/diagnostics.py"
python3 -IBS "$V/pairs.py" | cmp - "$V/pairs.md"
.venv/bin/python -IB -m pytest -q "$V/test_multifile.py"
```

[selection.json](selection.json) 是索引前冻结的任务和路径集合。`evidence/*.json` 只含可复算的匿名路径、排序、计数、时间和摘要。程序核对每组 42 条运行记录与 10 条分支诊断、每个首次可见视图摘要、每道题的文件集合，再复算 [结果](results.json)。[补充核对](diagnostics.py) 不引用主计分器，逐 PR 重新求交集、前三位、首位和净变化，并使用 `facts/*.json` 分离仅由静态绑定产生的文件。[逐题清单](pairs.md) 使用同一份证据和 [起点目录缺口](entry_gaps.json) 逐项还原增失与名次。补充统计不参与预注册结论。

- `results.groups.complex` 覆盖 24 道复杂题，`groups.all` 是 30 道。`arms.*.correct` 统计所有可见文件的正确数。`returned` 统计实际展示数。`correct3` 是每道前 3 位的正确数之和，缺位不补分。
- `pairs[].scores` 每行四个整数依次为命中数、显示数、前三位命中数和首位是否正确。`changes` 每组两个整数依次为新增和失去的路径数。一道题可能同时得到和失去入口。
- `controls[].pools` 是至多 20 个片段对应的文件，多个片段可对应同一路径。`arms.*.parents` 为父证据顺序，`flow` 逐父记录。`offered` 是交给装包器的候选。`visible` 为最终文件。只在规定的计分边界去重。`before_reserve_*` 关闭本轮额外补位，其他逻辑保持不变，不等同于整个旧产品。
- `timing[].counters.timings` 的子项相互包含。`wall_ms` 包含独立 Node 客户端启动与返回，`reader.wall_ms` 只计宿主读取。`branch_ms` 在单独的诊断进程测量，`vector_ms` 包含 `embed_ms`，BM25 和稠密分支的耗时不能相加。`diagnostics.median_outside_atlas_ms` 为非首次请求中每次外层耗时减去 Atlas 适配器总耗时的中位数，含客户端、本地召回和快照检查。

## 从真实历史重建

本次使用 Linux、Python 3.11.16、Git 2.43、Node 22.22.2、uv 0.12.8、专用 PostgreSQL 17.8、Milvus 2.6.20、RTX 3070 Laptop 8 GiB。宿主回环使用 dsh 0.2.2-rc.1。评测直接运行真实插件客户端，对比入口检索，不调用生成模型。AtlasRAG 使用 PyTorch 2.13.0+cu126、Transformers 5.19.0、PyMilvus 2.6.17。以下操作只用于独立重建，需要本机已有模型和独立服务。不要指向线上或已有项目的数据库。

| 对象 | 固定身份 |
|---|---|
| 旧工程起点 | `b68ffa58d5679d4f3cf246f6936d757c55d7e8fe` |
| 产品与插件 | `6a9840b1dabaca881a1c90180d2931266df70dd5` |
| 抽样和计分 | `7eef01b1a3ba5f7b91ddd3a74646916d3c500ac1` |
| 样本封存 | `3db82006e338247636f947f3f30ebc71b31c583b` |
| AtlasRAG | `4ab49bd38b2c30f9d25e9f8c9b3dea4eb396f3e4` |
| Qwen/Qwen3-Embedding-0.6B | `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3`，1,024 维 |
| BAAI/bge-reranker-v2-m3 | `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e` |

实际运行使用每项目空白数据库、独立集合和重新创建的临时 Milvus，模型缓存只读。镜像和 GPU 不跨项目并行计时，临时服务只在回环地址提供服务。仓库不保存运行时凭据。各阶段保留命令、返回码和哈希，临时服务和检出在交付前回收。

### 1. 在全新目录建立 Git 起点

取公开镜像时，记录的 `tip` 才是复算基准。远端分支更新后不能直接用最新 tip。可在独立镜像中匿名获取封存的公开提交。下列命令示例对三项目依次运行。`entry_gaps.py` 需使用原交付的匿名记忆目录，只在复算阶段读取标签。取材需要 GitHub 只读访问。已经有这些对象可省略联网部分。`replay_cut.py` 本身离线，使用封存的 GitHub 确认信息重新执行 [sample.py](sample.py) 的选择规则。GitHub 元数据在采集时逐一核对。离线复算不作第二次联网确认。

```bash
set -eu
umask 077
C=$PWD
V="$C/evaluation/development/dsh_multifile"
PY="$C/.venv/bin/python"
WORK=$(mktemp -d)
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TERMINAL_PROMPT=0
export GIT_LFS_SKIP_SMUDGE=1
mkdir "$WORK/mirrors"
for project in pandas sphinx astropy; do
  repo="$WORK/mirrors/$project"
  read -r slug tip < <(python3 -IBS -c '
import json,sys
p, = [r for r in json.load(open(sys.argv[1]))["projects"] if r["project"]==sys.argv[2]]
print(p["repository"],p["tip"])' "$V/selection.json" "$project")
  git init -q --template= "$repo"
  git -C "$repo" -c core.hooksPath=/dev/null -c credential.helper= -c transfer.fsckObjects=true \
      -c http.followRedirects=false -c protocol.allow=never -c protocol.https.allow=always \
      fetch -q --no-tags --no-recurse-submodules --depth=2304 "https://github.com/$slug.git" "$tip"
  "$PY" -IB "$V/replay_cut.py" "$project" "$repo" "$WORK/sets"
done
```

本次取材时直接克隆当时的默认分支，单分支、不检出、禁用子模块和钩子，深度 2,304。复算的等价条件是镜像包含已固定的 tip 及足够深度。隔离起点只转移基线和 256 层祖先。逐对象核对可达性，逐文件核对原始字节和符号链接，不从项目加载任何模块。

Sphinx 的两份 `wrongenc.inc` 在干净 checkout 也会被 Git 报作修改，另有四个非实现文件触发换行或字符集转换。仅在全新临时副本的 `.git/info/attributes` 为这六个路径取消文本和编码转换，保留初次转换结果，重新检出原始字节，核对整个暂存清单未变。脚本只处理指定树，空目录之外的副本不会被覆盖。该处理不改标题、标签、实现文件或追溯范围。[跳过的项目](skipped.json) 只保留预注册筛选计数，未进入检索。

### 2. 独立运行环境与投影

在独立的 Cairn 和固定 AtlasRAG 检出中分别使用锁文件，后者需要 `uv sync --offline --frozen --no-dev --group indexing-embedding`。使用 [AtlasRAG 本机配置](../../../integrations/dsh/README.md) 中的专用连接，按项目分配全新库、工作区和集合。环境需提供 `CAIRN_DSN`、`CAIRN_ATLAS_DSN`、`CAIRN_ATLAS_ROOT`、`CAIRN_ATLAS_PYTHON`、`CAIRN_MILVUS_URI`、`CAIRN_MILVUS_COLLECTION` 及指向固定离线模型的 `HF_HOME`。所有数据库须在本机临时服务内。禁止通过命令行或日志打印连接串。不要加载项目 .env 或模型 Key。使用项目短名作为 Cairn project id，workspace 固定为 `study`。Cairn 环境按仓库锁文件安装，确保 Node 在 PATH 上。示例要求在上一步相同的 Bash 环境运行，并将 `project` 设为当前项目。

```bash
unset CAIRN_RERANK_ENV DEEPSEEK_API_KEY PYTHONHOME PYTHONPATH
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
export UV_OFFLINE=1 PYTHONDONTWRITEBYTECODE=1
F="$WORK/sets/$project"
CAIRN="$C/.venv/bin/cairn"
export CAIRN_CONFIG="$F/binding.json"
source_root=$(python3 -IBS -c 'import json, sys;print(json.load(open(sys.argv[1]))["source"])' "$F/freeze.json")
tests_root=$(python3 -IBS -c 'import json, sys;print(json.load(open(sys.argv[1]))["tests"])' "$F/freeze.json")
(cd "$CAIRN_ATLAS_ROOT" && ATLASRAG_POSTGRES_DSN="$CAIRN_ATLAS_DSN" \
  "$CAIRN_ATLAS_PYTHON" -B -m alembic upgrade head)
(
  cd "$F/base"
  "$CAIRN" project bind --repo "$F/base" --project "$project" --workspace study --home "$F/home"
  "$CAIRN" migrate
  "$CAIRN" dsh-index --source-root "$source_root" --tests-root "$tests_root" \
      --package-tests --commits 256 > "$F/publication.json"
  "$PY" -IB "$V/check_facts.py" "$F" "$F/facts.json"
  "$CAIRN" index sync > "$F/synced.json"
  "$PY" -IB "$V/check_index.py"
)
```

### 3. 检索与封存

每项目依次执行，运行之前确认当前服务为该项目的隔离实例。脚本固定使用真实插件入口和严格模式。`controls.jsonl` 是额外的本地分支诊断，计时不混入首次客户端结果。不要开启并行负载。不要把其他运行的记录写进同一目录。

```bash
(
  cd "$F/base"
  "$PY" -IB "$V/paired.py" "$F" "$F/run" --gpu-idle-seconds 30
  "$PY" -IB "$V/matrix.py" "$F" "$F/controls.jsonl"
)
python3 -IBS "$V/trace_audit.py" "$F"
```

四个文件 `queries.json`、`judge.json`、`freeze.json`、`confirmed.json` 相互独立。实测脚本仅取题面与基线身份。三项目全部盲核通过后在独立输出目录重算，不覆盖原结果。

```bash
OUT="$WORK/out"
mkdir -m 700 "$OUT" "$OUT/facts"
cp "$V/selection.json" "$V/score.py" "$V/trace_audit.py" "$V/diagnostics.py" "$OUT/"
for name in pandas sphinx astropy; do cp "$WORK/sets/$name/facts.json" "$OUT/facts/$name.json"; done
python3 -IBS "$V/seal.py" "$OUT/evidence" "$WORK/sets/pandas" "$WORK/sets/sphinx" \
    "$WORK/sets/astropy" --selection "$V/selection.json"
python3 -IBS "$OUT/score.py" --create
python3 -IBS "$OUT/diagnostics.py" --create
# 以下步骤在判分后复查原交付的起点缺口
"$PY" -IB "$V/entry_gaps.py" "$WORK/sets" | cmp "$V/entry_gaps.json" -
```

独立新建的记忆 ID、版本、回执、时延与 GPU 数值可能变化。重建时核对固定题面、基线、历史、事实摘要和实际命中。精确复算交付结果应使用本目录封存的数据。测试结束只回收自己的临时库、索引和工作目录。

### 4. 合成耗时核对

[synthetic.py](synthetic.py) 创建自有的 96 个模块、8 个物流问题。旧产品与新版共用同一事实投影。旧版用其随附的 `dsh_retrieval/measure.py --keep-models`，新版分别用 `paired.py --keep-models` 与 `paired.py --gpu-idle-seconds 30`。按 `baseline`、`cpu`、`gpu` 顺序存放在同一合成目录，再运行 `python3 -IBS fixture_report.py 合成目录`。程序核对所有新版视图摘要、提示字节、实际重排和复用标志。比较首个 reader 请求之外的 15 次查询，中间包括 7 次未重复题和 8 次复查。该工程夹具不计入 PR 质量分母。
