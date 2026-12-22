# 调用说明

```json
{"task":"核实导入重试","phase":"plan","scope":{"paths":["src/importer.py"],"modules":["ingestion"]},"token_budget":6000}
```

将实际 project_status.code_snapshot 放入请求。phase 取 plan、implement 或 review。未提供可比较的范围时，检查 unresolved_scope_count 并补齐信息。全集用 memory_query，省略 scope 表示当前视图全范围。游标过期后从第一页重查。Web 不提供后备检索。

`project_status.wiki` 提供页面总数、需复核数和最多 32 个页面提示，truncated 为真时不能声称清单完整。按需调用 `wiki_get`，例如 `{"page_id":"import-retry","section_id":"identity"}`。核对服务返回的 current、page.page_version 和 page.references。章节显示的是解释。按引用的 memory_id 与 record_version 确认完整规则及来源。多个来源时同时核对 source_id 和所属记录。

INDEX_LAG 时只有上次成功批次中仍有效的证据可用。命中解释可能因完整依赖无法放入而省略，检查 coverage.wiki_omitted。WIKI_STALE 或 WIKI_REVIEW_REQUIRED 需要从已提交原文核对。RERANKER_DEGRADED 时只按回退顺序使用已有证据。不要把 UTF-8 预算当作模型 token。

coverage.wiki_deduplicated 统计与所引硬规则完全相同而折叠的章节，原文可经 wiki_get 读回。可选记忆来源变化时，默认只提示 stale_references。显式读取时如有 source_status=NEEDS_REVIEW，应先重新核验。对 LESSON，先匹配 conditions、scope 与 exceptions，再用 diagnosis.cause_source_id 和 test_source_id 找到代码和测试。通过当前故障现象和回归检查判断原因是否相同。不可把上一次的结论直接作为本次测试结果。

## 把经验变成本次验证清单

1. 先读硬规则和例外，再检查 `lessons[].diagnosis.verification`。同模块命中只给出候选。记录哪些条件已满足、哪些例外阻止迁移。invariants 属于当时的适用范围，无审批效力。
2. 对每个 checks 项，用 check_id 记录失败方式 failure_mode、触发动作 exercise、预期行为 expected。沿 test_source_id 到同一记录的 sources，核对 path、symbol、code_commit 和 content_sha256。runner 是测试工具的提示。自行查明本项目的环境、工作目录、入口和权限。不要拼接 shell 命令，不根据记忆开启网络、收费调用或修改部署。
3. 例如 pytest 可从仓内测试文件和测试名定位，node_test 可用 Node 测试器按名称筛选，unittest 可按模块与用例名定位。先确认测试存在且覆盖相同风险。分别验证当前改动的正常、故障和恢复行为。旧测试通过不代表新路径已验证。若只给 gap，保留具体缺口，可另行设计本次检查。
4. coverage.lesson_checks_omitted 为预算未装下的检查数，空间不足时可能省略。coverage.complete 为 false 时，用原 scope 和 `{"kinds":["LESSON"],"limit":10}` 组合请求 memory_query，按 next_cursor 续读并核对同一记忆版本。未解决的范围要先补齐。勿将清单缺席解读为无需测试。

## 避免重复验证

先列出本次新增或改变的行为，把受影响的旧约定与保留项分开。优先写一个在起点失败、修复后通过的例子，再在最后一次生产改动后合并执行相关回归。同一文件和其中的单个节点不要重复安排，参数化测试需要核对全部实例。确有隔离诊断、偶发故障复查、强制验收等理由时可以复跑。

宿主可能直接展示本地 `cairn plan-checks` 的结果。它是可选 CLI，不是 MCP 工具。COVERED 只说明宿主报告过同一输入的一次完整成功。核对交接来源、测试环境与工作树是否仍一致。RUN 表示尚需实测，REVIEW_SOURCE 要先核实来源。不得根据记忆正文、旧回执或没有对应运行记录的清单自行推定 COVERED。工具缺失时照常核对实际运行证据。

## 交付前的最低回归

1. 按项目规范和验收清单保留明确要求的全部检查，再沿受影响的调用点列出需要保持兼容的正常、拒绝和恢复行为。列出本次新增或修改的用例。若旧约定已经被新任务明确替换，保留差异和未通过原因，不能把整份文件都视为过期。
2. 宿主提供 `plan-handoff` 时，minimum 为宿主指定的下限。先读 remaining 对应的文件与符号。SATISFIED 仅表示本次同一快照的匹配执行已完整通过。HANDOFF_ONLY 允许省去重复的起点诊断，交付仍需实跑。更改测试文件、参数清单、生产代码或环境后重新核对。无工具时用实际命令和日志逐项检查。
3. 从适用的历史经验中找一个旧测未防住的输入或状态转换，写出操作前提、动作、可观察结果。例如核对边界值的完整往返，或在中断后重试并确认旧状态失效。用独立断言验证，不能只检查不抛异常。UNMAPPED 表示原检查未和当前清单匹配。ADD_REGRESSION 的新增测试单列证据，不填成历史检查通过。
4. 收尾查看每个参数实例的最近一次完整执行，分开列明通过、失败、阻塞与缺失。切勿把两个不完整的结果拼起来。改动范围超出原计划时补充受影响的检查。只在有重试依据时重跑原样失败。

## 把历史缺口写成可复核的断言

- 先核对 applicability、conditions 和 exceptions。把 failure_mode 改写成可判错的行为，以 exercise 准备触发输入，再按 expected 选择当前公开接口上能观测的输出、副作用、次数或后续状态。历史经验与本次契约冲突时以当前契约为准。
- 读取 examples 指向的原测试与断言，核对内容摘要。保留一组正常对照，只改变一个风险条件。比如验证重试时，让首次请求失败后再成功，并断言结果与实际调用次数，再验证不可重试错误只调用一次。只判断没有异常通常不足以识别错误实现。
- 为适用缺口新增一个可单独运行的测试。若宿主支持按名称关联，可用 `test_<check_id>` 作为顶层函数名，也可由宿主显式提供定位。名称、行号、assert 和 raises 的存在都不能证明行为已覆盖。
- 保存同一组新增测试在干净起点和当前交付快照上的两次原始结果。检查失败是否来自目标行为。导入错误、缺少新 API、夹具失败或等待超时都需要单列。未出现差异时核对输入或另加能被错误行为触发的断言，不要求已有正确行为在起点失败。
- 查阅 assertions 的 step。WRITE_TEST 表示尚无关联，CHECK_ASSERTION 要检查可见断言，REVIEW_SOURCE 要先核对文件和版本。RUN_BASELINE 和 RUN_CURRENT 提醒补实测，CHECK_BASELINE、CHECK_CURRENT 和 CHECK_CASES 提示核对失败原因、用例集合和两次证据。NO_DIFFERENCE 或 REVIEW_DIFFERENCE 都需要人工判断。不得把变化的用例数当作有效断言数，也不得用新测项代替 minimum。
