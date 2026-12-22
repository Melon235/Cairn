# 本机复核

`894fff8a2b18364632010532cab2aaacad464de9` 固定了检索代码与 dsh 插件。使用含评测脚本的后续检出，核对 [协议](protocol.md)。请将输入、判分文件和输出放在项目外的不同私有目录，切勿在已有部署上使用测试命令。以下操作不需要生成模型凭据。订正协议或工具错误时保留原冻结和失败记录。

## 纯本地检查

在 Cairn 根目录使用已配置的 Python 3.11 环境和 Node.js 22。Linux 需要支持 Unix 套接字和本地进程启动。

```sh
C="$PWD"
V="$C/evaluation/development/dsh_retrieval"
PY="$C/.venv/bin/python"
CAIRN="$C/.venv/bin/cairn"
make verify test-dsh
"$PY" -IB -m pytest -q "$V" tests/integration/test_atlas_session.py tests/integration/test_dsh_reader_ipc.py
"$PY" -IB "$V/coverage_check.py"
"$PY" -IB "$V/scale.py"
```

`coverage_check.py` 需要本机有 `94e3746`。比较两个版本在同一批新合成记录上的可见事实，未启用索引。`scale.py` 按相反顺序交替执行有、无分词复用的排序，核对九对不同查询的排名与定位，首对负责预热。该微测量不含数据库、Node、生成模型或索引时间。`test_pipeline.py` 使用内存投影。带实际服务的合成测试见 [dsh 读取端](../../../integrations/dsh/README.md)。

## 取材与隔离

只在获准的只读公开镜像中执行。`MIRROR` 是项目默认分支的本机 Git 仓库，`TIP` 是记录的完整提交号，需要保留其第一父链至少 857 个提交。`NAME` 取 `holdout.PROJECTS` 中的键。`SET` 必须为新路径，`BASE` 指向其下的新目录。选择和裁判只使用 Git 元数据和路径集合。

```sh
umask 077
"$PY" -IB "$V/holdout.py" "$MIRROR" "$NAME" "$SET" --tip "$TIP"
"$PY" -IB "$V/holdout.py" "$MIRROR" "$NAME" "$SET" --cut "$BASE"
```

逐一核对 `freeze.json` 里的起点、抽样窗口、题面和裁判摘要。所有项目均冻结后再建库。输入标题与裁判文件分别保存。启动检索只读 `freeze.json` 和 `queries.json`，不会把 Git 镜像、PR 号或裁判路径作为检索输入。

## 每项目一次

按[本地运行文档](../../../docs/operations.md)使用独立空白 Cairn 与 AtlasRAG 数据库、独立 Milvus 集合、已迁移的 AtlasRAG 和离线缓存的 Qwen3、BGE。显式设置私有的 `CAIRN_CONFIG`、`CAIRN_DSN` 以及 Atlas 依赖变量。`SOURCE`、`TESTS` 分别取自冻结文件。关闭外部生成，不把运行时凭据传入检出目录或 Node 测量进程。只用已安装的 Cairn 命令和隔离 Python。禁止在第三方检出中加载 shell 配置、安装依赖或执行仓库脚本。

```sh
cd "$BASE"
"$CAIRN" project bind --repo "$BASE" --home "$SET/home" --project "$NAME" --workspace study
"$CAIRN" migrate
"$CAIRN" dsh-index --source-root "$SOURCE" --tests-root "$TESTS" --package-tests --commits 256
"$CAIRN" index sync
"$PY" -IB "$V/measure.py" "$SET" "$SET/run" --keep-models
"$PY" -IB "$V/diagnose.py" "$SET" "$SET/controls.jsonl" --keep-models
```

真实时延的测试在 `measure.py` 内完成。额外诊断先验证前后端检索，再从真实双路结果取候选。对照臂在评测解释器内执行，生产 CLI 不接受绕开严格检索的选项。`--keep-models` 要求主机有足够空闲内存，临时读取器由测试启动并在退出时回收。保留资源使用情况、命令、状态码与错误记录。

## 独立统计

```sh
cd "$C"
"$PY" -IB "$V/judge.py" "$REPORT" "$SET1" "$SET2" "$SET3"
```

统计只需要每个项目的 `freeze.json`、`judge.json`、`controls.jsonl` 及 `run/{identity.json,timing.jsonl,complete}`。`REPORT` 必须为新路径。检查 `overall.unmatched`、两组 `latency.unstable`、实际复用标记、各题得失与总分母，再解释独立贡献。每次重建的记忆、发布代号及机器计时可能不同。结束后只按本轮容器身份与标签回收，保留各轮授权范围内的摘要。

## 本轮固定环境和工程回归

镜像只存 Git 对象，评测在另建的祖先检出中进行。只读获取默认分支时使用匿名 HTTPS、禁用本机凭据和 Git 钩子，单分支、无标签、深度 1,024、无检出、无子模块。复跑时优先使用保留了 [清单](selection.json) 所列 tip 与祖先的镜像。远端后来新增的提交会改变默认窗口。请指定 `--tip` 并检查 `queries_sha256` 和 `judge_sha256`，不要用移动的分支头替代冻结身份。

| 组件 | 本轮身份 |
|---|---|
| 基线及产品 | `94e3746` 与 `894fff8` |
| 协议及题集 | `63623c6` 与 `ea9964c`，清单 SHA-256 为 `1bf5de0906815f8bf32b8c2e8256fb4884ba84f96a640c037ec2e301540ab056` |
| AtlasRAG | `4ab49bd38b2c30f9d25e9f8c9b3dea4eb396f3e4`，本地隔离副本，迁移至 `20260928_0001` |
| 向量 | `Qwen/Qwen3-Embedding-0.6B`，`97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3`，1,024 维 |
| 重排 | `BAAI/bge-reranker-v2-m3`，`953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e` |
| 计算 | RTX 3070 Laptop GPU 8 GiB，PyTorch 2.13.0+cu126，Transformers 5.19.0 |
| 本地服务 | PostgreSQL 17.8 Alpine，Milvus 2.6.20，pymilvus 2.6.17，psycopg 3.3.6 |
| 客户端 | Linux x86_64，Python 3.11.16，Git 2.43.0，Node.js 22.22.2，合成宿主验证使用 dsh 0.2.2-rc.1 |

在**另行创建的合成夹具**上使用独立数据库和空集合。`CAIRN_DSH_TEST_BIN` 指向本地可执行的 dsh。`CAIRN_TEST_MIGRATION_DSN` 用于迁移，`CAIRN_TEST_RESTORE_DSN` 必须对每次恢复提供另一空白本机数据库。详见 [dsh 测试说明](../../../integrations/dsh/README.md)。验证不需要模型 Key。禁止把这些服务测试连接到已有部署。

```sh
make test-integration
UV_OFFLINE=1 make test-clean-install
make test-dsh-host test-dsh-restore
make test-dsh-reader test-dsh-reader-atlas
```

`test_dsh_reader_revision.py` 在读取器运行期间通过独立客户端审批合成规则，检查旧补读被拒、缓存失效、重新读取出现新规则以及后续复用。`test_dsh_reader_ipc.py` 可在没有数据服务时检验本地传输。正式 PR 用的是插件实际读取和渲染入口，省去发送模型请求的宿主步骤。

## 复算本次已保存的结果

从仓库根目录运行下面的命令。仅使用 Python 标准库与仓库内的脱敏证据，不依赖 Git 镜像、数据库、Cairn 安装、模型或网络。保留断言，不要使用 `-O`。

```sh
set -eo pipefail
V="$PWD/evaluation/development/dsh_retrieval"
python3 -IB "$V/check_results.py"
python3 -IB "$V/first_attempt.py" | cmp - "$V/interrupted/stats.json"
python3 -IB "$V/breakdown.py" | cmp - "$V/pairs.md"
python3 -IB "$V/audit_layers.py"
```

- [check_results.py](check_results.py) 校验选题摘要、合并身份、目录、发布、阶段、顺序、字节和检索状态，从 [evidence](evidence) 重跑冻结裁判，与 [results.json](results.json) 做全对象比较。应有 18 个配对、78 次完整读取、两组各 0 次展示漂移、0 道重放不符。
- [first_attempt.py](first_attempt.py) 校验中断批次的原始摘要，核对 22 条重合记录，复算[首个批次耗时](interrupted/stats.json)。两条 `cmp` 成功时没有输出。
- [audit_layers.py](audit_layers.py) 复算目标数分组、四个条件间逐文件得失、候选交集、漏项、复用和成本。[breakdown.py](breakdown.py) 生成[逐题表](pairs.md)。保留题面摘要、文件路径和计量，不含 PR 补丁、项目源码、密钥、原始会话或模型请求体。凭证据可核算统计，重新测量仍需要按前述步骤取材与建库。
- 另有 Python 测试环境时，运行 `.venv/bin/python -IB -m pytest -q "$V/test_delivery_evidence.py"`。该组包含故意修改时序、顺序、问题身份、查询大小和稳定性标记的拒绝测试。

### 判分后定位遗漏

[rank_trace.py](rank_trace.py) 在各项目冻结的本地投影仍可用时运行。它校验同一工作树、记忆及目录，重放纯词法并核对显示摘要，记录把既有父块名次传给 `_blend` 后的初始排序，以及本地摘录是否只剩更早可见文件已有的提交。它不访问向量服务、不读取裁判、不推断缺失的 BGE 分数。其输出只用于解释后续阶段为何可能丢掉已召回的文件。初始融合排名和最终呈现之间还有语义补位、优先项、去重和装包。

```sh
cd "$BASE"
"$PY" -IB "$V/rank_trace.py" "$SET" "$SET/positions.jsonl"
```

依次按 pytest、Matplotlib、scikit-learn 拼接三份结果可核对 [positions.jsonl](evidence/positions.jsonl)。由同一工作树的定义与 256 条提交核对[导入缺口](evidence/import-gaps.json)。工程补测另在合成项目上执行 `make test-dsh-semantic`、`make test-dsh-atlas` 和 `make test-dsh-restore-atlas`，恢复目标须使用另一个空白本机数据库。见[工程摘要](engineering.json)。
