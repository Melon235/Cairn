# 在 DeepSeek Harness 中使用 Cairn

## Flash 专用入口

新项目使用 `--preset flash`。先设置 `CAIRN_ROOT` 为本仓库的绝对路径，`DSH_BIN` 为受信 dsh 的绝对路径。临时启动器和独立安装目录共用一份配置，唯一提供方为 `deepseek-official`，唯一模型为 `deepseek-flash`。主会话与压缩均受检查。检索固定为本地词法与符号定位，禁用独立模型服务、重试、Web、子代理、工作流和标题模型。旧目录是安装时的副本，需要安装到新名称才会生效。

```sh
node "$CAIRN_ROOT/integrations/dsh/run.mjs" --preset flash --check --env-only
node "$CAIRN_ROOT/integrations/dsh/install.mjs" --name cairn-flash --preset flash \
  --cairn "$CAIRN_ROOT/.venv/bin/cairn"
"$DSH_BIN" --profile cairn-flash --dump-config
```

上面两项检查不调用模型。真实任务仍需项目出站许可与模型凭据。Flash 预设分别禁用宿主的会话日志、插件清单和 OpenTelemetry 上报。受管请求不附加 `dsh_session_log` 或 `dsh_plugin_packages`，但用户问题、提供给模型的项目上下文和工具结果仍会送往模型。仅在已批准范围内使用。工作区原生 shell 与人工添加的外部程序需要独立限制。请保持 profile、宿主包和凭据目录由受信操作员管理。旧版自动或向量检索实验不属于 Flash preset。

`make test-dsh-flash` 需要一次性 PostgreSQL 的 `CAIRN_DSN` 和绝对路径 `CAIRN_DSH_TEST_BIN`。它在子进程替换本机传输并主动触发真实 dsh 压缩，使用合成数据与假凭据。

适用于 Linux 或 WSL，Node 22 和 `@deepseek-ai/dsh 0.2.2-rc.1`。`cairn-dsh` 是本地 Cordis 插件。dsh 仍负责模型、工具和编辑。插件在新用户任务的首个模型请求前读取一次项目记忆。新建配置默认提供 `cairn_read`，只补读本轮已定位的证据。插件不自行编程、审批或写回。

[从旁路核对开始](#旁路校验) · [开启本轮验证](#在本轮验证和交付) · [复现工程验收](../../evaluation/development/flash/RESULTS.md)

**核对单和回答要分开检查。** `CHECKED` 只覆盖核对单中的条件。模型仍可能答反已核实的事实、引用错误的结果或漏报缺口。交付前要核对最终回答与证据是否一致。[真实 Flash 的 36 对合成任务试点](../../evaluation/development/flash/pilot/results/continuation/README.md)中，assist 严格成功 33/36，off 为 32/36。P24 通过公开和隐藏检查后仍附上了无效引用。三项效果门槛均未通过，建议保留默认 off，按需启用 assist。

## 在已有项目使用

先按[安装说明](../../docs/operations.md)准备本地 Cairn、私有绑定和 PostgreSQL。用已有的 `CAIRN_CONFIG` 指向该工作区的私有绑定。读写命令需要在环境中提供该项目的 `CAIRN_DSN`。优先使用本地受限数据库角色及无明文密码的连接参数。不要把凭据、配置或记忆仓放在业务工作树中。

在 Cairn 源码根安装 Python 依赖。本插件没有额外 npm 依赖。启动器从 PATH 和本机 npm 缓存中查找唯一符合版本的 dsh。找不到或存在多个副本时，请确认可信安装后用 `--dsh` 或 `DSH_BIN` 指定绝对路径。

```sh
uv sync --frozen
export CAIRN_ROOT="$PWD"
# 只有通过 npx 安装时，可用以下命令查找本机已有的可执行入口
find "$HOME/.npm/_npx" -path '*/node_modules/.bin/dsh' -type l -print
```

切换到已绑定的项目根目录后，可以安全检查配置。`--check` 仅读取组装后的 dsh 配置，不做模型请求，也不能验证项目数据库可读。

```sh
node "$CAIRN_ROOT/integrations/dsh/run.mjs" --preset flash --check --env-only
"$CAIRN_ROOT/.venv/bin/cairn" status
printf '%s\n' '{"task":"Review invoice retries","scope":{"modules":["billing"]}}' |
  "$CAIRN_ROOT/.venv/bin/cairn" dsh-recall
```

以下命令会启动实际的付费编码会话。仅在允许向 DeepSeek 发送任务、提取的项目材料、代码和工具输出时运行。在受信项目使用。正式对照的离线容器和累计预算只属于[评估脚本](../../evaluation/development/dsh_pr/README.md)，常规启动器不提供该计费上限。

```sh
node "$CAIRN_ROOT/integrations/dsh/run.mjs" --preset flash \
  --scope '{"modules":["billing"]}' 'Fix the invoice retry bug and run its regression tests.'
```

启动器把任务经标准输入交给 dsh。敏感任务可用单个参数 `-` 从标准输入读取，避免写入命令历史。它在私有临时目录创建 headless 配置，指向原有 dsh 管理的凭据文件，不复制凭据、不改 Web、Codex 或既有配置。正常退出时清除临时会话目录，项目改动仍保留。如已在环境中配置模型凭据可明确选择 `--env-only`。模型固定为官方 `deepseek-flash`。`--cairn` 可指向安装在其他虚拟环境的绝对可执行路径。

## 可选的持久化 profile

希望使用原生 `dsh --profile cairn` 入口时，可显式安装独立目录。安装器拒绝覆盖已存在的目录或占用内置 profile 名称。默认写入 `$DSH_HOME/profiles/cairn`，未指定 `DSH_HOME` 时使用 `~/.dsh`。安装器仅复制插件文件，生成本地 profile 和 Cordis 补丁。配置保留安装时的 Cairn CLI 路径与可选静态范围。持久化模式沿用 dsh 自己的日志和会话留存策略。

```sh
# 将 DSH_BIN 设为上面确认过的绝对路径。已在 PATH 时可直接使用下面的默认值
export DSH_BIN="${DSH_BIN:-$(command -v dsh)}"
node "$CAIRN_ROOT/integrations/dsh/install.mjs" --name cairn --preset flash \
  --cairn "$CAIRN_ROOT/.venv/bin/cairn" --scope '{"modules":["billing"]}'
"$DSH_BIN" --profile cairn --dump-config
# 有模型调用与数据出站授权时再运行
"$DSH_BIN" --profile cairn --permission-mode workspace-write 'Review retry behavior.'
```

可用 `--home` 指定其他私有主目录，运行时需设同一 `DSH_HOME`。无须改动用户全局插件列表或现有 Web 会话。切换回原来的 profile 即可停用。这两种启动方式都是 headless，未向已运行的 Web 服务热插入插件。

## Python 历史、故障和规则

已有 Cairn 记录的项目可直接查询。在已迁移且绑定的干净代码工作树中，显式执行以下导入命令。入口为项目根目录，私有输入文件放在项目之外。

```sh
CAIRN="$CAIRN_ROOT/.venv/bin/cairn"
DSH_PLUGIN="$CAIRN_ROOT/integrations/dsh"
"$CAIRN" dsh-index --source-root src --tests-root tests --commits 1800
"$CAIRN" dsh-faults --source-root src --tests-root tests --commits 1800
"$CAIRN" schema
```

- `dsh-index` 写入可追溯的 `IMPLEMENTATION_FACT`。历史窗口为当前提交及第一父链的 1 至 4,096 个提交。当前起点的 Python 静态定义独立于历史窗口，能覆盖期间未修改的文件。只解析 AST，不导入项目代码。导航支持至多 2 MiB 的合规常规 Python 源文件，超过 256 KiB 会先检查词法规模（最多 200,000 个词法单元，单一连续表达式段最多 2,048 个）。`large_files` 统计超过原 384 KiB 上限且有静态定位的文件，`oversized_files` 是超过 2 MiB 的实现文件数，`parse_omissions` 是解析失败或超出词法预算的文件数。解析失败仍可能有独立的历史提交记录。故障归因继续保留 384 KiB 限制。两个根目录相对且互不包含，单次最多 4,096 个合格源文件。超出时收窄源码根。
- 静态绑定与定义共用 `cairn.history.python.v1`，旧的 `name:line` 仍表示定义。新定位符 `submit:3 [__all__ .orders.send]` 表示第 3 行从 `.orders` 导入 `send`，以 `submit` 公开且出现在字面量 `__all__` 中。`LIMIT:8 [__all__]` 表示同样列出的简单赋值，只记名字和行号。无 `__all__` 的包入口 `__init__.py` 可收录 `submit:3 [import .orders.send]`，只表示公开名字的导入位置。动态导出、星号导入和可识别的重名覆盖会保守跳过。每条新定位符最多 144 字节。`binding_entries` 和 `binding_files` 统计纳入的绑定数及包含绑定的文件数。读取时不会执行导入、猜测动态 API，或将同次改动当作已验证故障。完整来源与正文可用 `cairn_read` 按版本读回。
- 可选 `dsh-index --package-tests` 还把源码根内的 `test/`、`tests/`、`testing/` 下的 Python 文件及 `test_*.py`、`*_test.py`、`conftest.py` 作为同次变更的测试关联，排除在新建实现事实之外。已有旧事实仍按原生命周期管理。要用新分类做可比测量，请从相同起点建立全新隔离记忆。
- `RETRY_BUDGET:42 [constant]` 表示模块顶层单一大写名称在第 42 行有直接字面量赋值。支持带注解的直接赋值、正负数和嵌套字面量容器。只记录名称、种类和行号，不保存值或断言其运行时不可变。调用、动态表达式、星号导入、可识别的重复写入和局部变量不给出这种标记。已有导出定位优先，同一赋值只保留一行。`constant_entries` 和 `constant_files` 统计新增类型。旧记录仍可读，需要新事实时对干净起点重新执行 `dsh-index`，使用向量时再同步索引。
- 同一文件最多保留 12 条变更及每条至多 4 个共同改动的测试路径。跳过触及 24 个以上源文件的批量提交、敏感标题。定位符共享 12,000 字节预算，超量时轮流为定义、绑定和常量保留开头、末尾和中段的位置，`symbol_omissions` 表示被略去的数量。每批最多 32 条，使用原有 `change_capture`，独立查回回执。完全相同的版本和输入重放应为 `created=0`。若一批失败，之前有回执的批次仍保留。
- `dsh-faults` 是只读候选清单。发现同时改动源码和测试的故障类提交，至多列 32 条，超过 24 个文件的提交不入选。识别 `Cairn-Trigger`、`Cairn-Symptom`、`Cairn-Cause`、`Cairn-Principle`、`Cairn-Exercise`、`Cairn-Expected` 提交字段。缺项、重复值和空值进入 `missing`。共同改动只提供审阅线索。
- 审阅者补齐 `FaultReview` 后，`dsh-lesson` 只生成标准 `ChangeRequest`。它核对祖先关系、改动是否落在所选定义内、两版 AST、测试文件哈希和可定位的断言。当前支持顶层 pytest 函数和单层类方法，`runner` 可为 `pytest` 或 `unittest`。不会替用户运行历史代码或验证因果关系。

`FaultReview` 示意如下。用真实的完整提交 ID 替换占位值，其他值须由本项目来源核实。`exceptions` 和 `gaps` 可省略。

```json
{
  "commit": "<40 位提交 ID>",
  "code_path": "src/billing.py", "code_symbol": "refund",
  "test_path": "tests/test_billing.py", "test_symbol": "BillingTests.test_refund",
  "runner": "unittest",
  "trigger": "请求退款额超过余额", "symptom": "退款超过可用余额",
  "cause": "计算时没有使用余额上限", "principle": "按请求额与余额的较小值退款",
  "exercise": "请求 9，余额 4", "expected": "退款 4",
  "exceptions": ["人工冲正"],
  "gaps": [{"failure_mode":"余额为零","exercise":"请求 1，余额 0","expected":"退款 0","gap":"缺少该边界断言"}]
}
```

```sh
# PRIVATE 指向项目以外的私有目录。先核对输出，再决定是否提交。
umask 077
"$CAIRN" dsh-lesson "$PRIVATE/review.json" > "$PRIVATE/proposed.json"
```

## 读取策略

Flash 入口仅支持 `lexical`。此节中 auto、向量、混合和重排的设置仅适用于早期兼容配置。

`dsh-recall` 从标准输入接收 `Recall` JSON。首要字段为 `task`。`scope` 接受 `modules`、`concepts` 和项目相对的 `paths` 字符串数组。原规则匹配语义保持不变。未知的适用范围、需要复核的硬规则来源、冲突或强制项超预算会阻止注入。用户未指定范围时，历史通道只额外纳入有受信来源的实现、故障经验及严格匹配的已发布章节。硬规则仍按原业务范围判定。

```sh
printf '%s\n' '{"task":"Check refund limits and idempotence","scope":{"paths":["src/billing.py"]},"details":true}' |
  "$CAIRN" dsh-recall
```

检索使用独立的问题视图，原始用户指令和回归要求仍完整交给 dsh。首段保留，后续独立段落出现多项执行或交付提示时才剥离。混合写在同一段的说明可能保留。自定义 `intents` 也用于 Atlas 查询。规则范围由宿主指定，不通过关键词推断。

查询默认拆成至多六组意图。可在 CLI 的 `intents` 指定 1 至 6 条独立查询。按精确路径、短符号、驼峰和下划线分词、中文二元词与本地 BM25 排序，按意图轮取。`In`、`__in` 与 `field__in` 共享短符号线索。相同的历史提交只显示一次。按版本装入规则、故障经验、实现事实、决策、概念和已发布章节。常规上限为六条可选记录、三条章节和三条一跳关联。启用分段补读的宿主可以用简短定位扩至八条可选记录。章节依赖必须同时入选，硬规则和最低回归保持完整。历史建议的断言位置、`add_regression` 缺口和 `entries` 当前工作树入口供核对。`CHANGED_CAUSE` 表示故障来源工作树已变。

- 融合前先独立计算词法顺序。前六个候选中直接点名路径、已解析模块、唯一文件名或具有代码书写特征且大小写一致的唯一符号的导入事实，需通过当前源码哈希和静态位置复核才会优先保留。重排不会把这些候选降到普通实现之后。规则、最低回归、首条风险、章节依赖和硬预算仍优先。宿主 `retrieval.lexical_protection` 按保护顺序记录 `PATH` 或 `SYMBOL` 以及最终的 E 序号，0 表示未送达。不会把该诊断重复放入提示。
- 复杂任务同时点名至少三个不同实现文件或定义时，按任务原文的独立标识匹配已入库的位置。核对当前文件哈希和 AST 行号后，保留路径和定义。`locator_only` 表示该项只显示定位，`partial` 同时置为真。可用对应的 E 序号补读原记录。只在预算内扩充，默认首包 JSON 仍限 3,800 个 UTF-8 字节。
- 在可补读的模式下，常规证据、规则、来源和关系已装入后，剩余空间可补最多两条 `locator_only`，总数仍至多八条。既被本地命中又被 Atlas 独立选出的文件可在尾部保留短定位。不同文件只有重复的提交说明时，`shared_with` 指向已经显示过该次变更的 E 项，实际比较使用完整提交号。若已显示项仅含符号，独立进入重排父块的关联文件还会给出 `shared_revision` 短号。关联要求在当前允许的记录中有一条涉及 2 至 6 个文件的共同提交，或有至少两条不同的共同提交。只从已展示的词法命中出发，不递归扩展。仅核对版本、当前文件哈希和真实定义行，入口不代表该函数被修改过。过期、无可靠符号或超预算时不补。
- 当题面明确涉及调用方、用法或迁移时，可以从唯一且名称相符的顶层函数或类出发，查直接导入的静态调用。至多核对八个定义，扫描不超过 1,024 个历史文件、每文件 256 KiB、合计 12 MiB，补入至多三个调用文件。`static_call` 标注声明名称和调用行。支持绝对、相对导入和模块别名，保守跳过重名和部分遮蔽。动态分派、间接导入和未入库文件可能漏掉。静态命中仍须在代码中核对实际运行路径。
- 每次检索的入口保护、多处命名和定位补位共用 12 MiB 的额外源码校验预算，单文件至多 2 MiB。常驻读取器可复用最多 16 份大文件的已发布定位列表，按可见版本和代码指纹清理，每次命中都重新校验当前文件内容。不会缓存源文件或 AST。
- 历史目录中的共用包名不再单独构成命中。按最长可用的限定模块、短符号和同一定义内的语法线索排序。只把当前定义内实际发生的异步操作计为对应的语法线索，普通循环位于异步函数中不会获得异步迭代加分。只对已准入、哈希相符的 Python 历史源做静态解析，限 1,024 个文件、每文件 256 KiB、合计 12 MiB。不运行代码，也不向模型传递由语法分析新读到的源码。超限文件仍可按原有记忆匹配。
- 没有显式项目范围时，历史 Wiki 需与对应当前记录的导入范围、源路径和精确版本一致。显式范围照常匹配。章节和补读共用准入条件。只把当前可追溯的原始记录当作关联起点。
- `--host-json` 第 2 版返回宿主用的 `memory`、`retrieval` 和模型用的 `display`。完整定位与版本信息保留在宿主，模型使用本轮固定的 E、W、R、D 序号。相同的练习和预期仅在同一来源的 Wiki 正文精确覆盖时可由 `exercise_and_expected` 指向对应 W 项。标签先参与预算。条件、例外、来源异常、硬规则和最低回归不能静默裁剪。`check_root` 接收宿主的相对测试根路径，仅用于推导合法点分标签。原始非封装 CLI 响应仍按完整对象计算字节预算。

| 启动器与安装器参数 | 行为 |
|---|---|
| `--scope JSON` | 固定项目范围。路径按项目根解释 |
| `--retrieval auto` | 默认。配置完整时查 AtlasRAG 向量分支，用本地词法结果融合。未配置、配置不全、索引不可用或落后会报告原因，允许保留词法结果 |
| `--retrieval vector` | 严格词法加向量。要求索引版本一致、真实向量命中、无降级、无稀疏与重排分数。失败时在首次模型请求前停止 |
| `--retrieval atlas-required` | 显式开启完整混合检索。必须索引版本一致、无降级、真实向量命中且有 BGE 分数，否则首个模型请求前停止 |
| `--retrieval lexical` | 明确关闭向量与重排，只用受信范围内的本地词法排序 |
| `--atlas-local` | 兼容旧选项，尝试本地 Atlas 并允许有标记的降级。与 `--retrieval` 互斥 |
| `--details` / `--no-details` | 新 profile 默认提供 `cairn_read`。可显式关闭以节省工具描述 |
| `--memory-bytes N` | 模型可见召回 JSON 的 UTF-8 字节预算，默认 3,800，可选 512 至 8,192。固定使用提示另计 |
| `--entry-limit N` | 可选。`entryLimit` 对应 CLI 请求 `entry_limit`，限制 E 条目为 0 至 8 个。定位、关联所需来源及补回都占名额，超限的章节和关联整体跳过。关闭 `more` 备用标题，保留必选规则、最低回归与已选详情补读，不补空位。宿主回显上限 |
| `--tool-bytes N` | 单个合格工具显示的目标上限，默认 8,192，可选 2,048 至 65,536 |
| `--step-bytes N` | 同一步并行只读显示的共享目标，默认 16,384，可选 2,048 至 262,144。0 关闭 |
| `--history-bytes N` | 本轮可恢复旧工具显示的累计目标，默认 49,152，可选 4,096 至 1,048,576。0 关闭 |
| `--minimum FILE` | 宿主预先固定的回归清单，独立于召回结果 |
| `--trace-dir DIR` | 开启私有元数据追踪。默认关闭 |
| `--source-root src --tests-root tests` | 配合追踪，显式指定互不包含的生产和测试目录，核对测试命令前后的 Python 源码指纹。测试目录默认 `tests` |
| `--check-labels` | 仅在宿主已提供 `check <点分标签>` 包装器时开启。提供可推导的 `check_label`，启用该命令的追踪。不安装或替换项目运行器 |

升级时请同步更新 Cairn 和独立插件副本。原来选择 `auto` 的配置升级后将使用词法加向量。需要完整混合的宿主可显式指定 `atlas-required`，兼容选项 `--atlas-local` 允许 BGE 不可用时带标记返回 RRF。已同步的同版本索引可在三种模式间共用。切换常驻模式要重启对应读取器，客户端与读取器的策略必须一致。

使用本地向量或混合检索前按[本地检索配置](../../docs/operations.md)指定 `CAIRN_ATLAS_ROOT`、`CAIRN_ATLAS_PYTHON`、`CAIRN_ATLAS_DSN`、`CAIRN_MILVUS_URI`、`CAIRN_MILVUS_COLLECTION`，准备已缓存的 Qwen/Qwen3-Embedding-0.6B。完整混合另需 BAAI/bge-reranker-v2-m3。由宿主显式执行 `cairn index sync`，再用 `cairn dsh-recall --retrieval vector` 或 `--retrieval atlas-required` 读回。读取子进程只接收所需环境，排除模型密钥和 `CAIRN_RERANK_ENV`。这只约束记忆读取。启动真实 dsh 编码会话仍可能向模型发送代码和材料并产生费用。

在项目根运行以下本地预检。`--recall-check` 走 profile 的真实读取器，不启动 dsh、不读取编码凭据、不请求生成。`--check` 仍只验证配置。请在新建的 profile 上验证，旧安装目录中的插件文件不会自行升级。

```sh
printf '%s\n' 'Check refund settlement' | node "$DSH_PLUGIN/run.mjs" --recall-check --retrieval vector --entry-limit 6 -
printf '%s\n' 'Check refund settlement' | node "$DSH_PLUGIN/run.mjs" --recall-check --retrieval atlas-required -
```

运行时桥接必须同时支持 `dsh-recall --host-json --retrieval` 所选模式、版本固定的 `dsh-read` 及被绑定项目的 Atlas 配置。只返回旧版首包的转发器会被拒绝。`retrieval` 里的 `dense_hits` 和 `bm25_hits` 是双路候选数，`parents` 是已核验父块数，`scored` 是附有实际重排分数的父块数，`admitted` 是进入首包的 Atlas 来源数。`parent_channels` 按父块名次列出其最高排名子块是否带有向量、BM25 及重排分数。`report.mjs` 用 `atlasRank` 将其对应到具体条目的 `atlasChannels`。同一父块其他子块可能走不同分支。分支有命中不保证选入，选入不证明实际使用。词法无匹配时 BM25 允许返回零。`index sync` 建库等待按新增和复用的篇数估算，最短 900 秒，最长 12 小时。读取仍限制为 180 秒。不会自动调用远程 LLM。

- 可选的 `retrieval.parent_flow` 与 `parent_channels` 按名次一一对应，保留在宿主和私有追踪，不进入模型上下文。`lexical` 记录父块对应文件或章节在本地融合前是否有词法或语法匹配。`signal` 区分 `POSITIVE`、`NONPOSITIVE` 和 `UNSCORED`。`state` 为 `VISIBLE`、`LOCATOR`、`SHARED` 表示实际送达，其余情况分为无有效身份、查询保护、缺少正分、语义名额不足、排名窗口外、首包未装入、重复和无有效定位。`SHARED` 依据真实历史关联，不能把低分父块记成正分命中。旧版第 2 版封装可以缺省整个字段。
- `ranking` 标明 `LOCAL_BM25`、`ATLAS_DENSE+LOCAL_BM25`、`ATLAS_BGE+LOCAL_BM25` 或 `ATLAS_RRF+LOCAL_BM25`。向量模式直接使用受限范围内的 DenseRetriever，复核子块、按来源选父块，用父块排名增强词法候选。可经独立验证的共同变更补充定位。缺少词法证据时，单靠向量邻近不会注入无依据的正文。此模式不查询 Atlas BM25、不做 RRF、不加载 BGE。`bm25_hits` 只计算 Atlas 稀疏分支，本地词法仍运行。完整混合先用向量与 BM25、RRF 和本地 BGE 检索，再融合局部排名。完全无词面匹配时，原始记录和 Wiki 通道各最多补一个 BGE 分数大于 0.5 的候选。该阈值在当前 sigmoid 输出下对应正 logit，未经任务校准，不能解释为可信概率。RRF 不独自补无词面命中项。规则、来源闭包和一跳关联单独处理。`indexed` 对照实际索引版本，`degraded` 显示降级原因。索引不可用时仍可返回本地命中。关闭 Atlas 时不会自动构建索引。
- `task_bytes` 和 `query_bytes` 记录完整任务及实际检索问题的 UTF-8 大小，追踪不保存问题正文。`partial` 表示本次候选、关联或入口有省略。`false` 只描述有界候选集。`details=true` 时，如预算允许，`more` 另列至多三个省略项。`cairn_read` 可用 `{"ref":"E1"}`、`{"ref":"W1"}` 或 `{"ref":"D1","offset":0}` 分段补读。后续使用 `next` 返回的字符偏移量，直至其值为 `null`。每段 JSON 最多 2,048 字节。工作区、版本、快照或有效来源改变后拒绝补读。静态 CLI `dsh-read` 使用 `DetailRequest`，不接受任意文件读请求。
- 只在此前相同或更大读窗仍在上下文时缩短重复 `read`，再读一次可取回该窗口。`grep`、`glob` 及允许的简单只读 shell 命令也必须参数和完整结果相同才缩短显示。每次都实际执行工具。长文件给出行号及后续偏移量。长搜索或 shell 输出保留首尾、失败摘要和会话内完整显示的读取位置。原生工具值和退出状态不变。若完整显示无法保存则保留原文，追踪标为 `unavailable`。已被宿主截断的结果无法补造。权限拒绝、工具错误、混合媒体及修改工具不受该显示上限约束。

### 在同一个工作区复用读取进程

Linux 宿主可从已绑定的项目根运行 `cairn dsh-reader`。仍兼容单次命令。启用复用需要显式指定私有套接字，路径位于项目之外，目录归当前用户独占，长度不超过 107 字节。以下示例只做读取预检，需先按上节配置并同步本地索引。使用仅词法模式时，两端都指定 `lexical` 并去掉 `--keep-models`。

```sh
D=$(mktemp -d /tmp/cairn-reader.XXXXXXXX)
SOCK="$D/read"
"$CAIRN" dsh-reader --socket "$SOCK" --retrieval atlas-required --keep-models &
reader_pid=$!
trap 'kill "$reader_pid" 2>/dev/null || true; wait "$reader_pid" || true; rmdir "$D"' EXIT
for i in $(seq 1 100); do
  if [ -S "$SOCK" ]; then break; fi
  sleep 0.1
done
for question in 'Trace refunds through the ledger' 'Locate payment limits'; do
  printf '%s\n' "$question" | node "$DSH_PLUGIN/run.mjs" --cairn "$CAIRN" \
    --reader-socket "$SOCK" --recall-check --retrieval atlas-required -
done
```

- `run.mjs` 和 `install.mjs` 都支持 `--reader-socket`。安装器只保存路径。进程退出后该路径不可用，指定套接字失败会停止该次读取，不会重放或切换成单次命令。`run.mjs` 在套接字模式下从 dsh 子进程移除 `CAIRN_*`。持久 profile 应从不含数据库凭据的环境启动，凭据留在读取进程。运行真实编码任务仍需另行确认出站与费用。
- 读取器默认空闲 900 秒后退出，`--idle-seconds` 支持 1 到 86,400。它只接收同一用户、本项目根、同一检索策略的读取。每次重新核对配置、代码、记忆与作用域。对已核验的导入历史可保留分词与符号表，最多 4,096 个文件，按词条和字符数估算的上限为 32 MiB。索引视图、可见记录版本、记忆版本或代码指纹改变后重新分词。详情权限只保存最近 16 个成功首包的随机轮次标记和地址摘要，详情必须匹配已发送的条目及快照。进程重启会使未完成的补读失效。它不维护历史答案缓存。
- 每次请求使用新连接。Atlas 解释器由读取器独占，空闲 60 秒回收，最多处理 16 次请求，失败后不重放。`--keep-models` 可选，按照固定 AtlasRAG 版本把当前模式加载的权重停放在主机 RAM，下次再转回 GPU，避免闲置权重长期占用显存。该选项需要额外主机内存。未指定权重选项时仅复用解释器。
- 专用单卡且显存足够同时容纳两个模型时，可用 `--gpu-idle-seconds 30` 代替 `--keep-models`。两者互斥，限本地 Atlas 读取，禁用外部重排网关。显存复用默认关闭（0），显式指定 1 到 60 秒，在这段空闲期内保留数据库的 GPU 租约。共享同一 Atlas 库的其他构建和查询可能暂不可用。请在索引同步完成后单独启动，空闲到期、切换配置、进程退出或达到 16 次上限后回收。读取器本身的空闲期限由 `--idle-seconds` 控制。仅权重跨查询保留，每次检索仍重新验证绑定、版本、规则和工作区内容。`retrieval.reader.gpu_idle_seconds` 记录申请值，实际成功时 `retrieval.timings.gpu_resident` 为 true，第二次起再检查各模型的复用标志。
- `retrieval.reader.ordinal` 计算本进程进入检索的次数，包含开始后失败的尝试。`wall_ms` 是服务端耗时，`history_reused` 是实际复用分词结果的历史文件数。`retrieval.timings` 单列 `reused_worker`、`embedding_reused` 和 `reranker_reused`。`embedding_load_ms` 与 `reranker_load_ms` 包含加载或移回设备的时间。`ranking_ms` 已包括重排器加载，`worker_ms` 和 `total_ms` 也是包容时间，不能逐项相加。计量只留在宿主。核对复用要看后续请求的实际记录。

### 控制跨请求的重复携带

同一步骤有多条读取时按调用数划分显示预算，每条至少 1,024 字节。分页后可按行继续，后续请求较大的窗口不会被当成相同小页抑制。无法恢复原文、并发过高或必须保留诊断时允许超过目标。设置 `--step-bytes 0 --history-bytes 0` 可只保留单条显示控制。

每次请求前，插件检查本轮已验证的 `read`、`glob`、`grep` 和少数成功的只读 shell 命令，如 `cat`、`rg` 和 `sed -n '2,5p' 文件`。多行命令、管道、重定向、中断、错误及警告输出保留。只有显示至少 1,024 字节、已发送两次且早于最近两个步骤的结果可以压缩。超过累计目标才从最早的结果开始，尽量降至目标的 65%。使用 dsh 的会话存储保留原显示，按原生事件协议追加替代显示，保留工具编号、结果和恢复地址。旧事件仍在原会话，补读使用 `read`。长命令预览复用已保存的完整显示。工作区文件分页只能保证曾显示的页可恢复。完整内容会进入 dsh 的本地会话存储，生命周期和访问权限由 dsh 管理。请用受信、私有的宿主目录。

不缩减其他轮次、用户和助手消息、规则、测试命令、编辑、失败结果和当前工作窗口。原文保存失败会保留显示。累计目标只针对本轮最近 1,024 份受跟踪的合格显示，包含其恢复提示。`displays.shared` 计分摊预算的调用数，`displays.history` 区分触发、替换、未能恢复、仍超限与当次移除字节数。跨请求的实际携带量看 `context.bytesAcrossRequests`。改动旧显示可能降低模型前缀缓存复用率，补读也有开销。这里不推算 token 和费用。

## 最低回归与证据追踪

`--minimum` 接收包含 1 至 8 个 `CheckTarget` 的 JSON 数组。用当前受信测试文件的 SHA-256 绑定位置。可选的 `expected_cases` 是去重后的用例标识摘要数组，`require_fresh` 可要求重跑。dsh 每轮从未运行开始，不继承上轮通过。建议测试不能抵消最低回归。开启追踪时，在可识别的测试命令前后及本轮结束时重新核对最低清单内的文件。缺失、符号链接或摘要变化会标为 `REVIEW_SOURCE`。启用双目录指纹时，若最后的源码或测试树与对应通过时不同，须 `RECHECK`。请先替换示例中的占位值。

```json
[
  {
    "key": "refund_cap",
    "test": {
      "runner": "pytest", "path": "tests/test_billing.py", "symbol": "test_refund",
      "content_sha256": "<64 位文件摘要>"
    }
  }
]
```

以下命令先验证配置。新建追踪目录须在项目外，由本人所有，路径不经过符号链接，权限为 `0700`。持久化 profile 应使用新的名称以加载新版插件。

```sh
mkdir -m 700 "$PRIVATE/trace"
node "$DSH_PLUGIN/run.mjs" --check --env-only --details --atlas-local \
  --minimum "$PRIVATE/minimum.json" --trace-dir "$PRIVATE/trace"
```

实际运行时从上面命令去掉 `--check` 并传入任务，按授权选用托管凭据或环境绑定。`--check` 不触发首轮召回。开启追踪后，每轮产生一个 `0600` 的 JSONL 文件。仅在本机处理。`TRACE` 指向选定的一轮。

```sh
node "$DSH_PLUGIN/report.mjs" "$TRACE"
node "$DSH_PLUGIN/report.mjs" "$TRACE" --lookup | "$CAIRN" dsh-identify
```

第一条命令离线汇总，不接触数据库。第二条命令在**绑定项目内、写回和切换版本前**显式反查标题、ID 及章节名。它要求追踪对应的 HEAD 和记忆版本仍一致，且来源有效。工作树变化后，原快照专属记录的标题可能标为 `SNAPSHOT_ONLY`。这种反查不提供正文或恢复当前检索资格。反查结果可能含项目路径，不要外发。追踪文件自身只保留位置编号、版本、章节摘要、本轮加盐的路径与测试标识、计数和状态，不保存正文、命令、密钥或对话。宿主自己的日志、临时会话文件和工具输出沿用 dsh 留存策略。

| 需要核对的事 | 读法 |
|---|---|
| 选入了什么 | `R` 为规则，`E` 为记录，`W` 为 Wiki 章节，`D` 只提供可补读的入口。`references` 对应章节来源，`intents` 为匹配的意图序号 |
| 正文是否进入请求 | `includedRequests` 记录在 dsh 主请求中仍能核对完整召回消息的序号。`details` 表示详情工具返回，`detailRequests` 表示后续请求包含该工具返回的原文。一个分片不代表整章 |
| 有哪些可观察的使用信号 | `reads`、`writes` 只关联可识别工具的项目内路径。`tests` 关联精确测试选择器。`citations` 只计回答正文中的 `[C:E1]` 等显式引用。路径重合、引用或测试匹配都不能证明记忆导致改动 |
| 是否少做了验证 | `verification` 列出按范围和状态统计的命令、不同选择、可定位的失败节点与最低回归分母。`M1` 对应清单第一项。`followups` 记录同一选择器断言失败后检测到写入或源码变化再复跑的序列，不能认定改动就是修复 |
| 上下文增长在哪里 | `context.bytesAcrossRequests` 是逐次请求的 UTF-8 字节累加，包含反复携带的历史。`largestGrowth` 列出最大净增长的来源。`displays` 记录受处理工具的显示变化，`heaviest` 列出跨请求累计携带字节最多的五个工具结果及出现区间。非文本等未计量块另报 |
| token 是否完整 | `usageCoverage` 标记宿主各计数器的可用次数，`exactTotalTokens` 只在完整结束且每个主请求均有唯一总量时给出。`inputTokens`、缓存读写和输出分别列出。不能按字节推算费用或给单条记忆分配精确 token |

若宿主提供点分标签包装器，可在上面的命令里另加 `--source-root src --tests-root tests --check-labels`，并按实际仓库调整两处目录。

源码指纹默认关闭。开启时只在用户选定的两个目录内读取常规 `.py` 文件，包含新增文件，跳过 `__pycache__`、`.git`、`.venv`、`node_modules`。应选不含私有配置的受信目录。未把配置、非 Python 文件或完整运行环境纳入指纹。单文件限 2 MiB，单目录树总量限 256 MiB。范围不可读、有符号链接、超限或执行中源码变化时不计作稳定可比。测试目录中的文件按本轮起点是否已存在区分 `existing`、`new`、`mixed` 和 `unknown`，不等价于用例覆盖率。`productionChanged` 和 `testsChanged` 的 `null` 表示证据不足。`unchangedReruns` 比较同一选择器前后两次稳定的双指纹，无法判断复跑的必要性。

`--check-labels` 按测试目录去掉文件路径的前缀，再把相对模块名和 unittest 类方法组成标签，例如 `check invoices.test_credit.Cap.test_zero`。只生成符合标识符约束且未标为 `REVIEW_SOURCE` 的提示，空间不够就略去。精确方法可以关联对应清单项。历史测试路径与父套件的 `moduleOverlaps` 只表示范围重合。测试报告中 `runner=django` 表示约定的点分标签协议，不能用它证明 Django 本身已运行。

默认只识别工作目录匹配的简单命令，如 `python -m pytest -q tests/test_billing.py::test_refund` 和 `python -m unittest tests.test_billing.BillingTests.test_refund`。未精确匹配的测试属于探索性检查。组合命令、管道、自定义运行器与未支持的选项无法可靠分类。文件级 `node --test` 不足以认定命名测试运行。`PASS_SIGNAL` 只代表命令返回可识别的通过信号，不能认证每个参数实例或最终交付。改写后需重新核对。正式的用例级复核仍使用[检查规划及基线对照](../../docs/interface.md#从历史缺口核对新增断言)。

## 显式写回与独立核对

`close.mjs` 仅供宿主显式调用。它不会安装为模型工具，不读取对话，不从追踪自动生成通过记录、审批、空变更或外发许可。先由宿主审阅 `ChangeRequest`，包括版本、来源、测试证据、幂等键和需要更新的 Wiki、规则或故障经验。沿用[原有接口](../../docs/interface.md)的提案与审批要求。

```sh
node "$DSH_PLUGIN/close.mjs" --cairn "$CAIRN" \
  --request "$PRIVATE/reviewed.json" --trace "$TRACE"
```

`--request -` 从标准输入读取。可选的 `--trace` 要求任务正常结束、请求的起点 HEAD 和预期记忆版本与追踪一致。任务后已提交新代码时应重新核对新快照，独立提交审核过的请求。宿主调用 `cairn capture -` 后另起进程执行 `cairn closure check`，核对快照、回执和版本。`COMMITTED` 表示有持久回执，`PROPOSED` 表示仍待审批。投影和索引状态分别报告。若中断，先按同一键 `cairn change-get KEY` 查询，同一载荷可重放。不要给同一键换载荷。索引同步、归档和恢复仍由[本机维护命令](../../docs/operations.md)处理。

## 本地工程验证

`make verify` 覆盖静态检查、单元和契约测试。`make test-dsh` 覆盖 Node 插件。下列集成命令只构造临时合成项目。使用全新、专用、可回收的本地 PostgreSQL，先设置 `CAIRN_DSN` 和可信 dsh 可执行文件的绝对路径。请勿对现有部署运行。测试仅在回环接口启动脚本化的合成 SSE 服务，不需要模型密钥。

```sh
export CAIRN_DSH_TEST_BIN="$DSH_BIN"
make verify
make test-dsh
.venv/bin/python -m pytest -q tests/integration/test_dsh.py \
  tests/integration/test_wiki_evidence.py tests/integration/node_case.py
make test-dsh-host
```

`make test-dsh-reader` 和 `make test-dsh-reader-atlas` 用两个独立 dsh 进程访问同一读取端，对照实际发送的首包和版本固定的补读，再修改合成工作树，确认旧地址失效。后者分别运行严格向量和完整混合模式，核对解释器和实际加载模型的复用状态。检索比较的抽样与判分见[独立评测协议](../../evaluation/development/dsh_retrieval/protocol.md)。

`make test-dsh-carry` 从本机 Git 读取 `02cddac` 的产品文件，与本轮显式词法配置按固定 `read` 和只读 shell 动作比较。`make test-dsh-carry-atlas` 改由新版使用严格混合检索，同时核对索引、双路命中、BGE 打分和最终选入。真实 dsh 使用本机模拟传输。核对服务端收到的文本字节、完整请求体、相同行覆盖、故障和复测、原文哈希以及额外补读。此目标需要本地拥有该提交对象。

`make test-dsh-host` 还会检查严格配置在未配置 Atlas 或桥接器忽略检索策略时不产生模型请求。

`make test-dsh-atlas` 另需配置上述专用本机 AtlasRAG、GPU 和 Milvus。该目标实际构建索引，并核对 dsh 请求中的索引版本、排序模式、规则、故障经验、实现、章节和一跳关联。另验证写回使旧索引失效、过期时阻断请求、新增一节后仅构建一份文档并复用其余六份，以及默认配置的读回。随后用只有已缓存 Qwen 编码器的临时 `HF_HOME` 检查自动配置与严格向量正常工作、`--atlas-local` 报告 RRF 降级、严格混合配置发出零个模型请求。原缓存不变。`make test-dsh-semantic` 用合成英文经验检查中文提问、无关问题和缺失路径。`test_wiki_evidence.py` 使用确定性检索替身，只验证证据边界。

验证归档时，另设 `CAIRN_TEST_RESTORE_DSN`，指向本机 `127.0.0.1` 或 `::1` 上与原库不同名的空数据库。每个目标各需新的空库，目标不会清空或删除数据库。记忆仓恢复到新位置，重新绑定同一个合成代码工作树，核对所有文件、Wiki 正文、记录和回执。

- `make test-dsh-restore` 检查重新投影及离线 `cairn_read`，保留语义索引需重建的状态。
- `make test-dsh-restore-atlas` 另用本地 AtlasRAG 重建索引后，从实际 dsh 发起联合检索。

宿主用例执行真实 dsh 工具与 Cairn 读写。合成响应只验证工程行为。见[本轮本地检索与上下文复核](../../evaluation/development/dsh_local/README.md)。[此前 Django 实测](../../evaluation/development/dsh_memory/README.md)只对应冻结快照。

## 旁路校验

在项目外由操作者建立私有目录，目录只允许所有者写入。清单 JSON 文件使用 0600 权限。下面是对项目 shop 工作区 dev 的静态示例，路径相对已绑定仓库。

```json
{
  "schema": 1, "policy_id": "billing", "project_id": "shop", "workspace_id": "dev",
  "roots": ["pkg"], "test_roots": ["tests"], "execution_mode": "static",
  "claim_templates": [
    {"key":"definition", "predicate":"defines_symbol", "subject":"refund",
     "path":"pkg/billing.py", "kind":"function", "requirement":"answer",
     "match":{"all_terms":["refund"]}}
  ]
}
```

安装或临时启动时加 `--preset flash --assessment shadow --verification-policy "$PRIVATE/policy.json" --trace-dir "$PRIVATE/trace"`。trace 目录须事先创建并设为 0700。另写的 assessment 文件只有核对类型、结论、原因和计量。模型看到的材料与 off 相同。验证与 reader socket 不能同时启用。清单被修改后需重新安装，不会自动授权新内容。

不写 match 时在每次任务应用模板。all_terms 要求全部命中。scope 限定三个维度的精确子集。valid_from 和 valid_until 为 Git 提交的左闭右开区间。模糊来源、变动的 source_refs 和自然语言例外需要复核。解析每版最多 16 个文件、1 MiB、六层结构引用、每节点 32 个直接依赖、闭包 128 个声明。分析器不导入项目。运行时谓词只可据新观察判定。

历史回归在具备原 Git 对象的完整仓库通过 `.venv/bin/python -IB evaluation/development/flash/replay.py` 运行。固定清单来自 106 个第一父链版本之前实测的 MCP 发现与 Schema 观察，gold 不由当前提取器生成。回放不运行旧代码。

## 在本轮验证和交付

使用受管的 headless 宿主，在已绑定项目根执行。先用 `--preset flash --assessment off` 核对召回，再试 shadow。只有 assist 注册 `cairn_verify`。它与 `cairn_read` 同属 dsh 工具，项目 MCP 工具仍为原有九个。`--preset flash` 必须显式传入，省略时沿用旧入口。

下面的完整例子仅适用于已经审阅的 `shop/dev` 示例项目，源码在 `pkg`，最低检查为非参数化的 `tests/test_billing.py::test_refund`。替换为本项目的绑定、根、最低集、源码和测试，再逐项审批。执行模式需要 Linux、可信 Python 3.11 环境、项目外的 bubblewrap 及可用的用户和网络命名空间。默认为 `/usr/bin/bwrap`，可用 `CAIRN_BWRAP` 指定受信绝对路径。pytest 检查使用 Cairn 的 Python 环境，需包含 pytest 和受审项目运行依赖。仓库的 `uv sync --frozen` 包含 pytest，单独安装发行 wheel 不会引入 pytest。缺少隔离时不运行项目代码。私有目录、策略和安装目录均由操作者管理。

```sh
umask 077
export PRIVATE="$(mktemp -d /tmp/cairn-review.XXXXXXXX)"
export DSH_PLUGIN="$CAIRN_ROOT/integrations/dsh"
export CAIRN="$CAIRN_ROOT/.venv/bin/cairn"
mkdir -m 700 "$PRIVATE/trace" "$PRIVATE/proof"
cat > "$PRIVATE/approved.json" <<'JSON'
{
  "schema":1, "policy_id":"billing", "project_id":"shop", "workspace_id":"dev",
  "roots":["pkg"], "test_roots":["tests"], "execution_mode":"isolated",
  "claim_templates":[
    {"key":"definition","predicate":"defines_symbol","path":"pkg/billing.py",
     "subject":"refund","requirement":"must_hold"}
  ],
  "probe_groups":[
    {"id":"basis","adapter":"pytest_minimum","endpoint_id":"pytest_v1","minimum_keys":["must"]}
  ]
}
JSON
"$CAIRN_ROOT/.venv/bin/python" -I - <<'PY' > "$PRIVATE/minimum.json"
import hashlib, json
from pathlib import Path
path = "tests/test_billing.py"
ids = ["tests/test_billing.py::test_refund"]
print(json.dumps([dict(
    key="must", require_fresh=True,
    test=dict(runner="pytest", path=path, symbol="test_refund",
              content_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest()),
    expected_cases=[hashlib.sha256(s.encode("utf-8")).hexdigest() for s in ids],
)]))
PY
# 配置检查不调用模型。安装时固定策略的文件摘要，最低清单写入私有 profile。
node "$DSH_PLUGIN/run.mjs" --check --env-only --preset flash --assessment assist \
  --verification-policy "$PRIVATE/approved.json" --minimum "$PRIVATE/minimum.json" \
  --trace-dir "$PRIVATE/trace" --evidence-dir "$PRIVATE/proof"
```

`expected_cases` 来自独立批准的完整 pytest nodeid，按 UTF-8 编码逐个计算 SHA-256，无换行。参数化用例必须列出全部带 `[id]` 的实例。JUnit 的名字摘要不能代用。测试源变更时先复核测试和全集。不能让模型或任务自己重算清单来获得批准。配置检查只验证格式和装配，不能保证实际工作树、环境和运行批准相符。

在允许出站时可冷安装到新的专用目录。下列最后一条命令会发出真实模型请求。演示的临时策略目录销毁后，依赖它的安装不可再用，持久部署应先换成持久的私有策略目录。

```sh
node "$DSH_PLUGIN/install.mjs" --name cairn-flash-v1 --cairn "$CAIRN" \
  --preset flash --assessment assist --verification-policy "$PRIVATE/approved.json" \
  --minimum "$PRIVATE/minimum.json" --trace-dir "$PRIVATE/trace" --evidence-dir "$PRIVATE/proof"
"$DSH_BIN" --profile cairn-flash-v1 --dump-config
"$DSH_BIN" --profile cairn-flash-v1 --permission-mode workspace-write \
  '检查 refund，执行最低回归，并引用本轮证据，单列未覆盖项。'
```

- 只接受 `{"ref":"V1-0123456789abcdef"}` 形态的当前授权。示例值不可重用。送达模型后按实际轮次引用，如 `[C:V1-0123456789abcdef@1]`。模型不能指定路径、命令或端点。旧会话、编辑前、未送达、已撤销的引用不能证实交付。
- 编辑后重新生成当前计划。上次读取的路径、声明和锚点摘要仅用来解释为何重查、重定位或撤销。即使新旧静态投影相同，也需要当前版本的执行证据。可在批准策略顶层填写 `"review_owner":"billing-team"`。可比条件下发生冲突时，核对单列出双方版本、证据、复核人和再次检查条件。插件不会代替维护者批准例外。
- 首包含插件前缀最多 4096 B。其中 off 和 shadow 记忆上限 3672 B，assist 3160 B，核对区 512 B。变更提示每次最多 256 B，验证结果 2048 B。每轮最多两批，发现和输入验证共享 3 s，pytest 共 30 s。只在当前工作树与记忆版本上封存。旧结果不能拼成合格集合。
- `defines_symbol` 只断言静态定义。`mcp_inventory` 只发现工具和公开输入结构。`request_fixture` 只运行固定的 `ChangeRequest.model_validate` 合成输入。后两种适配器绑定批准的 Cairn 工程结构。`pytest_minimum` 只执行批准的 pytest 定位。运行副本限批准根内的 Python 文件，最多 512 个、合计 8 MiB，不挂载项目本身、真实 HOME、记忆库或数据库凭据。依赖真实外部服务、资源文件或自定义运行配置的项目需要另行适配。
- `CHECKED` 表示本轮必需问题已得到有证据的回答。`answer` 可以是可靠否定。`must_hold` 的反证会 `BLOCKED`。缺项和覆盖不全为 `INCOMPLETE`，未可靠收尾为 `UNCONFIRMED`，无必需项为 `NO_REQUIREMENTS`。最低规划的 `RUN / FRESH_REQUIRED` 与本轮实际的 `FULFILLED` 分开。终态写到 stderr 和可选的私有记录。自动化交付仍需读回核对单，不能把进程退出码当作全项目通过。
- `--trace-dir` 供核对计量、请求序号和引用状态。`--evidence-dir` 另存较详细的本轮观察和核对单，两者提前创建为项目外的 0700 目录。禁止提交私有日志和策略。探针只适用于已审阅源码和受信运行依赖，不能证明恶意项目内的观察器完整性。dsh 原生工具、工作树写权限和真实数据出站由宿主另行控制。

### 长任务与工作区变化

在 `assist` 中，Shell 和其他可能写入的工具执行期间暂停读取授权、引用与验证。下一步由受信进程重读绑定、策略、源码指纹和计划。全部相同时恢复原凭据，无需重复插入提示。插件不通过命令字面判断安全性。编辑工具即使失败也撤销旧授权。写入与在途验证重叠时先取消验证，失败的外部 pytest 仍会撤销先前的测试结论。

每个用户回合默认允许 **4 次确认的源码版本变化**。同一批修改多个文件只按刷新时的实际变化计数，外部修改也计入。经批准的长任务可在安装或临时启动时给 `--assessment assist` 加 `--max-changes 16`（可选 1 至 64）。这不会增加探针的批次或时间预算。超限报告 `BUDGET_EXHAUSTED`，本轮保持 `UNCONFIRMED`，需开新一轮。上限约束刷新验证的次数。超限时宿主已经写入的修改仍在工作树中，插件不会自动回滚。策略、任务或工作区标识变化仍会中止。

### 每轮复用核对进程

assist 召回前预热一个专用的 `dsh-assess --host-json --turn-worker` 子进程。召回通过后才经私有管道写入本轮密钥和任务。进程不监听网络，不跨轮共享，不保存测试结果。每次请求重新加载绑定、策略和版本，重建计划。单帧最多 128 KiB，同时一条请求，固定任务、记忆版本和策略，核对请求编号和单调的编辑代数。64 帧后换进程，空闲 120 秒、出错、取消或结束时关闭。新进程不会重置本轮验证次数和时长限额。

编辑仍会撤销旧授权，正在取消的探针必须退出后才能写入。封存后保留独立进程在 `turn/end` 同步复核，降低收尾期间发生漂移的风险。`--trace-dir` 的 `bridge` 事件按 `plan/probe/seal/confirm` 分段计时，`reuse` 表示本次是否复用核对进程。首次 plan 的时间从召回获准后计算，可能与解释器预热部分重叠。插件和 CLI 需要一同升级，旧版 CLI 无法承接新协议。

### 可选的结构化答复

自动消费固定问题时，维护者可以在上面策略的顶层增加一个 `final_answer` 对象。安装时一起固定摘要，只有 assist 执行交付校验。示例中的 `entry_key` 应对应策略中实际的 `defines_symbol` 键。

```json
{"final_answer":{"entry_key":"definition","scope":"checks","citation":"required"}}
```

| scope | 模型必须回答 | 宿主需要的当前证据 |
|---|---|---|
| `definition` | `YES` 或 `NO` | 单个肯定式定义问题，完整文件已读，静态覆盖完整。引用为 `pkg/billing.py#L1-L2` 这样的全文件范围 |
| `checks` | `YES` 或 `NO` | 入口存在，唯一的隔离最低回归有明确的通过或反证，已送达本轮 `cairn_verify` 回执 |
| `repair` | `FIXED` 或 `BLOCKED` | 同 checks，且报告修复成功需要本轮成功编辑和变化的源码指纹 |

模型用相对路径完整读取入口，最后给出 `{"entry":"pkg/billing.py","answer":"YES","cite":""}`。只接受一个平坦 JSON 对象，可带一层 JSON 围栏，原文上限 4096 B。引用必填时，宿主只给省略或留空的字段绑定唯一证据，显式错引会拒绝。策略指定 `"citation":"empty"` 时，即使是合法引用也会清空并记录动作。普通工具的文本回执不能代替签名回执。完整入口的编号读取结果限 64 KiB，须与批准的源码摘要相符并送达后续请求。编辑后动态结论还需重新检查。交付检查不增加模型调用。

校验失败会给出例如 `{"cairn":"REJECTED","reason":"CONCLUSION"}`，不生成替代结论。核对单单列 `answer.status` 和 `action` 或 `reason`。自动化必须同时读取终态、答复状态和具体覆盖范围。可靠的失败反例可使答复被接受、最低回归仍然 `BLOCKED`。流中断、结束时工作树漂移等情况仍可令交付 `UNCONFIRMED`。未启用结构化交付时保留自由文本，只审计其中的 `[C:V…]` 形引用，错引会令交付无法确认。自由文本的其他结论和外部链接没有自动背书。

如果核对单已证明必需条件失败，即使引用错误也保留 `BLOCKED`，同时单列 `answer.status=REJECTED`。没有确定反证的错引会使原本合格的交付变为 `UNCONFIRMED`。

#### 多文件必读清单

固定任务要求同时审阅若干模块时，可以在 `final_answer` 中添加 `read_keys`。下面演示 [M29](../../evaluation/development/flash/multifile/results/README.md) 的两个依赖。将这两段字段放入已有的策略，该策略还需批准 `app` 源码根、隔离模式和唯一的最低测试。

```json
{
  "claim_templates": [
    {"key":"entry","predicate":"defines_symbol","path":"app/pick_bins.py","subject":"pick_bins","requirement":"must_hold"},
    {"key":"prepare","predicate":"defines_symbol","path":"app/remaining.py","subject":"remaining","requirement":"must_hold"},
    {"key":"finish","predicate":"defines_symbol","path":"app/sort_bins.py","subject":"sort_bins","requirement":"must_hold"}
  ],
  "final_answer": {
    "entry_key":"entry", "scope":"checks", "citation":"required",
    "read_keys":["prepare","finish"]
  }
}
```

- 清单省略或为空时保留原来的入口阅读要求。启用后最多再指定 6 个键，在同一策略里各自绑定不同文件的肯定式定义。键须在本次计划中生效。额外定义必须是当前版本、完整且已验证。不能把模型传入的路径或回执当作策略授权。
- 入口和所有附加文件都要用相对路径分别完整 `read`。宿主比对当前文件摘要、带编号的内容、工具调用标识和后续主请求中的实际工具结果。每次结果上限 64 KiB，每个版本最多保留 64 条完整读取记录。工具成功但内容没有送达、分段或截断都不算完整。检测到可能写入时，整个清单失效，须在最后一次编辑后重读全部文件并重新验证。工作区刷新后可以把重读和新的 `cairn_verify` 放在同一批工具调用中。
- 只有合规的结构化答复才能交付。缺少清单证据时返回 `REQUIRED_READ`，本地核对记录的 `missing_reads` 以 1 开始，顺序为入口、再按 `read_keys` 排列。例如 `[3]` 指向 `finish`。入口从未完整送达时仍优先返回 `NOT_DELIVERED`。记录不含正文。失败反例继续独立保留。
- 首包和刷新提示分别受 512 和 256 字节限制。可显示的必读项有 `READ` 标记，空间充足时会另列最终入口。对长路径和被省略的条目，应在工单中写明必读范围。宿主不会改写填错的入口，也不会自动追加模型请求。送达只能证明文件进入过该轮主请求，不能证明模型理解或采用了内容。

用 `make test-dsh-required-reads` 可在与宿主离线验证相同的临时环境中运行[回归场景](../../tests/integration/dsh_required_read_case.py)。此选项在复测之后加入，已发布的 36 题成绩没有使用该选项。

### 同轮核对工具清单和输入边界

[接口核对策略](../../examples/dsh/cairn-interface.policy.json)给出完整的第二个例子。它只适用于具有 Cairn 源码结构、经审阅并允许隔离执行的项目。工作区标识 `shop/dev` 用于一次性测试。对照工具集与 `change_capture` 的公开输入结构摘要来自[已封存的接口观察](../../evaluation/development/flash/inventory.json)末项。切勿从待验版本自动生成验收答案。

| 目标 | 示例的证据与判断 |
|---|---|
| `server` | 静态查找 `src/cairn/server.py` 的异步函数 `serve`，不会触发执行 |
| `inventory`、`capture` | 共用 `discovery` 组的完整分页发现结果。分别核对九个工具的无序集合和 `change_capture` 的输入结构 SHA-256。只发起发现，不调用业务工具 |
| `upper_bound` | 第二组只验证 `create` 合成输入。命题为三个输入都能接受。实际 127、128 项接受，129 项拒绝，命题为 `CONTRADICTED`。`requirement: answer` 要求回答该问题，有证据的反例可以满足调查任务 |
| 最低回归 | 用前例的独立 `--minimum` 清单与 `pytest_minimum` 组指定。宿主自动生成 `test_cases_pass`，不能手工当作模板填入。前两组已经用满预算时，回归另起任务或重新划分经过批准的检查组 |

以下命令只验证清单与 dsh 组装，不导入记忆、不执行目标代码、不调用模型。先由维护者审阅示例、替换项目与工作区标识、确定版本和审批范围，再在项目外保存。已有同名策略应改用新文件。

```sh
umask 077
REVIEW="$(mktemp -d /tmp/cairn-interface.XXXXXXXX)"
install -m 600 "$CAIRN_ROOT/examples/dsh/cairn-interface.policy.json" "$REVIEW/interface.json"
node "$CAIRN_ROOT/integrations/dsh/run.mjs" --check --env-only --preset flash \
  --assessment assist --verification-policy "$REVIEW/interface.json"
```

`claim_templates` 最多 64 条、`probe_groups` 最多 16 组。每轮最多八个声明、两次执行。最低测试优先，再按 `must_hold`、`answer`、`advisory` 排列。必需项超出计划上限会在核对单记为缺口。`advisory` 不单独形成交付要求，`PLANNED` 表示尚未生效。`static` 执行模式没有动态授权。各清单键不能重复，`minimum_` 前缀留给宿主。激活条件与版本范围见[旁路校验](#旁路校验)。

[两组运行示例的回归测试](../../tests/integration/dsh_release_case.py)在新复制的源码上使用真实 dsh 和本机脚本传输。核对单中清单和输入结构使用同一个观察摘要，边界验证使用另一个。两个结果均在后续主请求中出现后才可作为本次引用。

### 升级、停用与卸载

每版使用新名称并保留旧目录。先用 `--dump-config` 核对提供方、主模型、压缩模型、安装位置与策略摘要，再做[离线回环](../../evaluation/development/flash/RESULTS.md)。停用时退出该会话，改用已核验的 Flash off 目录。路由异常时停用整套 profile。新授权需重新安装和开新会话。在没有活动会话时移出或删除自己创建的 `$DSH_HOME/profiles/cairn-flash-v1`，未设置 `DSH_HOME` 时根目录是 `~/.dsh`。独立清理专用的临时策略与日志。无需改写记忆、迁移正式数据库或覆盖其他 profile。
