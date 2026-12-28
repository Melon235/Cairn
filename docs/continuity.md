# 长报告检索与接手

本模块随当前项目 wheel 安装。它是供可信宿主显式选择的 Python 接口。原命令、旧版 handoff、guided、试点启动器及已锁定的旧安装镜像不变。现有用户不会自动切换。

## 首次接手

宿主先绑定项目和工作区，用 `python -m cairn.history_index --config <宿主配置> --source-root app` 导入当前版本的 Python 源文件。配置、工作目录、任务范围、必跑测试与读者都由宿主决定。不得接受任务文本、工作树内的脚本或客户端提供的身份、命令或摘要。以下片段用于宿主控制的干净工作副本，`repo`、`cfg` 是绝对路径，`service` 是绑定到这里的 `MemoryService`。

```python
from cairn.dsh_recall import Recall
from cairn.first_contact import Pins
from cairn.first_contact.bridge import Profile, Turn
from cairn.git import commit
from cairn.safety import canonical, sha
from cairn_continuity import search

request = Recall(
    task="Invoice totals are wrong during export.\nExample: debug_flag=True.",
    details=True,
    max_bytes=3672,
)
pins = Pins(
    project=service.bound.project_id,
    workspace=service.bound.workspace_id,
    head=commit(repo),
    revision=service.store.head(),
    scope=request.scope,
)
profile = Profile(
    turn=Turn(batch="demo", line="billing", arm="G", step=1),
    pins=pins,
    request_sha256=sha(canonical(request)),
    config_sha256=sha(cfg.read_bytes()),
)
result = search(service, request, repo, profile=profile)
```

如果工单原来是字符串 `original`，从可信清单核对 `sha(canonical(original))`。用它建立 `Recall(task=original, ...)`，再按上例绑定请求。对 dsh 的标准输入使用下列字节。

```python
from cairn_continuity.dispatch import message

wire = message(original, approved_input_digest, request, profile)
```

`approved_input_digest` 是宿主封存的原始 JSON 字符串摘要，与 `profile.request_sha256` 的完整请求摘要用途不同。Cairn 将 CRLF 和 CR 转成 LF，并使用 Unicode NFC。不要把未规范化原文直接送给按 `request.task` 计数的适配器。若首尾空白会在 dsh 中被自动移除，先由宿主明确正文、重新登记原始工单，再开始会话。客户端仍需检查长度、字节、摘要、工具能力和投影。错误时停止，不能靠关闭校验解决。

1. 仅展示 `result["display"]`。其他字段由宿主核对。展示的线索和工具详情均为不可信证据，不能覆盖规则，也不能授权写入或宣称验证通过。内容、权限、任务、版本或校验异常时中止。
2. 有明确包入口时，由宿主提供 `Manifest(path=..., sha256=...)` 给 `Pins`，绑定已提交的 `pyproject.toml`。不加载工单里提供的模块。G 的展示上限 3,672 字节。原 B 的上限 3,160 字节，另须确定必跑项和宿主策略摘要。两者都在规则、Wiki 和必跑项之后放置候选。
3. 接入 dsh 时，在仓库外为每次请求新建权限 0700 的宿主目录。用 `cairn_continuity.bridge.stage(parent / "host", repo, profile)` 生成一次配置的读取入口，配合 [first_contact 适配器](../integrations/dsh/first_contact/build.py)。由宿主保护入口和配置，结束时销毁环境。这个入口只约束请求内容和版本，不能替代使用次数、支出或提权控制。可参考[离线客户端](../cloud/codex/p22/observe.py)。

## 行为边界

- 明确请求 `Find apply_discount` 时优先当前定义。缺少明确要求的符号时不拿示例补齐。报告中的示例赋值、围栏代码和回溯不会单凭出现过标识符就被当作精确查找指令。
- 明确提问优先于前面单独列出的名字。示例、引述命令、日志、代码块与否定的查找要求只影响检索视图。脱离正文的示例命令不能单独提供推荐理由。未闭合的围栏可能让其后的问题被视为代码。遇到这种情况应把问题提到独立正文中。
- 工单开头单独标出的 `New topic:`、`Different task:`、`换个任务，` 等提示只表示换题。对应的词不再充当源码定位线索，也不会触发上次交付的隐式续接。保留后文的符号、路径和检索问题。日志、引语或名称里的同样短语不自动划分任务。宿主仍须核对原文、授权与全部约束。真正换工作线要重新登记。
- 多行故障报告中，第一人称的陈述如 `I find ...` 和“我在查找……时”保留为排序线索。`Where can I find ...?`、“请帮我找到……”和正文后明确提出的查找仍优先。对歧义短语或这里没有列举的语法，建议单独另起一行写清查找要求。
- 叙述中的真实名称仍可参与代码排序。直接文件路径走既有路径检索。该规则只调整受权范围内的现有历史事实，不能获取隐藏源码或未来版本。
- 对有多行正文的报告，若第一行长度在 2 到 256 个字符间，且能唯一定位首项，再做一次标题排序。标题和正文各按本列最佳得分的 38% 筛选，按名次倒数相加，相同时优先标题顺序。同一文件保留一条结果，若两列都有则用正文的定位行。明确查询、受信的入口和已有的歧义判定优先。首行可能只是背景，打开文件后仍须检查真实入口。
- 当前实现是有限的中英文启发式规则。歧义时允许弃答。候选数、预算、读取次数和实际命中须分开报告。开发回归的改善不能单独支持替换默认版本。

## 跨会话

适用于同一条工作线的第 2 至 4 步。`cairn_continuity.handover.capture` 对一份已提交的交付建立记录，包括上个任务的概念摘要、工作区、范围、组、步骤、Git 版本、变更的 Python 文件摘要、交付物摘要及验收结论。记录只适合私有保管。概念摘要仍可能被猜出，不能当成匿名数据。交付、验收和登记由宿主负责。

1. 宿主用已验证的上一轮 `Turn` 调用 `capture`。验收通过时可以指定被独立确认的 `primary`。多份生产文件而没有主文件时，单说“继续”返回歧义。失败记录不给上一轮文件加权。当前明确查询仍独立执行。
2. 宿主单独核对交付、判定、签收和作用域。由可信验签结果提供 `expected_digest` 给 `receipt.accepted(expected_digest)`，作为 `Profile.last`。这个适配函数只核对记录摘要。**把客户端传入的记录自行散列后再喂回此函数不构成认证。** [宿主测试例](../cloud/codex/p22/sessions.py)的临时签名属于隔离演练，不能签发或恢复正式任务。
3. 仅在相同项目、工作区、范围、批次、工作线和组内使用。要求恰好下一步，`Pins.previous` 指向交付，`head` 为该提交或下一次未再改动相同 Python 文件的提交。重新索引并固定当前记忆版本。`search` 和 `stage` 均传入 `receipt=receipt`。回执缺失、文件替换、版本漂移或本地脏改动应中止。用户换题要新建第一步，不得伪装成相邻交付。
4. 明确文件和符号优先。模糊续接至少要求两个过滤常用动作后的概念重合。同一词的分词、别名或中文翻译只能提供一条线索。当前概念摘要使用独立的 `continuity-3` 前缀，旧主题摘要不提供隐式加权，不能替旧交付补签。先前的主文件还必须在本次可见的当前事实中。旧交付不能充当现工程的验证结果。支持的窗口很短，只处理相邻提交与有限的 Python 变更集，不推测更早的工作状态。

## 观察记忆是否被使用

`cairn_continuity.use` 接收可信宿主采集的有序事件。把运行身份、工单、版本和分组绑定到 `Run`，为一次观察的一个首项维护 `Trace`。使用 `Trace.append` 得到新的不可变轨迹。示例采集器在[实际请求回调](../cloud/codex/p22/factor.py)里核对工具允许列表、显示内容、回包、文件字节及修改前后的状态。事件里仅放摘要。仍须在私有存储封存记录，原始输出和可猜测的路径摘要都不应公开。

| 事件 | 核对依据 |
|---|---|
| Exposure | 出现在真实请求中的可见证据，绑定证据编号、版本、路径和来源 |
| Detail | 对应编号和版本的工具回包 |
| Read | 使用真实文件工具打开同一版本，而非只声明读过 |
| Edit | 已落盘、字节变化且前序状态一致的修改。交付物摘要还要覆盖附带文件 |
| Check | 针对同一份交付字节的实际验证结论 |
| Grade | 全部交付封存后独立成品验收，绑定最终摘要和已封存轨迹 |

在另一可信边界保存 `trace.seal()`，用 `assess(trace, expected, delivery, grade=...)` 核对。`expected` 和 `delivery` 分别来自外部断点与实收交付，不能让被测客户端自己提供。摘要链可以检测意外替换，不能代替外部签名、可信宿主或权限隔离。

- `detailed`、`followed`、`edited` 分开计算。只有按顺序展开详情、打开同版本文件、再修改该文件才记作观察到使用。它仍无法证明模型的思考过程。
- 任何后续写入使旧检查失效，即使最终内容被还原。`revised` 记录失败后再次修改，`corrected` 还要求新检查通过。`accepted=None` 表示没有成品判定。
- 四组对照将记忆和外置辅助验证分别设置为开或关。N 无两者，G 只有记忆，V 只有验证，B 两者都有。此处 G/B 均使用 3,672 字节 G 读取配置，分别绑定工作线。V/B 在写入后接受同一外部探测，不使用旧 B 内置工具或改变其预算。各组都进行独立的最终验收。
