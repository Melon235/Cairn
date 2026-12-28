# P2.2 证据复核

[复盘](../Cloud-37.md)区分已见开发材料、隔离观察的公开工程和上游安装对照。所有路径从仓库根目录运行。只用准备好的 Cloud 主机，不在 Actions 复跑。

## 公开复算

`bash cloud/codex/p22/review.sh review` 仅挂载只读仓库和运行时。核对源码、报告、测试和公开结果摘要，检查旧准入状态，按逐项结果重算。完整性依据是受信提交，材料随程序一起被替换时不能只依靠程序内部摘要。它不持有原始记录，不能证明私有证据仍在或账户已核清。

- 返回 2 且 `status=HOLD` 表示复算成立，仍不可派发。材料漂移或参数无效时不予认可。`plan` 返回 0 仅表示建议可复算。两种模式都没有凭据、余额、授权、发包或恢复选项。
- `scripted` 连接真实工具事件与最终交付。`conditions` 按任务开始时交接是否确认主文件、旧目录是否冲突分成四格，每格都包括两种边界和全部四组。只是一项补充分析，不能根据是否使用记忆挑选分母。`sensitivity` 逐次删去一个完整区组，报告上下界的分子及共同分母，不能解释成置信区间。
- `stronger_baseline`、`manifest_conditions` 与 `manifest_sensitivity` 用同一批交付复算入口变化的影响，没有新增独立区组。查看 `original` 和 `manifest` 的 `initial` 与 `final`，避免把更正稿当成第一次完成的稿件。
- `blind` 保留 E，`transport` 保留 T，`ranking_development`、`ranking_controls` 与 `reproduction_cues` 都是已见材料上的排序复算。`disjoint` 和 `correction` 是同一批 G 在两次事前锁定的版本上的表现。`after_opening.development` 是开封后的 J，`last_questions` 只含 M。`reading.states` 把技术失败、范围外、空答、只错、非首项和真实打开目标分开。`incomplete_bounds` 只处理缺测可能改变结论的范围，不引入假设得分或成功次数。
- `isolated_upstream_checks` 是 19 对真实历史版本的逐标签检查。此前判定未通过的工程题即使单项通过也不能改记。技术中断与上游对照属于两种不同的检查。
- `bash cloud/codex/p22/public.sh public` 原样调用主机公开测试，等待本次派生的孤儿进程，保留主检查的退出码。它不能回收已有的僵尸进程，也不能接管外部 Docker 服务的子进程。不要通过降低命名空间或绕过正式检查处理环境故障。

## 原保管主机复核

仅适用于有完整历史、只读保管材料、固定运行时与可用 Bubblewrap 的主机。不要挂载个人主目录或原试点库。下列检查不需要模型。一次只运行一条命令，检查退出码与断点，失败就停下核实。缺材料时报告缺口，禁止根据公开结果补造。

1. `bash cloud/codex/p22/archive.sh a` 检查最初 A 的链。把 `a` 依次换成 `b c d e t fa fb fc fd g h ia ib ic id ig ih`，每次只传一个参数。程序核对固定历史提交为祖先，从 Git 对象取出当时的 P2.2 程序、结果和可选读者，仅在临时挂载命名空间覆盖对应路径。不切换分支或覆盖当前工作区。旧记录的签名和程序身份应通过当时的代码验证。
2. 最终读者的 [J](narrative-result.md) 在 `bash cloud/codex/p22/lab.sh` 后分别加 `repair-audit`、`repair-session-audit`、`repair-factor-audit`、`repair-journey-audit`。用 `release.sh repair-audit` 复核安装，`paired.sh repair-audit` 复核 J 定位与上游包，`paired.sh remaining-audit` 复核 [M](remaining-result.md)。这些脚本与下文脚本均在 `cloud/codex/p22/` 下。
3. `routing.sh audit` 复核 [K](packaging.md) 的原稿与清单对照。上述 `release.sh`、`paired.sh`、`routing.sh` 把参数末尾的 `audit` 换成 `rebuild` 可在只读材料上重建安装，逐项对照每次记录。`headings.sh audit` 用固定的历史读者重算[已见材料的排序](ranking.md)。`ablation.sh audit` 核对[过滤与标题诊断](ablation-result.md)。`cue_study.sh audit` 核对[复现代码信号](cue-result.md)。`labels.sh audit` 核对[单标签复验](label-result.md)，`labels.sh rebuild` 从头分组和逐个安装。
4. 主机有完整原保管记录时，单独用 `bash cloud/codex/p16/offline.sh inspect` 核验原试点签收与冻结状态。不得将其私有输出写入仓库。P2.2 没有重签、重新发包或解除第 38 位冻结的途径。

不要把观察、计分和复核入口混用。已封存批次仅复核或重建，不能重新采集、自动换题或把中断补成答题成功。私有目录和临时数据库都不随仓库分发。
