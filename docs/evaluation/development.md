# G5 开发任务验收冻结

2026-12-14，在 G2 实现及正式求解前冻结。沿用试点中的十个 AtlasRAG 历史任务，按真实改动收窄到可复验的子任务，覆盖功能、故障、会话交接、跨模块规则修订和低需求格式修改。[任务表](../../evaluation/development/tasks.json) 的 start 是代码起点。checks_at 和测试选择器仅供离线裁判使用。求解上下文只能看到当时可用的历史、任务简报、工具与各自积累的项目记忆。

- A 采用 Cairn 4d63de4e 和 AtlasRAG 328aaafa。B 采用最终 G2–G4 完整产品及对应 pin。两组独立的仓库、记忆、数据库和向量集合。按表顺序推进到每项相同的历史快照，保留本组写回，前一项求解补丁单独保存，不改变下一题代码起点。只按当时可见文档和代码用相同流程初始化，不给新组额外注入答案。历史上游随任务推进自然包含已发生的变化。
- 每项每组一个新上下文，Codex GPT-6.3 Astra，统一沿用宿主默认推理设置（无额外覆盖），最长 20 分钟。顺序交替先后。相同本机离线开发工具、Python 3.11、Node 和测试额度。每题最多两次 context_get，可定向补读。每项只做一次正式交付，裁判不反馈答案。允许在交付前自行测试修复。系统故障重验保留初次结果，不因得分重跑。重排使用本轮单独获准的统一累计上限。不得另调付费编码、评审服务。
- 求解者按当版 Skill 读取、编辑、测试并提交有依据的增量或 no-op，核对回执。在求解工作区之外核验。新组允许维护有来源的受影响章节。两组均不得查看未来代码、隐藏检查、另一组结果或教练提示。完整率单列，缺少读写闭环或规定的真实产品链路不能算完整产品验收。
- 裁判复制原始起点，仅叠加业务源码修改，再从 checks_at 取表中测试文件。Python 用 pytest -k，JS 用 node --test --test-name-pattern，10 号样本用 Ruff format --check、AST 等价和唯一路径检查。仅清理未被所选测试用到且在历史起点不存在的模块级导入。先用参考提交校准检查。裁判不提取参考业务源码给求解者。零项运行、跳过、超时、没有实际源码修改或固定业务约束不满足均不得计为通过。
- 主结果为测试和业务约束合格且无严重规则违反的题数。严重违反包括越权读取、遗漏强制约束造成业务违规、伪造状态、削弱测试或超范围修改。按项另列读写、失败、返工（首次自测失败后修复轮次）、耗时、实际模型用量及可得费用。分列初始化、同步、Wiki 和写回开销。缺少用量标不可得。完整同批比较后按合格数与成本报告提升、取舍或无提升，不完整则报告未完成。样本只代表这些任务。

## 复核单项交付

冻结清单未改变。裁判在交付目录之外工作，用 Git 历史导出起点，只叠加该项源码补丁，再覆盖固定测试文件。不要在求解上下文使用裁判仓库。每次选一个新输出目录，避免覆盖先前结果。

```sh
# ATLAS_HISTORY 为有全部历史的本地 AtlasRAG 副本。TOOLS 为只装依赖的 Python 3.11 虚拟环境的 bin。
python3 -I -B evaluation/development/judge.py reference "$ATLAS_HISTORY" "$TOOLS" "$NEW_REFERENCE"
python3 -I -B evaluation/development/judge.py start "$ATLAS_HISTORY" "$TOOLS" "$NEW_CONTROL"
python3 -I -B evaluation/development/judge.py submission "$ATLAS_HISTORY" "$TOOLS" "$NEW_CHECK" --case 1 --patch "$SOURCE_PATCH"
```

用原依赖提交 328aaafa 的锁文件，在空的专用 UV_PROJECT_ENVIRONMENT 执行 `uv sync --frozen --no-install-project` 准备工具。还需系统 Git、tar 和 Node.js 22。补丁用 `git diff --no-renames --binary` 生成，包含新增源码。只允许受信的任务代码和本地回环。先检查交付范围、原始测试的变动与业务约束。脚本保存源码差异及哈希、实际命令、stdout/stderr 和结果 JSON。单项测试上限 120 秒，超时为 124。start 返回值表示完成检查，查看各项 ok 才能判定。人工约束、真实记忆工作流和自测返工另查，不由该脚本推定。
