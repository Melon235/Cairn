# 如何复核两题对照

## 已提交的材料

在 Cairn 仓库根目录使用系统 Python 3.12，保留断言。以下检查都不会请求模型。`--recorded` 校验版本、账本汇总、首交条件、退役项约束和加总关系。仓内报告不含模型交付的 Django 源码、密钥、会话或逐请求原文。

```sh
B=$PWD/evaluation/development/dsh_memory
python3 -B "$B/check_offline.py"
python3 -B "$B/verify_pair.py" --recorded
python3 -B "$B/compare.py" --all
sha256sum "$B/frozen.json" "$B/results.json" "$B/supplement.json" "$B/crosscheck.json"
```

| 文件 | SHA-256 |
|---|---|
| [本轮冻结清单](frozen.json) | `2da3cc64c29409cb4aa2a41d7ea3b032e35dd43c4ce200bcdfbc577aebd875fc` |
| [本轮结果](results.json) | `e0d51d8007216d3bd894f4488011fd90543ac45093300a4928066b757d44024a` |
| [并集回归诊断](supplement.json) | `0ffd6628020cc8fbec83719cd075650064f48985c74d7d45a94831cebf2c133f` |
| [交叉测试诊断](crosscheck.json) | `f72f34690321bb6c79eae4388948ba9336829aad68ef9af6dcf93a8419544b7e` |
| [旧截断结果](../dsh_pr/results.json) | `b8fc286a4dd81116ea2af6c55f25fa7b5413bde27cd36cc5fcd15735f613796b` |
| [旧放宽结果](../dsh_pr/expanded/results.json) | `158d6df2ad7c25a7d990cfa1b1b3b62d65f3f690b0bdabe6e494a624f432822b` |
| 本地 `proof/SHA256SUMS`，119 项 | `b6c4a8c629c59bdb499006f5b233b36a8ca9c1d7974fe84feb9c465f3bc4a5f6` |

## 持有本机私有证据时

`W` 是本次临时工作区的私有证据根。`R` 是原有的、只读的本机 Django Git 镜像。`--evidence` 重算 164 次计量、核对首交与追踪哈希、从原始逐测试事件计算覆盖及检出，不执行 Django 代码。`supplement.py --check` 校验单独保存的追加覆盖诊断。`crosscheck.py --check` 复核交换测试得到的逐用例记录。两项诊断均在正式判分后完成，不改变冻结判分。

```sh
export W="$PWD/.runtime/dsh-memory-d8fe5be"
export R="$PWD/.runtime/dsh-pr-712c8e9/django.git"
(cd "$W/proof" && sha256sum --quiet -c SHA256SUMS)
W="$W/proof" python3 -B "$B/verify_pair.py" --evidence
python3 -B "$B/supplement.py" --check
python3 -B "$B/crosscheck.py" --check
```

如需重建，使用同一台本机 Docker、既有镜像及原依赖。下面只复判封存快照。使用原起点重建四棵树，先对照整树摘要，再将允许的生产变更和新增测试分别移植到隔离副本。逐项比对行为测试、参考实现、历史故障、单故障和可见最低回归，任务容器断网且使用只读基础镜像。`--diagnostics` 在另一临时工作区复核追加的旧套件并集和交叉测试，按文件比较逐用例事件及摘要。

```sh
python3 -B "$B/evidence.py" --offline
python3 -B "$B/evidence.py" --diagnostics
```

## 本轮执行记录

- 2026-12-19，产品 `d8fe5be`，评估代码 `f2f7290`，正式运行前的冻结提交 `b941ebd`。四场槽位依次为 22025 原生、22025 插件、22040 插件、22040 原生。代码、命令与判分规则见[协议](protocol.md)。
- 旧私有证据共 225 条校验和，旧公开冻结与结果同私有副本逐字节相同。用 `dsh_pr/bases.py 2` 重建起点。每题只保留 2,048 个可达提交，从起点读 1,800 个第一父提交。`dsh_pr/judge.py 22025 22040` 复核 15 组校准观测，与原放宽版一致。
- `dsh_pr/pg.py up` 建立临时库，`dsh_pr/seed.py 22025 22040` 每题写入 644 条实现事实，复导均无新增。`fixture.py list` 仅查祖先，`fixture.py capture` 每题另写入两条[审阅后的故障](lessons.json)和两个有来源的 Wiki 页面。版本、回执与断言可定位，四条原测试都在对应起点通过。
- `freeze_pair.py prepare` 读取新版插件的实际候选。`offline 22025` 与 `offline 22040` 通过真实 dsh、断网 Docker 和模拟回复核对首包、回传与隔离。两组起点自测的 ID 与状态逐项相同。第二题另以独立模拟验证补读 D1 返回 1,116 字节，在下一请求中出现，无引用。模拟不计入正式结果。`freeze_pair.py freeze` 生成清单和空账本。
- `run_pair.py --live-frozen` 只执行一次，退出码 0。宿主向 DeepSeek 官方 [Messages 接口](https://api-docs.deepseek.com/guides/anthropic_api/)发送已授权的公开任务材料与续答上下文。服务返回模型标识为 `deepseek-flash`，全部开启思考。没有保留请求、模型答复、推理或 shell 命令正文。本次付费权限用完，不提供继续运行的入口参数。
- `grade_pair.py --offline`、`verify_pair.py --collect`、`verify_pair.py --evidence`、`evidence.py --pack` 均返回 0。追加的离线复核器初版错误地从判分记录直接取题号，返回 1。改为从冻结顺序取题号并核对起点，没有更改冻结代码、初次判分或提交。
- 修正后的 `evidence.py --offline` 返回 0，四棵提交树、所有原始 Django 观测、正式判分和最低回归都完全一致。专用 PostgreSQL 已经按本轮标识回收，临时连接配置已清除。
- `supplement.py --observe` 合并规定套件与实际通过至少一个旧用例的测试选择器，去掉已被父级覆盖的选择器，只移植生产代码。`crosscheck.py --observe` 将每份新增测试移植到同题另一份生产改动上，两个测试集各自隔离。后者运行时会话中断，四份事件和汇总都已落盘，未把未知的首次退出码写成成功。恢复后两项 `--check` 逐项重算与留存材料一致，退出码均为 0。随后 `evidence.py --diagnostics` 在全新目录重建两题并执行两项离线诊断，退出码 0，8 份逐用例事件文件和 2 份汇总与原文件完全相同。
- `make verify` 包含静态检查、154 个单元和 164 个契约测试。`make test-dsh` 在受限沙箱的两个读取子进程处失败，在沙箱外保持相同代码与命令后 22 项通过。协议离线自检 9 组通过。
