# 公开工程的分离式盲测

这份说明供获准在 Codex Cloud 复核的维护者使用。场景、分母和判据在 [B 阶段的选题说明](../blind-plan.md)固定。运行使用受控的 Debian x86_64、Python 3.11.16、uv 0.12.8、Node.js 24.22.3、原 dsh、Bubblewrap 和临时 PostgreSQL。没有模型接口、账户读取或真实账本写入步骤。

## 只复核脱敏数据

在仓库根目录执行 `python3 -B -m cloud.codex.p20.blind_report`。这只核对两份公开表的口径和数值一致性。`rank.csv` 每行给出模块、基础版系列、问题中是否出现 Python 路径样式、索引文件数、状态、路由、本地消息次数、两种展示的定位及封存摘要。`rank` 为一基序号，0 代表没有找到该文件。`count` 是实际可见的实现文件条数。`bytes` 是完整投影的规范编码长度，`other` 是其中非目标实现记录的规范编码长度之和。`checks.csv` 将缺陷标签的成功、断言失败和运行异常分开，控制测试单列。只对选定的标签作结论。

## 从公共材料复验

需要当前分支的非浅历史和 [Cloud 主机准备](../../../../CLOUD.md)中的公开工具缓存。在全新且与正式账本隔离的专用实例中执行下列命令。不能带模型凭据、账户状态或组织内部数据。不要把已有封存目录当作空目录使用。工作位置固定在仓库外的私有目录 `/workspace/cairn-progress/P20/C`，不加入版本控制或环境快照。

```bash
set -euo pipefail
umask 077
ulimit -c 0
.venv/bin/python -B -m cloud.codex.p20.blind.acquire
.venv/bin/python -B -m cloud.codex.p20.blind.packet
taskset -c 4 bash cloud/codex/p20/check.sh blind-smoke
taskset -c 4 bash cloud/codex/p20/judge.sh controls
taskset -c 4 bash cloud/codex/p20/check.sh blind
taskset -c 4 bash cloud/codex/p20/judge.sh score
taskset -c 4 bash cloud/codex/p20/judge.sh grade
```

1. 仅 `acquire` 使用公开下载。按 [锁定的包](wheels.json)和 [24 份源码归档](archives.json)校验。DuckDB 只用来读给定摘要的 SWE-bench Verified 分片，关闭扩展安装和自动加载。若上游更换压缩格式导致摘要改变，应停止复核，不能自动接受新摘要。源码来自 Django 项目，数据集和源码由各自上游分发，使用时需遵守其许可。
2. `packet` 仅向单题目录写入请求、当前模块的 Python 文件和清单摘要。禁止路径跳出、符号链接、额外非源码文件、其他题目的历史和 Git 对象。`blind-smoke` 使用自编问题。`controls` 只挂公开依赖，用自编包检查两个安装产物各自的缺陷、正常和跳过用例。两者均不计入正式分母。
3. `blind` 锁定整个输出目录，按预登记顺序生成新数据库、临时 Git 版本和隔离安装环境。检索及真实 dsh 只能看到这一题，答案和测试在另一侧。一次会话允许一个本地结束答复，或一次只读详情加结束答复。进程异常记录为技术失败。逐题输出独占写入，数据及父目录同步后从唯读文件计算后继摘要。再次进入时严查前缀，已完成项直接复核，不重复观察。后方有记录而中间缺页、文件半写、运行器变化或终值对不上都拒绝接续。
4. 全部 24 题已经封存且链尾一致，`score` 才可按已知归档重建输入，并和修复文件比较。`grade` 对每题的两个版本应用相同的上游测试变更。构建环境只能读取该版本的项目源码和固定公开 wheel。检查安装包所有 Python 文件与源码及实际变更范围。测试环境没有源码项目，只有待装 wheel、依赖、测试及该题的精确标签。独立环境使用 `--unshare-all`，没有 Docker、外网或项目私有目录。测试必须从安装目录导入，标签必须逐项执行，跳过、缺失、重复、依赖错误或额外测试均不能通过。控制测试在两端都须通过。
5. 每次更换判分代码保留旧尝试，另存新目录。只能处理基础设施故障，不得换题、挑选测试或重调检索。`grade` 正常结束时展示两份候选 CSV。原运行的保管者可执行 `bash cloud/codex/p20/judge.sh audit`，只读重建记录，逐字节核对已发布表。新环境的工作区身份和观察摘要可能变化，不能用新表覆盖原表。应单独记录差异并复核名次、展示内容和测试结果。复现时应使用对应提交，涉及检索和测试的文件须保持原样。

预登记和哈希链用于发现输入漂移、顺序不一致及意外损坏。控制者仍可接触公开资料和本机临时目录。链尾需与 Git 中的已发布摘要比较，不能由同一份可换掉的本地副本自行证明防回滚。真实付费试验需要组织上独立的密封出题、判分和外部见证。

## 如何解释本轮退出码

本轮原始观察的 24 题都已收齐，第 21 题基础版有一个预期缺陷测试没有失败。因此 `grade` 与 `audit` 的最后一道严格负对照检查应以 1 退出，错误为 `One or more negative controls failed`。`audit` 必须先输出 `PUBLISHED_BYTES_MATCH`，才能说明两张脱敏表与保留的运行逐字节匹配。材料不完整、字节不一致、标签缺失等错误不能按这一结果处理。`bash cloud/codex/p20/recheck.sh repeat` 可用原题的控制标签单独诊断基础版原本就通过的用例。命令不会修改判分、题面或候选。`blind_report` 只检查公开表，退出成功不代表上游负对照全部通过。
