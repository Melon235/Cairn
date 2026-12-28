# P2.1 两端部署与恢复复验

[本次报告](../Cloud-23.md)分开记录同宿主内核间实测和待补的物理主机证明。这套协议只运送内置合成工程的冷备份，签发身份只存在于进程内。程序没有选择其他存档、账户、网络地址、历史账本或自动重试的参数。不要把原试点的私有目录、生产数据库、密钥、日志、隐藏试题或启动记录复制到任一端。

## 两端的准备

1. 由平台管理方在两个可确认的独立故障域分别准备临时 Cloud 主机。两端都按[宿主说明](../../../CLOUD.md)检出相同的已审核提交。运行 `git status --porcelain`、`git rev-parse HEAD` 和 `git ls-remote --exit-code origin refs/heads/codex/cairn-p1`，分别核对工作区与审核版本。远端前进后先确认所选部署版本，保留现有工作区。这里的离线登记不接受有意或无意混用两个版本。
2. 在各自的普通用户环境准备项目所需运行时。部署前执行 `bash cloud/codex/run.sh setup-host`、`bash cloud/codex/run.sh public` 和 `bash cloud/codex/run.sh doctor`。核实固定 Python、uv、Git、Node、dsh 版本及文件摘要、命名空间和 PostgreSQL 镜像。无固定发行物时按[公开客户机准备说明](../p20/recovery/README.md)的 `fetch`、`extract`、`verify` 顺序执行，不复制一台执行机的可写运行盘。
3. 在每端执行 `bash cloud/codex/p20/prepare_vm.sh verify`。两端只使用已核准的 70 个包和程序运行时。公开证据可先离线复算。

```bash
.venv/bin/python -B -c 'from cloud.codex.p21 import core, deploy, peer; print(deploy.verify(core.load(core.HERE/"deployment.json"))); print(peer.verify(core.load(core.HERE/"pipe.json")))'
```

4. 仓库外的根目录为 `/workspace/cairn-progress/P21/C`。目录及其子目录归当前用户所有，模式 0700，不能是链接。一次性输出路径已有内容时保留原样。本地首次排演分别使用空的 `records` 和 `pipe`。另一次独立部署的源端在其独立的主机卷准备空的 `pipe`。接收端没有证据输出卷。不能把身份或任一运行目录放入快照。全部操作在受信终端进行。

## 同宿主复验

在本次保管环境只运行已有证据的 `audit`。在空的受控主机上，依次使用下列新演练命令。每次会产生新的会话摘要与签名。不能把它们与原签名逐字节混用。

```bash
bash cloud/codex/p21/deploy.sh transfer
bash cloud/codex/p21/deploy.sh cuts
bash cloud/codex/p21/deploy.sh synthetic
bash cloud/codex/p21/deploy.sh headroom
bash cloud/codex/p21/deploy.sh schedule
bash cloud/codex/p21/peer.sh selftest
```

复算新一轮时，将五份 `records/<模式>.json` 读取为以模式名为键的字典，交给 [deploy.verify](deploy.py)，另将 `pipe/record.json` 交给 [peer.verify](peer.py)。所有输入按 [core.load](core.py) 的 `private=True` 读取。只有明确批准保存的脱敏结果才可另行公开登记。当前 `audit` 还要求与本次已提交的证据完全相同。

## 已获授权的分主机移交

- 平台管理方通过已认证、加密且禁止回放的独立管理通道，把 A 端 `bash cloud/codex/p21/peer.sh sender` 和 B 端 `bash cloud/codex/p21/peer.sh receiver` 的二进制标准输入和输出相互连接。每端读写使用两个不同的管道，保留 EOF，分离标准错误与退出状态。禁止伪终端、回显、会话录制、文件重定向、中间落盘或把协议连接到普通日志。没有批准的通道时只用 `selftest`。程序本身不开网络端口、不发起远端登录，也不接收密钥。
- 先由独立管理方核对两端节点身份、故障域和部署摘要。两端从各自的空目录重新安装。B 先核对会话、版本、A 的签名和 64 MiB 交接盘的全部字节，才启动只读磁盘上的目的机。A 核对 B 的新启动绑定并持久写入单次交接记号。A 端的源虚拟机与源执行进程退出后，外层转送进程才把签名授权交给 B。B 先持久写入单次激活记号，再请求应用。外层控制进程和管理链路此时仍须存活。
- 两端均须退出 0。源端只保留 `pipe/record.json` 的脱敏证明，交由另一位复核人执行 `peer.verify`。任何未闭合、超时、控制通道中断、签名或摘要冲突都停止，保留失败状态。一次性记号只在本次临时隔离卷内有效，两端的临时签名进程退出后不再签发。不接受旧会话重连、沿用旧盘或从中间消息补发。合成演练有故障时，确认上一次所有执行进程已终止后，另行登记全新非计费测试。
- 上述移交只覆盖合成工程记忆。物理主机丢失时的唯一执行权还需要外部单调签发与见证、不可回滚副本、真实分区与实例终止证据、独立到达记录、同版整场排演，以及与目标机对齐的故障复验。记录里固定 `physical=false`，程序不把两次启动或通道可达当作平台证明。任何这类结果均不提供真实模型发送能力。
