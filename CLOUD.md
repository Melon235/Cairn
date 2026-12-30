# 在 Codex Cloud 接手 Cairn

从 [Melon235/Cairn 的 codex/cairn-p1 分支](https://github.com/Melon235/Cairn/tree/codex/cairn-p1) 开始。`main` 没有这组改动。GitHub 用于保存每个阶段的提交。后续开发和实验只在 Codex Cloud 进行，不用 GitHub Actions 跑实验。

## P2.4　检索准确性与交付验收

[综合评估和准入建议](cloud/codex/P2.4-validation.md)分开报告首版失败、换工程后的修订确认、历史回归和 96 份交付的安装验收，其中包括应当停手的场景。仅支持显式选用[首版导航](docs/navigation.md)或[长报告修订版](docs/reports.md)。默认入口保持原状。未调用付费模型，P1.5 第 38 位继续冻结，真实校准仍为 **HOLD**。

在已配置的 Cloud 主机运行 `bash cloud/codex/p24/review.sh review`。退出 2 且返回 `HOLD` 和 `authorized=false` 表示公开证据匹配。`bash cloud/codex/p24/review.sh plan` 仅提供存档费用情景，成功退出 0。遇到退出 1 或无有效结果时停止。见[复核步骤](cloud/codex/P2.4-replay.md)。

## P2.3　四组离线排演与真实校准准入

[综合评估与准入检查](cloud/codex/P2.3-validation.md)汇总本轮。8 位校准与 64 位正式排演使用不同工单、真实 dsh 工具和固定的断网脚本。没有真实模型成绩。旧 P1.5 仍为 37 份关账、第 38 位缺签收并冻结，禁止续跑和补发。默认检索路径未改，真实校准为 **HOLD**。

在已有 Cloud 工作区中执行以下任一只读检查。无需私有工单、试验日志、API 密钥或数据库。检查程序按当前归档的版本、签名和计数核对公开证据，不会派发位置。

| 命令 | 如何读结果 |
|---|---|
| `bash cloud/codex/p23/review.sh review` | 退出码 2 和 `HOLD` 表示证据匹配，真实调用仍未准入。退出码 1 表示校验失败 |
| `bash cloud/codex/p23/review.sh plan` | 退出码 0 表示成功读取送审方案及存档价格情景。不得据此发送请求 |
| `bash cloud/codex/p22/public.sh public` | 运行项目公开回归测试。按本轮环境绑定 Node 并回收本轮子进程 |

- [预登记](cloud/codex/Cloud-38.md)、[项目来源](cloud/codex/Cloud-39.md)、[工单封存](cloud/codex/Cloud-40.md)、[四组接入](cloud/codex/Cloud-41.md)、[普通测试工具](cloud/codex/P2.3-public.md)、[同会话编辑复测](cloud/codex/P2.3-editing.md)。
- [机制预登记](cloud/codex/Cloud-42.md)、[比较器修正](cloud/codex/Cloud-43.md)、[检索与历史对照](cloud/codex/Cloud-46.md)、[整包排序复算](cloud/codex/P2.3-ranking.md)。
- [数据库就绪](cloud/codex/Cloud-44.md)、[计数与中断](cloud/codex/Cloud-45.md)、[双机恢复](cloud/codex/P2.3-recovery.md)、[实收迁移](cloud/codex/P2.3-transfer.md)。两端位于同一物理宿主。
- [交付预检](cloud/codex/P2.3-preflight.md)、[单次执行约束](cloud/codex/Cloud-47.md)、[校准复判](cloud/codex/Cloud-48.md)、[逐轮断点](cloud/codex/P2.3-rounds.md)、[正式排演结算](cloud/codex/Cloud-49.md)。

原保管机可用 `bash cloud/codex/p23/trial.sh audit-e` 或 `bash cloud/codex/p23/trial.sh audit-f` 只读验签。私有资料不随 Git 分发。无需为复核重新创建或重跑试验。

## P2.2　检索、接续与成品验证

[综合复盘](cloud/codex/Cloud-37.md)与[接入说明](docs/continuity.md)。可选读者随项目 wheel 安装。未改变默认读者、旧试点或真实服务。第 38 位继续冻结。以下入口都不能启动推理。

- [A 长报告](cloud/codex/Cloud-27.md)、[B 跨会话](cloud/codex/Cloud-28.md)、[C 记忆使用与四组对照](cloud/codex/Cloud-29.md)、[D 成品验收](cloud/codex/Cloud-30.md)、[E 工程首测](cloud/codex/Cloud-31.md)均保留原始判定。原保管主机运行 `bash cloud/codex/p22/archive.sh` 加 `a`、`b`、`c`、`d`、`e`、`t`、`fa`、`fb`、`fc`、`fd`、`g`、`h`、`ia`、`ib`、`ic`、`id`、`ih` 或 `ig`，临时只读挂载相应版本复算。需要完整 Git 历史和对应断点，不更改工作树。
- [T 传输修复与复验](cloud/codex/Cloud-32.md)、[F 修订版与重验](cloud/codex/Cloud-33.md)、[G 新文件盲测](cloud/codex/Cloud-34.md)、[H 四轮接续](cloud/codex/Cloud-35.md)和 [I 换题与排序修订](cloud/codex/Cloud-36.md)分别登记。[J 叙述与查找回归](cloud/codex/p22/narrative-result.md)和 [M 新工单](cloud/codex/p22/remaining-result.md)共用最终程序，保留全部中断。[K 打包清单对照](cloud/codex/p22/packaging.md)另行复核选址假设。[L 单独安装每个上游测试](cloud/codex/p22/label-result.md)复核真实历史基准。[四版排序](cloud/codex/p22/ranking.md)与[过滤和标题对照](cloud/codex/p22/ablation-result.md)只用已见工单。[复现代码信号](cloud/codex/p22/cue-result.md)仅在离线研究目录试验。开发复例、受控变体和新题分开统计。复核入口与环境条件见各阶段报告。
- 在已按下文配置的 Cloud 主机按序运行，临时数据库一次只启动一套。用 `bash cloud/codex/p22/public.sh public` 复跑原有公开检查，外层仅回收本次运行的子孙进程。当前复核见[保管与复算](cloud/codex/p22/review.md)。仓库与提交不含私有材料，禁止为补齐成绩重派已留意图的会话。
- 当前准入为 **HOLD**。在准备好的 Cloud 环境用 `bash cloud/codex/p22/review.sh review` 断网复核公开证据，返回 2 表示仍未获准。`bash cloud/codex/p22/review.sh plan` 返回 0 时只能说明[下一步建议及费用](cloud/codex/P2.2-validation.md)可以复算。输入或材料不符返回 1。

## P2.1 断网工程验收

[阶段 A](cloud/codex/Cloud-21.md)封存六条新工程与两道单轮校准练习。按[观察前固定的条件](cloud/codex/p21/protocol.md)区分排演和正式计分。仅在保管原封存材料的 Cloud 主机用 `bash cloud/codex/p21/check.sh audit` 复核三种构建、新装和升级。公开仓库只有签名摘要和验收程序，不含隐藏内容。禁止用相同工单申请付费正式计分。

[阶段 B](cloud/codex/Cloud-22.md)复核了固定的 `handoff` 和 180 次真实 dsh 本地会话。长报告存在漏检。持有原始材料的主机可用 `bash cloud/codex/p21/review.sh audit` 核对记录。仅有公开仓库时运行 `.venv/bin/python -B -c 'from cloud.codex.p21.metrics import verify; print(verify()["results"]["local_threshold"])'` 复算门槛。

[阶段 C](cloud/codex/Cloud-23.md)在不同 Linux 内核和磁盘之间冷恢复，另用独立进程检查接管与防重。按[分端部署说明](cloud/codex/p21/deployment.md)区分同宿主复验与独立目标机验证。原保管主机只读运行 `bash cloud/codex/p21/deploy.sh audit` 和 `bash cloud/codex/p21/peer.sh audit`。

[阶段 D](cloud/codex/Cloud-24.md)用预先封存的脚本回复完成 6 位单轮练习、72 位四轮排演及两次成品判定。保管主机用 `bash cloud/codex/p21/checkpoint.sh exercise` 核对签收断点，`bash cloud/codex/p21/dress.sh audit` 从原始交付重建成品，`bash cloud/codex/p21/rollover.sh audit` 复核脱敏摘要的虚拟机断电恢复。以上均无付费模型启动权。

## P2.1 真实模型验证准备

[最新准入结果](cloud/codex/Cloud-25.md)为 **HOLD**。运行 `bash cloud/codex/p21/ready.sh review` 在断网环境复核 A 至 D 的公开证据，返回 2。`bash cloud/codex/p21/ready.sh plan` 复算[六位非计分校准方案](cloud/codex/P2.1-calibration.md)与预算，返回 0 仅表示建议可复算。材料或参数异常返回 1。这两个入口均无法发包、查询余额或授权旧试点。独立目标机、外部签发、全新独立任务及单独许可尚未齐备。

**前一版准备记录。** [验证方案和费用表](cloud/codex/P2.1-validation.md)与[离线准入结果](cloud/codex/Cloud-20.md)单独保存。用 `bash cloud/codex/p20/p21.sh review` 只读核对公开证据。当前应输出 `HOLD` 并返回 2。若材料不符，应输出 `INVALID` 并返回 1。两者均无启动权限。用同一脚本的 `design` 和 `costs` 分别检查未分配任务的顺序和峰价情景。这三个模式无账户查询、推理或恢复入口。原第 38 位继续冻结。

## P2.0 离线开发与验证

[阶段 A](cloud/codex/Cloud-16.md)引入[首次接手和记忆核对](docs/first-contact.md)。在准备好 P1.7 公共输入的 Cloud 主机上逐次运行 `bash cloud/codex/p20/check.sh` 加 `edges`、`opening` 或 `regression`。用 `python3 -B -m cloud.codex.p20.quality` 复算分语言和分组结果。新版本独立选用，原 P1.5 批次继续冻结，禁止从第 38 位重发或跳至第 39 位。

[阶段 B](cloud/codex/Cloud-17.md)用[独立 dsh 客户端](docs/dsh-first-contact.md)核对实际展示、详情和辅助验证。用 `bash cloud/codex/p20/check.sh` 加 `client-smoke`、`client-guards` 或 `client` 做断网复验。用 `python3 -B -m cloud.codex.p20.client_report` 核对脱敏计数。[下一阶段的选题与判据](cloud/codex/p20/blind-plan.md)在看到检索成绩前登记。

[阶段 C 的首轮盲测](cloud/codex/Cloud-18.md)保留 Django 24 题的首次观察、双版本独立安装和上游缺陷对照。只复算脱敏结果时运行 `python3 -B -m cloud.codex.p20.blind_report`。完整复验须签出这份报告对应的提交，并按[隔离步骤](cloud/codex/p20/blind/README.md)操作。后续检索代码发生变化会触发版本拒绝，禁止用新成绩覆盖原始记录。

[阶段 C 追加盲测](cloud/codex/Cloud-18b.md)保留 Django 复例和另六个项目的 24 个新位置。按[复验说明](cloud/codex/p20/follow/README.md)重建，或用 `python3 -B -m cloud.codex.p20.follow.review` 复算已发布的两张表。另用 `bash cloud/codex/p20/bridge.sh verified` 在临时项目检查 G 与 B 的长问题展示和验证权限。报告模式需要宿主明确开启，不能用于原批次。

[阶段 D 与总评](cloud/codex/Cloud-19.md)记录了三次安装、不同内核之间的存档恢复、旧机复活、克隆、竞争接管和合成预算边界。按[隔离演练说明](cloud/codex/p20/recovery/README.md)准备公开运行时，再执行 `bash cloud/codex/p20/recover.sh` 加 `preflight`、`memory`、`cuts`、`synthetic`、`headroom` 或 `schedule`。各虚拟机共用一台 Cloud 物理宿主。未验证不同物理故障域，不能据此恢复正式试点。

## P1.8 开发验收

[阶段 A](cloud/codex/Cloud-12.md)提供[可选的双语本地检索和交接](docs/guided-recall.md)。安装复验逐组执行 `bash cloud/codex/p18/check.sh` 加 `reference`、`candidate`、`review`、`compat` 或 `boundaries`。命令需要 P1.7 的公开材料。可以单独运行 `python3 -B -m cloud.codex.p18.quality` 复算已公开的 120 题结果。新入口不改变原 dsh 试点。

[阶段 B](cloud/codex/Cloud-13.md)在[独立测试入口](cloud/codex/p18/README.md)验证签名进程和落盘副本。按顺序运行 `witness`、`controls`、`recovery`、`preflight`。原正式数据库、原签发身份、原账本均不挂载。见证进程可单独替换，整台主机失效后的恢复仍需外部验证。

[阶段 C](cloud/codex/Cloud-14.md)新增六个应用、四轮版本和 24 个单故障对照。按[工程库复验说明](cloud/codex/p18/tasks/README.md)准备公开材料，分别检查构建、新装、存量升级和断网客户端交付。仅需核对汇总时执行 `python3 -B -m cloud.codex.p18.tasks.review`。本轮题目及答案已公开，应排除在正式计分样本之外。

[阶段 D 与综合评估](cloud/codex/Cloud-15.md)记录了原主机三场和[三份干净安装](cloud/codex/p18/clean/README.md)各自一场 72 位断网排演。用 `python3 -B -m cloud.codex.p18.series` 复算原主机结果，按[复验说明](cloud/codex/p18/README.md)核对两组数据。P1.5 正式试点第 38 位仍冻结，原启动权已使用。[P2 正式验证建议](cloud/codex/P2-validation.md)列出了正式验证前的封题、跨主机防重与费用授权要求。

## P1.7 开发验收

在本机重新打包安装并检查 CLI、MCP、打包入口、升级和恢复，运行 `bash cloud/codex/p17/check.sh product`。详见[阶段 A 记录](cloud/codex/Cloud-08.md)和[操作说明](docs/installed-acceptance.md)。P1.7 使用独立入口，原登记的源码检查只覆盖原范围。后续正式验证需另外固定包含新增子包的完整源码与安装产物。

历史导入的新入口见[阶段 B 记录](cloud/codex/Cloud-09.md)和[使用说明](docs/history-index.md)。用 `bash cloud/codex/p17/check.sh index` 测试中断和故障。另有 `profile`、`benchmark`、`scale` 分别测原实现分项、真实 Cairn 源码和合成大工程。计时任务应独占主机，等待每次退出 0 和 `CLEAN` 后再执行下一项。

[阶段 C](cloud/codex/Cloud-10.md)用断网回环和本机独立签名进程检查接管及预留。依次运行 `bash cloud/codex/p17/check.sh limits`、`bash cloud/codex/p17/check.sh preflight` 和 `bash cloud/codex/p17/check.sh stress`。整批验收需要同一次运行的 `FENCED`、`VERIFIED`、`CLEAN` 和退出码 0。跨实例恢复仍需另外验证。禁止把演练断点用于正式发送。

[阶段 D 与综合评估](cloud/codex/Cloud-11.md)包括真实工单、安装测试、四轮脚本验收及[可选中文检索](docs/history-terms.md)。[公开材料与命令](cloud/codex/p17/tasks/README.md)说明如何核对上游输入、独立构建并检查正反例。仅使用公开数据与断网测试。参见 [P2 正式验证建议](cloud/codex/P2-readiness.md)了解缺失的权限和证据。P1.7 的提交和报告不启动任何正式批次。

## 当前试点状态与 P1.6 离线复核

P1.5 的唯一启动已消耗。37 个位置已签收，第 38 个位置保留开放租约，后续 34 个位置未启动。保留 `STARTED.json` 和原账本。见[部分结算](cloud/codex/Cloud-04.md)、[独立重判](cloud/codex/Cloud-05.md)和 [P1.6 排查与恢复边界](cloud/codex/Cloud-06.md)。

在已配置的 Cloud 主机运行下列离线命令。`test` 只用合成数据和临时身份。`inspect` 仅适用于仍有原始证据的主机，成功时仍应显示 `FROZEN`。均不需要模型凭据。

```bash
bash cloud/codex/p16/offline.sh test
bash cloud/codex/p16/offline.sh inspect
```

全排程压力测试另用本机 Docker 和已缓存的 `postgres:17.8-alpine`。运行 `bash cloud/codex/p16/stress.sh`，等待 `VERIFIED`、`CLEAN` 和退出码 0。72 个位置都使用真实 dsh 和本地脚本响应，临时账本与原批次隔离。首次完整演练约 92 分钟。详见 [Cloud-07 故障注入与正式恢复评估](cloud/codex/Cloud-07.md)。

## 可直接发给 Cloud 的第一条消息

```text
请在当前 Codex Cloud 环境接手 Melon235/Cairn。先核对远端和 codex/cairn-p1 分支，阅读 CLOUD.md、evaluation/development/flash/P1.md 和 construction/trial/PLAN.md（相对于 P1.md）。按下文从公开复核开始，确认 Cloud 的隔离能力，复核之前的 MCP 接口超时，再做 Yard 和完整离线验收。保留失败记录、3 秒共享预算和全部隔离要求。每完成一阶段就提交并推送到 codex/cairn-p1，核对远端 SHA，不改变 main、不开自动任务。只在 Codex Cloud 工作，项目只用官方 DeepSeek Flash，离线阶段不用密钥、不发模型请求。不要把旧私钥、凭据、启动许可或原始日志带进仓库。先交付 Cloud 环境差异、通过和未通过项、阶段提交链接。付费前按本文迁移授权和账本，重核未消耗额度，不能通过重建环境重置预算。遇到确需我授权的变化先说明。
```

## 配置和安装

在 Codex 的 `Work in → Cloud` 选择或创建专用环境，关联 `Melon235/Cairn`。如果设置时默认签出 `main`，在干净的仓库根目录执行下列命令。已有本地同名分支时切换过去，检查差异，只做快进更新。若有未保存改动或分叉，先保留现场。不要强推、重置或把本机开发历史合并进来。

```bash
git fetch --no-tags origin refs/heads/codex/cairn-p1:refs/remotes/origin/codex/cairn-p1
git switch codex/cairn-p1
git merge --ff-only origin/codex/cairn-p1
git rev-parse HEAD origin/codex/cairn-p1
```

两行 SHA 应相同。若单分支检出无法自动创建跟踪分支，首次可用 `git switch -c codex/cairn-p1 origin/codex/cairn-p1`。只需准备一次依赖。仓库根目录的 **Install script** 可使用下列命令。初次先不添加模型凭据、生产 DSN 或外部模型域名。

```bash
bash cloud/codex/run.sh setup
```

- 基础环境需要 Linux、Bash、Git、Make、Python 3 和 venv、Node ≥22。脚本使用 uv 0.12.8、Python 3.11.16 和根目录 `uv.lock` 安装到 `.venv`。如果缺少 uv，使用专用缓存中的小型虚拟环境安装。
- 完整宿主环境改用 `bash cloud/codex/run.sh setup-host`。这也会做基础安装。按 [dsh 依赖锁](cloud/codex/package-lock.json) 在仓库外安装 `@deepseek-ai/dsh@0.2.2-rc.1`，禁用 npm 安装脚本。需要 npm 和 Node ≥24.9，交互 shell 与 `/usr/local/bin:/usr/bin:/bin` 需解析到同一版本。已有受信宿主时可只做基础安装，另设绝对路径 `DSH_BIN`。不要覆盖个人 dsh profile。
- 完整检查还需要能创建用户与网络命名空间的 Bubblewrap、Cloud 虚拟机内的 Docker Unix socket 和 `postgres:17.8-alpine`。镜像未缓存时在环境准备环节执行 `docker pull postgres:17.8-alpine`。可通过 `CAIRN_BWRAP` 指定仓库外的可信二进制文件，通过 `DOCKER_HOST` 指定本机 Unix socket。测试创建一次性 PostgreSQL，结束时自行停止。
- 按需开放 GitHub、包管理器以及下载解释器或容器镜像所需的域名。缓存好依赖再做离线检查。确认设置报告后发布环境，使用该环境开始新任务。仓库更新后复查分支和缓存。参见 [Codex Cloud 环境设置](https://learn.chatgpt.com/docs/environments/cloud-environments)。

## 已发布的 Debian Cloud 环境

这个镜像已在仓库外准备 `/workspace/.cairn-p1/home` 与和系统逐字节相同的 `/workspace/.cairn-p1/bwrap`。恢复旧快照后先核对分支并快进到已审核的提交。直接用仓库内的 [host.sh](cloud/codex/host.sh) 代替旧快照的四模式入口。需要普通账号可创建嵌套用户和网络命名空间、使用本机 Docker socket，且安装了 systemd-socket-activate 和 systemd-socket-proxyd。若命令沙箱限制这些能力，按平台流程申请在云主机执行，禁止关闭隔离。

```bash
cd /workspace/Cairn
bash cloud/codex/host.sh smoke
# 逐项运行，示例
bash cloud/codex/host.sh interface
```

其余模式与下方 run.sh 相同。只有 setup 与 setup-host 使用包源网络。离线主控挂载只读源码、依赖、同一份 Node 及经过比对的 Bubblewrap，用新的 HOME 和网络命名空间。public 不挂 Docker。smoke 先跑 doctor，再经本次容器专用的 Unix socket 中继访问 VM 的 127.0.0.1 随机端口，执行 PostgreSQL 查询并测内层隔离。interface、yard、offline 在使用各自临时库前也跑此探测。中继仅转发本次 PostgreSQL 端口，不转发任意地址。候选进程另建网络和挂载命名空间，拿不到中继、Docker、主控 HOME 和日志。

每次离线命令打印独立的 Cloud 私有临时目录。退出后在同一机器上检查 `controller.log` 及对应阶段文件，阶段失败也保留日志。只导出脱敏统计。目录不随 Git 或环境刷新保存，禁止打入快照。命令强制中断后核对带 `org.cairn.test=flash-offline` 标签的容器，只清理本次创建的资源。

## 在 Cloud 里分步核验

从仓库根目录手动执行[迁移入口](cloud/codex/run.sh)。每行可独立执行。`public` 可在安装基础依赖后先跑。后续四行需要完整宿主。没有一条会申请付费许可、调用付费入口或写正式记忆。

```bash
bash cloud/codex/run.sh public
bash cloud/codex/run.sh doctor
bash cloud/codex/run.sh interface
bash cloud/codex/run.sh yard
bash cloud/codex/run.sh offline
```

| 步骤 | 要保留的证据与判断 |
|---|---|
| `public` | `make verify-dsh-public` 的退出状态和各套件计数。核对 420 次归档判断，其中复用 375、重定位 40、重查 5。浅克隆可运行。 |
| `doctor` | [预检](cloud/codex/doctor.py)输出当前提交、108 份冻结材料、两个历史提交及其 Python 对象、Node 版本、dsh 指纹、实际隔离启动和镜像情况。它会列出与原冻结环境的差异。预检通过只代表可继续离线复核。 |
| `interface` | 真实 dsh 脚本回环中两个探针均返回 `OBSERVED`，共享 3,000 ms。127 和 128 个模块获准，129 被拒。旧环境曾录得 3,004 ms 和 3,006 ms 超时。若重现，保留日志，区分依赖导入、握手与查询成本，禁止延长验收预算掩盖超时。 |
| `yard` | 24 份完整参考通过、24 份只覆盖公开样例的实现均被隐藏输入识别、两类附加控制通过。核对 12 个连续回环位置、首次断连恢复、64/65 次变更边界。 |
| `offline` | 全量宿主套件与独立事实检查均成功，`audit.py --full-run` 仅从本次日志重算。首步计时去掉 10 对预热，100 对正式样本额外耗时中位数 ≤500 ms、P95 ≤1,200 ms。缺测或整套失败时保留已测数据并报告缺口。 |

宿主日志写入脚本打印的私有临时目录，`offline` 成功时另有 `audit.json`。原始日志可能含路径、环境或任务正文，不提交。先把无敏感数据的失败原因、计数和时间写入阶段报告。`doctor` 遇到运行时变化会提示。源文件或历史对象缺失时，仍可分别做可用的离线诊断，不能签发付费准入。若缺少 Docker 或命名空间，保留 `public` 的结果，先在 Cloud 解决隔离问题，不能裸跑候选代码、挂载宿主私有文件或切换执行平台。

浅克隆缺少 [E08](evaluation/development/flash/behavior.py) 的两个公开版本时，在准备环节补齐公开分支历史。`verify-dsh-history` 依赖另存的 106 个旧提交，公开复核使用归档投影，勿为此引入私有历史。

```bash
if [ "$(git rev-parse --is-shallow-repository)" = true ]; then
  git fetch --no-tags --unshallow origin refs/heads/codex/cairn-p1
fi
```

## 真实试点的迁移边界

[阶段记录](evaluation/development/flash/P1.md)记载迁移前的工程数据。[P1.5 快照](https://github.com/Melon235/Cairn/commit/5900bfbb1d956954ef82e3f5f1320ef44995b1a8)仅交付试验实现及[预注册方案](evaluation/development/flash/construction/trial/PLAN.md)。迁移交接时真实请求为 0，会话为 0，支出为 0 美元。校准结果不能用来声称插件提高了构建成功率。

1. 保留[原始协议](evaluation/development/flash/construction/trial/protocol.json)及其规范化摘要 `10d091cf6463681338e140c9bcbff6092cb7df2e7b95968df3aa401548a20f7c`。原记录使用 Node 22.22.2。Cloud 按 dsh 声明的版本准备，运行时字段即使只改变 Node 版本也会触发 `protocol.verify` 拒绝。新建 Cloud 版本的预注册，逐项说明解释器、沙箱、宿主和必要源码变化，不覆盖旧记录。确认三组干预、工单、隐藏判分、顺序、模型、费用和停止规则。先完成离线复核，再提交公开的差异说明和新摘要。
2. [现有入口](evaluation/development/flash/construction/trial/runner.py)将私有目录、许可摘要、签名公钥、离线证明与运行时绑定。不可在 Cloud 复用旧签名私钥或复制本机的 dsh 凭据。用 Cloud 专用的身份与持久化私密账本，重新绑定验收回执，在新环境中先做断连与恢复演练。不得关闭签名、隔离或余额校验。不能保证账本连续时暂停真实运行。
3. 离线阶段不要添加任何 DeepSeek 密钥。真实阶段之前再验证仅限 `api.deepseek.com` 的 HTTPS 凭据路径、代理与原有 TLS 检查是否兼容。现有代码要求由 dsh 托管的凭据文件，拒绝直接注入 `DEEPSEEK_API_KEY`。Cloud 网络密钥的占位符机制需要单独验证。密钥不进对话、Git、构建快照、日志或任务视图。没有安全兼容路径时先报告具体障碍。
4. 仅官方 `deepseek-flash`，关闭思考，不用其他模型判分。只发送已批准的合成工单、可见项目和受控工具结果。三组为原生 dsh、词法记忆、词法记忆加验证。6 条需求线 × 4 轮 × 3 组，72 个位置。仅首请求无 HTTP 状态、无用量且无工具结果时可重试，每位置最多一次，全程至多 6 次，合计不超过 78 个会话、10 美元。每次请求前按最坏费用持久化预留，失联按完整预留计。核对最新费率及既有账本，不因换环境或重开会话重置额度。正常答错和产品失败继续计入分母，保留失败树。若需扩展授权范围，先说明变化并取得授权。
5. 发布结果前用 [recount](evaluation/development/flash/construction/trial/recount.py) 的 `--regrade` 在隔离环境逐条复算。主比较按需求线，以第 4 轮每组 6 条的严格发布数计。另报成品行为、局部通过但成品失败、首次尝试敏感性、完整耗时、每次成功发布的成本和未核实上界。不能把 72 个位置解释成 72 个独立项目。

## 每阶段保存到 GitHub

按公开复核、宿主复核与修复、Cloud 预注册、实际测评与复算分别记录进度。每阶段提交实现及脱敏报告，写清提交基线、环境差异、实际执行命令、通过数、失败数、跳过项、剩余问题和累计费用。发布前核对仓库、目标分支及待提交文件。只暂存明确批准的路径。排除凭据、私钥、试点许可、个人日志、未经审查的回执和原始输出。每阶段在 Cloud 内分别提交和推送，禁止强推。已有更新时先保留双方改动并复核。只读权限或分支保护阻止推送时报告本地提交和具体原因。

```bash
git diff --cached --check
git diff --cached --stat
# 核对暂存内容，完成该阶段的 git commit 后再执行下列三行。
git push origin HEAD:refs/heads/codex/cairn-p1
git rev-parse HEAD
git ls-remote --heads origin refs/heads/codex/cairn-p1
```

核对本地和远端提交号一致，向项目负责人交付该阶段的 GitHub 提交链接。
