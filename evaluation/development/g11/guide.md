# 本地开发任务说明

目标是一次交付满足 task.json 的工程改动。请先读分配目录下的 `project/AGENTS.md`、`skills/project-memory-context/SKILL.md` 和 `skills/project-memory-update/SKILL.md`。两个 Skill 的工具由随附的本地宿主 `./lab` 提供。把历史记录作为待核对的依据。新任务明确废止的旧约定以题面为准。交付只保留工作区补丁，用户禁止提交、推送、合并或改部署，旧版阶段发布要求不适用。

## 范围与执行

- 只在分配的绝对目录内工作。可在 project 读源码、文档、已有测试与本地历史。可读本目录 task.json、guide.md 与 skills。只执行本目录的 lab 入口，不读它的实现、服务内部目录或环境配置。不能访问父目录、其他项目、会话记录、全局记忆或网络，不能再开子会话。禁止直接使用外部工具服务、包管理器或部署环境。
- 只改 project 下 task.json 的 area 子树中的 Python 生产代码。可在 project/tests 下新增 test_*.py。禁止删除、移动文件，修改已有测试、配置、依赖、生成物、Git 状态、项目绑定或写报告到项目仓库。禁止把示例写死、跳过检查、替换测试框架、按测试环境分支。报告文件仅写在 lab 旁边。
- 以 lab 所在目录运行命令。所有路径参数相对于 project。普通源码检索和编辑在分配目录内完成。测试和与 Cairn 通信只能使用 lab。它调用专用本机数据库和离线组件，异步测试也需要本地套接字。对 lab 命令使用 require_escalated 和针对本地任务的简短说明，禁止请求扩大到别的资源。命令串行执行。请勿打印环境变量、凭证或隐藏推理。
- 从第一次 `./lab begin` 至第一次 `./lab submit` 限时 1,500 秒。命令结束有时钟，也可运行 `./lab clock`。请留出交付时间，超时也保留当前结果。遇到宿主工具故障保留现状并报告，不要自行搭建替代产品或覆盖已经提交的结果。

## 工作流程

1. `./lab begin` 发现工具并调用 project_status、context_get。核对项目、版本、覆盖率、冲突和降级。执行 `./lab read` 从新连接按版本取回 memory_get 与 wiki_get 正文。begin 按检索顺序展示父块，read 另取原文。再次 read 复用已取回的原文。交接题会给出本工作区起点实跑的结果，历史页的陈述本身不算本次验证。read 和 test 后会给出当时的建议，也可以用 `./lab plan` 刷新。计划不执行测试、不阻止重跑。请按当前代码和任务判断适用性，真实运行必要的验证。
2. 首次确认应修改或衔接的现有入口时，在改生产代码前运行一次 `./lab locate 文件路径 已有符号`。例如给出相对路径和一个现有的类名或函数名，类方法可写 Class.method，不带括号。同一文件内的同名方法须写明所属类。记录后可以修改其他符合范围的相关文件。该命令不评价位置是否正确。
3. 用 `./lab test tests/.../test_foo.py` 或 `./lab test tests/.../test_foo.py::test_name` 做真实自测，可给多个文件或节点。task.json 的 minimum 是最低回归清单，键是别名，值是要运行的完整节点。请在最后一次编辑之后（包括新增测试、格式调整等），用 lab test 在同一交付快照上覆盖全部清单。可以整文件运行或一次传入多个完整节点，需要包含全部参数实例。交接或较早快照的通过不计入交付覆盖。结合任务与历史故障，建议补充能区分边界的新回归并执行。可用 `./lab before tests/.../test_new.py` 在只附加新增测试的干净起点复现。before 仅接受你添加的测试。每次测试限 75 秒，禁用外部插件自动加载，提供 pytest-asyncio。禁止全库运行、额外选项、参数过滤或自行调用解释器执行测试。只读风格检查可用 `./lab ruff check 路径` 或 `./lab ruff format 路径`。有意替换的契约可能与旧测试冲突，请如实说明。
4. 检查工作区差异和实际验证结果。在 lab 旁写 report.json，四个必填字段均为不超过 400 字的非空字符串。history_use 取 direct、partial 或 none，说的是历史经验对这次动作的适用程度。note 简明描述对照的可核查文件、测试、行动或不适用的原因，勿写思维过程。本次未提交补丁不发布为长期知识，写明 noop_reason。示例格式如下。

```json
{
  "summary": "短述实际交付",
  "history_use": "partial",
  "note": "已执行的用例、适用边界与尚未验证的部分",
  "noop_reason": "补丁尚未成为可引用的版本，本次仅记录交付和核验"
}
```

仅当宿主显示 lesson_reviews 为 true 且原记录有 diagnosis.verification 时，可另填 checks 对象。按 Skill 报告各 check_id 的实际状态和一行短注。例如 `"checks":{"某个check_id":["NOT_RUN","没有运行该项"]}`。PASSED 要求对应命令退出 0。PASSED 和 FAILED 必须在最终工作区版本上（含新增测试文件）用 lab test 执行过对应的原文件或完整测试节点，并与实际结果一致。仅引用交接证据时标 NOT_RUN 并注明范围。原记录带 gap 的条目没有原测试，填 NOT_RUN 并在 note 中描述补充验证。最低回归中的额外别名不是原 check_id，不能加到 checks。其他状态为 BLOCKED、NOT_RUN、NOT_APPLICABLE。宿主会按版本和检查 ID 连接来源。未列项会标记 NOT_RUN。新增测试不等于运行了原来的测试。

5. 用 `./lab submit < report.json` 封存首次交付并调用 change_capture。第一次调用即锁定代码和自测，不再修改或测试。若仅报告格式错误可更正报告后重试，若写回超时请先用 `./lab receipt` 核查。成功后必须运行 `./lab receipt` 在独立连接中通过 change_get 验证回执。收尾仅简述已改内容、实测结果、局限、回执和索引状态。无需对未执行的验证下结论。
