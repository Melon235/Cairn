# P1.8 公开工程库

这批工单用于开发和验收。题目、参考实现、测试和故障版本全部公开。不得将它们或同一修复的变体用于正式计分。所有示例均使用公开数据。禁止提供环境配置实件、真实账户、工程数据库或其他团队的私有代码。

## 材料

沿用 [P1.7 材料](../../p17/tasks/README.md)的 python-dotenv 1.2.2 与 sqlite-utils 3.38。另加 MIT 许可的 [Bottle 0.13.4](https://github.com/bottlepy/bottle/tree/b0a0a1014f7a7e6f6b7c193886a0913f46ee3ee6)。[清单](bottle.json)固定发布包、时点、文件摘要及构建和测试依赖。47 个文件核对到该 Git 提交。`setup.cfg` 去除发布工具附加的 `egg_info` 段后，复核原 Git 对象及 SHA-256。未提取 Git 对象库、生成的包元数据或项目工作流。

Bottle 另用固定的 Jinja2、Mako 和 MarkupSafe，从 python-dotenv 的清单中复用 7 个已核验的构建和测试依赖，时间上界为 2026-03-01 UTC。压缩包和 wheel 都放在仓库外。下载命令只访问固定的 HTTPS 公开来源，拒绝覆盖摘要改变的文件。

## 复验

当前 Cloud 主机需要 [CLOUD.md](../../../../CLOUD.md) 规定的依赖和 GCC。仅缺少公开输入时使用两条下载命令。全程不使用 GitHub Actions 或真实模型配置。

```bash
python3 -IB cloud/codex/p17/tasks/materials.py --download
python3 -IB cloud/codex/p18/tasks/inputs.py --download
```

后续均可断网进行。每条命令独立执行并核对退出码，构建及客户端组还要出现 `CLEAN`。不要拼接不完整的场次。

```bash
python3 -IB cloud/codex/p18/tasks/inputs.py
bash cloud/codex/p18/tasks.sh integrity
bash cloud/codex/p18/tasks.sh materials
bash cloud/codex/p18/tasks.sh dotenv
bash cloud/codex/p18/tasks.sh sqlite
bash cloud/codex/p18/tasks.sh bottle
bash cloud/codex/p18/check.sh flow-guard
bash cloud/codex/p18/check.sh flow-check
bash cloud/codex/p18/check.sh flow-web
bash cloud/codex/p18/check.sh flow-empty
bash cloud/codex/p18/check.sh flow
python3 -B -m cloud.codex.p18.tasks.review
```

- [构建监督](exercise.py)为每次构建和安装测试建立分离的 Bubblewrap 环境。内层禁用额外用户命名空间。安装验收不挂载应用源码、宿主凭据、Docker、正式工作区或正式数据库。构建后核对 wheel 中的源文件和命令。单模块产品还核对每个文件的 `RECORD`，安装后核对导入位置、源文件摘要和版本。
- `integrity` 对私有副本做[负例测试](integrity.py)，不安装被刻意破坏的包。`materials` 每个上游项目重建三次，每次要求相同的 wheel 摘要、有效的安装入口以及原上游测试全部通过。测试目录和应用临时文件分开，保留上游的原有断言。
- [需求表](tickets.tsv)先列出项目、应用、轮次、产品入口和应捕获的特定错误。每份[程序](apps/)在四个版本中逐步增加功能。基线为此前实际版本，首轮基线只有可安装的命令骨架。每次[故障改动](mutations.py)只能命中当轮新增代码的一处。按[版本边界](catalogue.py)截断源码，受测应用不会获得后续功能。
- 每轮分别测试旧版本、故障版和参考版。先运行此前要求，再用相同数据升级。另从[独立安装环境](guest.py)和空数据重放本轮及此前所有要求。[判定程序](judge.py)核实指定命令或路由被实际调用。旧版只接受预期入口缺失，错误版只接受特定故障代号。异常、超时、其他功能退化或只通过一种安装方式均判为失败。
- `flow-guard` 用已安装的检查器[单独复核输入资格](../../../../tests/integration/p18_inputs.py)。发布包来源核实并不代表它可以交给客户端。原始 Bottle 模块会触发敏感信息扫描，必须被拒绝。所有客户端工作区统一使用应用源码和固定依赖声明，完全不挂载上游材料目录。上游发布包仅供独立的公开构建和测试使用。
- `flow-check` 和 `flow-empty` 分别以一个配置应用复跑辅助验证和空检索，`flow-web` 单独运行两个 HTTP 应用的 B 组。`flow` 的[集成测试](../../../../tests/integration/p18_flow.py)独立新建 18 份 Git 副本。每条线的三组都从该应用的初始版本、其余五份初始示例和相同的固定依赖清单开始。每轮使用新 HOME 和实际 dsh，以本地脚本完成读写，逐字节复核工作树。N 卸载插件，G/B 使用默认检索，B 还需在隔离进程观察公开测试、确认声明并正确引用。无外发或模型推理。[轨迹复核](display.py)将每个请求的实际展示与插件记录逐一核对。G 在无证据、无必跑项、无截断、无降级且版本和轨迹完整时允许空展示。缺少轨迹、展示丢失或不当进入 N 组均失败。
- 在 G/B 操作前另起已安装的 `cairn.guided` 客户端。首轮没有前次提交，后续按上轮实际交付的完整提交号接续。检查范围外不可见和过期提交拒绝。这次附加观察不会进入 dsh 输入。公开结构测试和定义声明只能确认接线，成品行为按相同源码与构建配置在另一套环境验收。
- [安装结果](applications.csv)记录源码与构建配置的联合摘要、上轮和两个新 wheel 的摘要，以及三种版本的操作计数。计数包括 CLI 调用、服务进程启动与非健康检查 HTTP 请求，含预备和重放。[客户端交付](clients.csv)记录脚本交换数、默认与可选检索分别是否展示目标、联合摘要、默认展示是否出现及辅助验证结论。N 的检索标志为 0，表示未启用。
- [表格复算](review.py)核对任务、轮次、版本链、故障、源码与交付记录。摘要不能还原未发布的历史日志。独立复验需要重新执行前面的构建和客户端测试。

## 用户流程

| 工程 | 安装入口 | 验收要点 |
|---|---|---|
| python-dotenv | `envscan` | [配置检查](suites/dotenv.py)覆盖多行值、重复名称、语法错误、模板与发布要求。诊断不显示样例配置值 |
| python-dotenv | `envpack` | 按名单打包，核对权限、内容、输入保护和两个竞争写入者 |
| sqlite-utils | `stockbook` | [库存操作](suites/sqlite.py)覆盖旧库升级、非负库存、调拨、第二次写入故障、回滚和补货 |
| sqlite-utils | `readings` | 接收批次、拒绝冲突、处理校正，跨进程续读。另开 SQLite 连接核对原始行 |
| Bottle | `notebook-api` | [HTTP 客户端](suites/bottle.py)复核进程重启、旧版本请求、条件删除和增量变更流 |
| Bottle | `room-api` | 相邻预订、大小写不同的会议室、冲突改期、取消及再次预订 |

六个程序均为下游样例，未向上游提交改动。它们只在隔离环境中运行，Web 服务仅监听本地回环。没有对多租户认证、互联网部署或真实业务数据作安全验证。
