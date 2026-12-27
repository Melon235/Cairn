# P2.0 C 追加验证

依据[预登记](../confirm-plan.md)重新审视多行工单中的标识符。Django 原题只用于验证修正后的行为和核对历史对照，独立的追加样本取自另外六个项目。两套输入和输出在仓库外按用途分开，不能用于正式模型实验。

1. 先按[原始材料说明](../blind/README.md)校验公共分片、依赖和 Django 历史归档。核对原题对照时需要保管者保留的 `predictions` 封存链及 `subject`。没有原链时，只复核公开表及新的 `narratives` 实验，不得自行生成一份原链来代替它。复验 C 首轮必须使用对应提交。
2. 在当前追加复验的提交，用 `.venv/bin/python -B -m cloud.codex.p20.follow.materials` 读取给定分片并按[锁](archives.json)获取档案。命令只访问公开 codeload 地址。以历史基础提交的完整包范围准备代码，排除测试目录和非 Python 文件。没有根据隐藏目标来挑选文件。
3. 在带有临时数据库和隔离命名空间的专用 Cloud 主机逐个执行下面的命令。`contrast` 是开发对照。`narratives` 只检验新问题。每条都要求全新或同一份已确认的输出目录。开始时登记代码清单摘要，再按固定顺序记录观察，最后封存链尾。技术故障不计命中或主动弃答，不进行替补。只有集齐并核对所有观察后才能计算正确位置。

```bash
taskset -c 4 bash cloud/codex/p20/check.sh narrative-smoke
taskset -c 4 bash cloud/codex/p20/check.sh contrast
taskset -c 3 bash cloud/codex/p20/compare.sh contrast
taskset -c 4 bash cloud/codex/p20/check.sh narratives
taskset -c 3 bash cloud/codex/p20/compare.sh narratives
```

4. `compare.sh` 在禁网环境以只读方式挂载封存的输入和观察，在仓库外产生待审的 CSV。再次执行时，已存在的输出目录也只读挂载，重新计算并逐字节对照。`python3 -B -m cloud.codex.p20.follow.review` 仅复核本目录已经发表的脱敏表。按观察集分别列出 guided、严格 handoff 和启用报告模式的结果。`before` 和 `after` 表示严格版与新版的检索路由。`in_scope` 指维护者实际修复文件是否在事先规定的完整包内，仅用于事后核对。客户端实际展示和读取只核对新模式。其他列与首轮相同。独立样本不涉及安装第三方修复版本或执行隐藏测试。

源材料和处理命令都不需要正式账户、用户令牌或正式账本。答案公开可得，测试端与材料准备端分开。这个设计没有独立机构保管的秘密题目或模型自主生成的代码。

## 补充的真实客户端检查

单独执行 `taskset -c 2 bash cloud/codex/p20/bridge.sh verified`。在全新安装的 Cairn 和实际 dsh 上用[自编样例](../acceptance/examples.py)分别检查 G、B。脚本在隔离环境的回环地址应答。首轮例子包含一个未定义的标识符，B 组还会读取文件、写入预设修正、执行公开检查并验证回执。明确查找和后续轮次不应走报告路径，配置变化必须在传输前拒绝，详情读取前的源码变化必须使旧证据失效。本检查不使用外部工程题，也不合计进盲测成绩。
