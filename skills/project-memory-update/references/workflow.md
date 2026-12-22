# 请求说明

从 project_status 拿 project_id、workspace_id、code_snapshot 和 committed_memory_revision，将最后一项用作 expected_memory_revision。添加 change_id、idempotency_key、summary，有知识变更时在 operations 和 wiki_changes 中至少填一项，可在同一提交内同时填写。没有可复用变化时仅填 noop_reason，并说明已检查的范围。

记录来源由 `cairn source 相对路径` 提供真实提交和文件摘要，再填写 source_id 与 kind。工作区的未提交文件不能冒充提交中的来源。规范草案等待管理员在受信 CLI 复核。发生错误时不要把新内容放进之前已提交的键。

可选的本地验收命令为 `cairn closure check --key "$KEY" --change-id "$CHANGE_ID"`。使用当前绑定的工作区和当前代码指纹检查对应的持久回执。代码或未提交改动变化后检查会失败。仅检查记录存在与版本匹配，不能证明候选获批、测试正确、语义索引就绪或 agent 自动调用过技能。

## 怎样写可复用的故障经验

1. 先查同范围的经验与待复核 ID。发现同一机制的旧经验时取完整记录和版本，按版本 `revise`。同一症状可能有多个原因，不能仅按标题合并。
2. 在 `LESSON` 的 conditions 写触发条件，在 body 写最小修复，在 exceptions 写已知例外，在 scope 写适用模块或路径。用 diagnosis.symptom 说明可观察的失败，用 cause 说明已证实的原因，用 regression 描述能区分修复前后的检查和期望行为。不要猜测动机，也不要粘贴历史任务答案。
3. 在同一记录的 sources 里提供已提交的代码和回归测试。diagnosis.cause_source_id 指向 kind 为 code 的项，test_source_id 指向 kind 为 test 的项。测试文件的存在不能证明测试已运行。单独记录本次实际运行结果。若证据不足，省略 diagnosis，只写已核实的事实或如实说明缺口。
4. 有已批准的设计取舍时，按其适用范围用 justified_by 关联。新增设计决策仍走提案审批。仅当页面能解释排查顺序、跨文件关系或例外时才更新页面，避免复制规则原句。写回后核对回执和版本，下一次读取要重新验证来源。

## 何时写页面

初次建立时只为能从已确认记录和已提交文件说明的项目入口及少数常用流程建页。没有可靠来源时保留缺口。不得从现状猜测设计动机。此后根据改动与来源的交集更新相关页面，检查 pending 或 stale 状态，禁止整库改写。

1. 先用 `wiki_get` 的 `{"page_id":"import-retry","view":"latest"}` 获取整页。不要把 section_id 限定的单节响应写回整页。用本次读取的 memory_revision 和 latest_page_version 做双重版本检查。
2. wiki_changes 的每项包含 op、page_id、title、kind、scope、sections、references。创建时 op 为 create。更新时 op 为 update，expected_page_version 取最新整页版本。每节保留 section_id、title、body，仅修改有依据的部分。去掉所有服务生成的字段。
3. 对已有依据，references 使用 memory_id、record_version 和 source_ids，回读的 sources 需按 source_id 转换。同批记录可以用零起点的 operation_index 加 source_ids。引用待审 proposal_id 时只能得到 PENDING。待审页不能替换现行解释。批准后按正式记录重新核对来源和段落，再以新幂等键提交。遇到 REVISION_CONFLICT 重新读取和审查差异。
4. 持久回执中的 wiki_results 记录写入时状态。页面索引是否就绪以之后的 wiki_get 为准。语义同步由管理员在维护窗口内执行。只做机械改动且无可复用变化时写入有理由的 no-op。

## 把本次验证交回给下一会话

- 保存 `diagnosis.verification` 时写 1–6 个 invariants、1–8 个 checks。每项含唯一 check_id、failure_mode、exercise、expected。已有测试时填 runner（pytest、node_test 或 unittest）和同一记录的 test_source_id，对应 test 来源须含 symbol。至少一项引用 diagnosis.test_source_id。没有已有检查的风险改填 gap，省略定位和 runner。不能编造测试。
- 先发现 change_capture 的 schema。支持时用 `lesson_reviews` 提交本次对已读经验的核对。每项带 memory_id、record_version 和 results。每个结果带 check_id、status、note。执行后的 PASSED、FAILED 另附 evidence_id，指向本请求 test_evidence 中有相同文件、摘要和 symbol 的 test 来源，使用当前 HEAD。可给所选测试一个新 source_id。证据只表明文件存在，实际运行情况由客户端负责。
- 未执行填 NOT_RUN。受环境限制填 BLOCKED。不适用填 NOT_APPLICABLE。三者均写具体原因，省略 evidence_id。没有定位的 gap 不能当作旧测试通过。新测项或未提交测试的实际结果单列。过期、无效或来源已变化的版本不得提交为当前检查，改用来源复核流程。
- 例子。若用例来自当前已提交文件，可填 `{"check_id":"retry","status":"PASSED","evidence_id":"retry-test","note":"执行指定用例，退出 0，1 项通过"}`。另一个环境缺口可填 `{"check_id":"restart","status":"BLOCKED","note":"无重启隔离环境"}`。按真实输出填写。写回后逐项比对回执。遗漏结果由服务记为 NOT_RUN。没有提交整份 review 时，服务不知道使用过哪些经验。
- 沿用了交接时的基线，且本次未在最终代码上执行该项，可填 `{"check_id":"retry","status":"NOT_RUN","note":"交接时仅在起点验证过，交付版本未复跑"}`。可复用的本次结果按实际对应关系报告，检查数和执行次数分别记录。

## 核对最终版本

按交付时的完整代码和测试快照检查最低回归，区分交接成功、本次实跑以及中断后的缺失。plan-handoff 的 remaining 只反映宿主列出的最低集。即使为空，也要核对本次新增行为和经验中未被覆盖的边界。历史 gap 无原测试来源时保持 NOT_RUN 等可证实的状态，另在 note 记录新增测试的文件、触发动作与实测结果。不要替换 check_id、沿用旧版本证据或自动发布新经验。

若有新增回归，分开写明命中的 check_id、触发条件、正常对照、预期和两次实际观察。必要时注明关联断言位置与实际失败原因。REVIEW_DIFFERENCE 只说明同一用例由失败变为成功。未验证的边界、旧接口缺失、收集错误和跳过项分别列明。封存、写回和读回回执是独立动作。仅获本地交付授权时保留快照和报告，向获准宿主移交写回操作，只有核对回执后才能报告已入库。
