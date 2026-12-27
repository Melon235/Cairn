# P1.8 离线复验

只在已配置的 Cloud 开发主机使用。先按 [CLOUD.md](../../../CLOUD.md) 复核依赖和隔离。不要传入真实模型配置、数据库连接、签发私钥、原工作区或正式账本。每次运行使用全新的临时工程与身份。任一校验失败均保留失败结论，不接续正式试点。

## A　检索

[使用及复验](../../../docs/guided-recall.md)说明 120 题的固定划分、命令和各列含义。三套方法都在已安装的 wheel 中调用。这个入口需要显式选用。后面沿用已冻结 dsh 试题的合成排程不改变其检索开关。

## B　授权与恢复

从仓库根目录逐项执行，等每条命令退出。所有数据只与该次运行相关。

```bash
bash cloud/codex/p18/check.sh witness
bash cloud/codex/p18/check.sh controls
bash cloud/codex/p18/check.sh recovery
bash cloud/codex/p18/check.sh preflight
```

- `witness` 验证见证副本、实时确认计数、进程退出和回滚。它不创建传输。
- `controls` 通过 [pytest 夹具](controls.py)向原有 67 项故障测试注入新版实现，保留原有断言。此组与 `recovery` 都只允许合成回环响应。
- `recovery` 在预留、派发、回执、判定和关账五个环节分别终止副本服务。每个环节包含写入意图、完成签名、完成副本和确认之后四个中断点。另用新的本地身份从头模拟第 38 位缺交付。`guard` 可单独复测其中五项派发前校验。不能将这些结果用作正式账本证据。
- `preflight` 新建临时 PostgreSQL 并调用实际 dsh。在首发失联、重试、共用初始索引、交付后中断、进程更换和独立判分后，要求 `REPLICATED`、`PREFLIGHT_OK`、`CLEAN` 和退出 0。
- `stress` 是完整 72 位置的断网排演。每次独立运行。应看到 78 次尝试及恢复、三个 `REOPENED`、`REGRADED 72`、`REPLICATED`、`FENCED`、`VERIFIED`、`CLEAN` 和退出 0。不能把一次不完整的结果与另一次拼接。

### 如何处理故障

[副本服务](broker.py)负责本次运行在专用临时目录中的落盘副本。[本机签名进程](live.py)仅通过隔离环境内的两个 Unix socket 工作。进程内的两个最新序号分别对应完整签名和可向调用方确认的事件。每次读写都核对新挑战。签名进程使用本次生成的临时身份，不导出私钥。单个恢复服务的生存期不能决定实际发送锁的寿命。

[写入顺序](journal.py)为独占创建意图并同步、取得签名、写入并同步副本、由签名进程核对两份记录及意图并同步确认。最后才可以答复调用方。只有最新一项未向调用方确认、存在独立有效签名且序号和预期摘要完全匹配时，才允许在副本服务重启时补齐该项。核对完成之前不会发送。出现无签名意图、签名端不可用、回滚、缺页、错误权限、提交身份变化或任何不一致时停止。

见证记录完整也不代表有交付。没有可信签名交付的尝试保留预留，禁止补签、重发、跳位或清空记录。已交付的尝试可以本地判分和幂等关账。只有原规则认定首发失联且已签收并完成结算，才按预先登记的额度使用受限重试。不得推断其他响应的用量。

[源码清单](recovery.py)在本地原有脚本登记之外，递归覆盖执行源码、测试、评测、脚本及依赖锁。它不包含本目录的报告、CSV、解释器字节码缓存或外部安装产物。每个新句柄都绑定清单和测试位置。接管时核查整条链。开始预留、向回环派发、提交决定和关账时重新检查全部历史与清单。已到达的合法回执仍应留存供核账。重开前不允许更换代码。正式放行仍需更完整的主机及供应链登记。

这是一台机器上的断网演练。副本所在目录与签名进程的临时文件系统分开，进程间断点在本次演练内有效。演练正常结束即销毁临时数据。没有跨主机持久信任根，也没有系统冷启动后的自动恢复权。需要独立机器和获准的见证服务才能验证相应能力。

## C　下游工程和跨轮交付

[六条工程线](tasks/README.md)分别用 python-dotenv、sqlite-utils 和 Bottle 构建安装包。每个应用演进四轮。先做公开来源和原版测试，再运行旧版本、单故障版本和参考版本。客户端从头运行 18 条四轮链，在同一份[结果表](tasks/clients.csv)中核对 72 份交付。本组只使用本地脚本。安装验收、客户端交接及 D 阶段的故障排程属于不同测试，分别判定。

## D　连续三场完整排演与干净安装复验

[综合报告](../Cloud-15.md)列出环境、结果和限制。[P2 建议](../P2-validation.md)没有授予任何外部调用权限。

### 复算已公开的表格

在仓库根目录运行。前三条命令只读表格和公开材料，不需要模型、Docker、原账本或网络。第三条默认复核原主机的三场。最后一条仅用于原主机的完整运行清单。新装环境使用[干净安装复验](clean/README.md)，该页也提供两组三场的逐行比对命令。两种清单都逐个核对真实执行位和安装生成的元数据。不要覆盖现有工作区或修改表格来消除差异。

```bash
python3 -B -m cloud.codex.p18.quality
python3 -B -m cloud.codex.p18.tasks.review
python3 -B -m cloud.codex.p18.series
.venv/bin/python -B -m cloud.codex.p18.series --current
```

[复算程序](series.py)从固定排程和回环响应的整数计量重建三场的 234 次尝试，核对[上轮排程](../p17/stress.csv)及[副本中断矩阵](recovery.csv)。它检查顺序、逐次预留与结算、每组覆盖、签名事件总数、独立重判数和各轮标识。检查失败会非零退出。表格不包含原始签名或临时数据库，无法单凭公开摘要重建私有状态或证明某一条签名真实有效。完整验证需重新排演。

### 重新排演

先按 A 和 C 的说明准备公开输入与独立的工程验收。以下命令使用本次主机允许的 CPU 4，便于独占执行。其他主机先通过 `taskset -pc $$` 查出可用编号，再相应设置。保持原有时间和隔离限制。使用已经核对的运行时、虚拟环境和本地镜像。下列命令放入同一个 Bash 会话按顺序执行。任何一步失败均停止，并保留脱敏的失败位置及原因。不要与构建、测试或其他排演并发。

```bash
(
    set -euo pipefail
    cd /workspace/Cairn
    cpu=4
    bash cloud/codex/host.sh doctor
    taskset -c "$cpu" bash cloud/codex/host.sh smoke
    for group in boundaries witness controls recovery preflight
    do
        taskset -c "$cpu" bash cloud/codex/p18/check.sh "$group"
    done
    for run in 1 2 3
    do
        printf 'RUN %d\n' "$run"
        taskset -c "$cpu" bash cloud/codex/p18/check.sh stress
    done
    bash cloud/codex/host.sh public
)
```

每场开启新临时身份、数据库和工作区。[控制器](../../../tests/integration/p18_stack.py)在原有[故障排程](../../../tests/integration/p16_stress.py)之上替换工作进程和见证副本服务，独立读取交付前后树重新判分。在计划中断之后的本地恢复中，传输函数若被调用就直接报错。超出试验次数的下一次启动也必须被拒绝。结尾由服务端独立记录的请求指纹与已关账事件逐一核对。运行结束后临时数据销毁。

### 验收与字段

- [尝试表](stress.csv)由每场的 `BEGIN` 和 `RESTORED` 成对生成。`run` 为场次，`attempt` 在本场全局递增，`position` 为排程位置。`loss` 为首发失联，`checkpoint`、`grade`、`decision`、`draft`、`closed` 分别在已有交付、进入判分、已有决定、租约写出草稿及租约关闭时退出。`normal` 没有上述故障。累计值使用模拟纳美元，1 美元等于十亿纳美元。`elapsed_s` 为本场开始以来的秒数。
- [场次表](series.csv)合并单次 `REGISTERED`、`REPLICATED`、`FENCED` 和 `VERIFIED`。`files` 与 `manifest` 记录清单规模和摘要。`signer` 为临时公钥连同测试标记的摘要，`tip` 为末项签名记录的摘要，两者均须逐场不同。`artifacts` 为按位置排列的交付前后树及位置号的整体摘要，须三场一致。四种摘要均使用 SHA-256。`peak_nusd` 为含本次最坏预留的单场最高风险，`cost_nusd` 为单场模拟结算。`seconds` 记录到本场核验结束的累计时间，仅供追溯。
- [分组表](arms.csv)取自同场 `FENCED`。N 不展示记忆，G 和 B 在各自 24 个成功交付的位置展示记忆，B 还需实际出现 24 次 `CHECKED`。首发失联计入尝试，不计入成功交付。此排程与 C 的下游客户端测试使用不同工单和脚本。
- 每场的工作进程和副本服务均应在 18、36、54 位完成后替换，出现各自三个 `WORKER_RESTART`、`REOPENED`。四次 `REGRADED` 应依次到达 18、36、54、72。只接受完整的 78 对尝试与恢复记录、全部核对标记、最后的 `CLEAN` 和退出 0。若出现 `STOP`、`FAULT` 或清理失败，该场失败。修复后重新固定清单并从第一场起算。禁止挑选成功片段合并。
- 新的复跑保留自己的摘要与统计，不应覆盖这些历史表。表中任何预留、结算、交付或重试都只对本次断网脚本有效。不得将表格用作启动、恢复或放行依据。

### 独立复算交付树

以下命令使用已安装的项目及测试依赖，直接从各轮参考实现、测试数据和升级说明拼出预期文件树。它不运行 dsh 和模型，也不读取控制器的临时工作区。按原排程计算 72 个位置的前后版本摘要，与两组共六场汇总逐项核对。它检验交付内容是否符合公开参考，不判定客户端是否自行得出了答案。

```bash
.venv/bin/python -B - <<'PY'
import csv
from functools import cache
from pathlib import Path

from evaluation.development.flash.construction.study import plan
from evaluation.development.flash.construction.trial import cases, reference
from evaluation.development.flash.construction.trial.base import digest, tree_hash
from tests.integration.dsh_yard_case import UPGRADE

@cache
def expected(feature, stage):
    files = reference.correct(feature, stage)
    for k in range(1, stage + 1):
        files[f"tests/step{k}.json"] = cases.test_bytes(feature, k)
    if stage == 4:
        files["UPGRADE.md"] = UPGRADE
    return tree_hash(files)

pairs = []
for i, slot in enumerate(plan(), 1):
    feature, k = slot["feature"], slot["stage"]
    pairs.append([i, expected(feature, k - 1), expected(feature, k)])
runs = []
for path in ("series.csv", "clean/series.csv"):
    with (Path("cloud/codex/p18") / path).open(encoding="ascii", newline="") as f:
        group = list(csv.DictReader(f))
    assert len(group) == 3
    runs.extend(group)
assert __debug__ and len(pairs) == 72 and len(runs) == 6
assert {r["artifacts"] for r in runs} == {digest(pairs)}
print("REFERENCE", len(pairs), digest(pairs))
PY
```
