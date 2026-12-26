# 真实工单的离线开发验收

这些工单有公开出处，由开发者自行复现和修复。程序化交接不代表两位独立工程师，也不用于估计模型效果。所有终端输入是固定的公开样例，禁止挂载已有环境文件、业务数据库、私有仓库或真实账户。

## 固定输入和判据

- **D1　Cairn 历史导入**。[原试点复核](../../Cloud-05.md)指出导入占用。使用 [b1dbf6b](https://github.com/Melon235/Cairn/commit/b1dbf6bbd41644431f00d6e6fcd07987e3e9ddf6) 的工作树，补丁见 [9c5600a](https://github.com/Melon235/Cairn/commit/9c5600af67dd073fd6e151532bd740782c092ed0)。相同提交重复导入的中位用时降低至少 30%，首次导入劣化不超过 10%。核对有效事实、来源和检索顺序。新会话必须从已安装客户端找到实际来源，识别中断的写入，重新运行不新增重复记录。
- **D2　旧文件和反斜杠**。依据 python-dotenv [变更记录 #680](https://github.com/theskumar/python-dotenv/pull/680) 所述用户行为。带末尾反斜杠、连续反斜杠、引号或正则字符的字符串通过默认 `dotenv set` 写入，另一进程用 `dotenv get` 读回，内容逐字节一致。以偶数个反斜杠结束的旧引号值不得吞掉下一行，奇数个仍能转义引号。后续键、注释、未知行和失败时的原文件保持完好。另验双引号旧值、多行文本及显式不加引号的兼容性。
- **D3　空值查询**。依据 python-dotenv [#700](https://github.com/theskumar/python-dotenv/pull/700) 和 [#663](https://github.com/theskumar/python-dotenv/pull/663) 的公开行为描述。已定义空字符串、空白后接行内注释、空引号都输出一个换行并返回 0。缺失键和只有名称的未赋值键不能误报成功。无空格的井号、引号内的井号和普通值保持原义。读取不修改文件。写入、更新和删除操作通过实际命令并跨进程核对。

D2 和 D3 共用 [python-dotenv 1.2.2](https://github.com/theskumar/python-dotenv/tree/36004e0e34be7665ff2b11a8a4005144f76f176d) 的发布源码。两项各自保留有针对性的错误版本和回归检查。根据公开发行说明和基线自行实现补丁。保留[上游许可](patches/LICENSE)。这里不处理 Windows 特定行为。每次执行用全新目录离线构建 wheel，在源码目录外安装。用 Linux 的已安装 CLI、新进程及原项目回归测试验收。

另用 [sqlite-utils 3.38](https://github.com/simonw/sqlite-utils/tree/9d7da0606e98713896bbc9fc885a5b0cd54ac2fd) 检查 P2 候选材料可构建性。要求独立重建三次、核对安装位置、真实数据库读写及升级，并验证错误入口和破坏存量数据的版本会失败。这一公开演练消耗过的题目不得进入正式样本。独立出题、封存和外发许可仍需单独落实。

## 材料来源

[清单](materials.json)固定两个工程的发行包、提交、入组文件的 Git 对象摘要、依赖 wheel 和 SHA-256。只取公开源码、构建清单及原测试。未带原仓库的 Git 历史、未来提交、工作流和发布后的答案。python-dotenv 发行版把四个文档符号链接展开，并补入构建元数据，均不在输入中。sqlite-utils 的发行包缺少五份测试输入，按同一提交补入。发行包和依赖从公开 PyPI 下载。缺失的测试输入取自 GitHub 对应提交。编译原有测试扩展所需的头文件来自 [SQLite 3.47.0](https://www.sqlite.org/2024/sqlite-amalgamation-3470000.zip)，同时固定压缩包及头文件摘要。不上传工单或补丁。

在 Cloud 根仓库运行 `python3 -IB cloud/codex/p17/tasks/materials.py --download` 准备一次。后续去掉 `--download` 可纯离线复核，拒绝未知文件、摘要不符或符号链接。依赖存放于仓库外的 `/workspace/cairn-p17-input`，只包含清单内的公开材料。

`dependency_cutoff` 单独限定每个项目的 wheel 发布上界，`source_published` 是所选源码发行包的实际发布时间。下载时按完整文件名、SHA-256 和 PyPI 发行时间核对。两个项目各有 24 个 wheel，不共享安装目录。所有依赖和压缩包留在仓库外。

## 在已配置的 Cloud 主机复跑

工作目录为 `/workspace/Cairn`，依赖 [CLOUD.md](../../../../CLOUD.md) 中的 Linux x86-64、Python 3.11.16、uv 0.12.8、Node.js、dsh、Git、Bubblewrap、Docker 和 PostgreSQL 镜像。编译 SQLite 测试扩展另需系统 GCC。先核对材料，再依次执行以下步骤。每一步完成后检查退出码 0 和 `CLEAN`。仅选 CPU 的测量不会创建数据库或发送模型请求。请保留每次失败结果，禁止放宽上游超时。

```bash
python3 -IB cloud/codex/p17/tasks/materials.py
cpu=$(bash cloud/codex/p17/check.sh placement)
taskset -c "$cpu" bash cloud/codex/p17/tasks/run.sh integrity
taskset -c "$cpu" bash cloud/codex/p17/tasks/run.sh baseline
taskset -c "$cpu" bash cloud/codex/p17/check.sh discovery
taskset -c "$cpu" bash cloud/codex/p17/check.sh handoff
taskset -c "$cpu" bash cloud/codex/p17/tasks/run.sh acceptance
taskset -c "$cpu" bash cloud/codex/p17/tasks/run.sh readiness
taskset -c "$cpu" bash cloud/codex/p17/check.sh line
taskset -c "$cpu" bash cloud/codex/p17/check.sh retrieval
taskset -c "$cpu" bash cloud/codex/p17/check.sh transfer
```

- [公开源码的构建和验收](run.py)只接收经过清单核验的文件。构建和安装测试分用断网的 Bubblewrap 实例，不挂载 Cairn 源码、凭据、Docker 或数据库服务。核对 wheel 内的源文件集合、逐字节内容和安装导入位置。上游测试在源码目录外运行，要求没有失败和跳过。
- `integrity` 仅在临时副本测试篡改、缺失、多余文件、符号链接、硬链接、错误入口和路径穿越等情况。未通过核验的材料不交给安装器。
- `baseline` 的外层成功表示复现了预期的 6 项新增失败。基线、[补丁](patches/)全量版、两份单工单版和四份缺失单项的版本，均跑 219 项上游测试和同一组 [8 项验收](contract.py)。外层逐一核对具体失败清单，包含两种引号参数。各项改动只在临时副本应用，不向上游提交。
- `discovery` 与 `handoff` 用新安装的 Cairn、隔离的 PostgreSQL 和独立进程。项目源码只供 Git 和静态分析读取。接手程序只接收绑定路径和工单标识。它通过 MCP 找来源、复核提交回执和规则版本。仅允许应用已审核摘要对应的固定文件补丁，不执行记忆里的指令。补丁并非接手人独立写出。
- `readiness` 要求独立重建三次、wheel 摘要相同、每次通过 1,011 项上游测试。[订单流程](orders.py)依次验证插入、存量数据迁移、重复 upsert、备份恢复和导出。遗漏入口与改坏旧数据必须分别返回 `ENTRY` 和 `MIGRATION`。
- [四轮演练](line.py)使用相同公开脚本和真实 dsh。每轮采用当前公开输入、前轮实际产物和新的 HOME。N 卸载插件且不传入数据库配置。G/B 分别在自己的工作区导入历史，B 额外执行隔离的最小测试及声明核验。三组交付的累计摘要都必须等于 `readiness` 的 `REBUILT` 摘要。第三方应用的实际执行在另一隔离环境。动态 CLI 声明无法由静态分析确认的案例单列，预期 `INCOMPLETE`。
- [检索诊断](retrieval.py)和[追加问题](transfer.py)只测给定查询下的目标文件排名。输出 `0/4` 表示展示四个实现文件，其中没有预定目标。`0/0` 表示没有展示实现文件。精确符号对照使用已知标识，不能作为未知任务成绩。

[安装验收表](wheels.csv)记录各变体的 wheel 摘要和安装后结果。[逐题排名表](search.csv)中，`development` 对应 `retrieval.py` 的五个开发问题。每题的两个目标按代码声明顺序记录。`transfer` 对应 `transfer.py` 各项目的第 1 至 4 个问题。它们每题只有一个目标。排名从 1 开始，0 表示没有展示该目标，空列表示不存在第二个目标。分别比较原查询、词表、已知命令和两者组合。追加问题另有精确符号对照。

## 另行复测 MCP 接口超时

[原验收](../../../../tests/integration/dsh_release_case.py)在当前 Cloud 主机上会因冷启动耗尽 3 秒共享预算。下面两个入口分别构建并安装独立的对照和候选 wheel，复用同一公开接口案例，各执行 5 次。每次调用都是新会话，不补跑失败样本。两次观察都成功、原产品断言全部通过，且报告的耗时之和不超过 3,000 毫秒，才计为按时通过。旧版超时会导致该组退出非零。先确认上次临时数据库已经清理，再启动下一组。

```bash
cpu=$(bash cloud/codex/p17/check.sh placement)
taskset -c "$cpu" bash cloud/codex/p17/check.sh interface-stock
taskset -c "$cpu" bash cloud/codex/p17/check.sh interface-candidate
```

[打包步骤](variant.py)只在隔离工作进程的临时构建目录应用[候选改动](worker.patch)，对构建前、构建后及真实安装位置的文件分别核对 SHA-256。两个版本都从源码生成带哈希校验的字节码。现有仓库、默认 wheel、dsh 插件和旧试点的工作程序均不改变。

实验版本限 Linux 和本项目固定的 MCP SDK。每个清单探针在没有载入项目的单线程解释器中初始化一次 SDK，然后通过 `fork` 创建单独的服务进程。客户端、服务端通过本地套接字对使用 SDK 的逐行 JSON-RPC 传输。仅服务进程在关闭额外文件描述符并清空环境后加载工作区代码。不会跨探针或跨任务共享进程。原隔离层、资源上限、分页检查、协议、工具结构摘要和总超时仍生效。子进程异常退出时不接受结果。

[候选专项检查](../../../../tests/integration/p17_metadata.py)核对真实工具清单和全部输入结构、双页清单、重复工具、游标循环、缺失项目、服务异常退出和耗尽预算。部署到任何新的正式实验前仍需独立审核进程边界、固定 SDK 和平台版本、重新登记完整构建。不能将这个差异文件应用到已登记的工作区。
