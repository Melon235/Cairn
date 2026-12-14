# S0 · 仓库审计与实施规划

基线为空仓。任务与交接见[实施路线](../docs/planning/implementation-plan.md)，精确模型及 effort UNKNOWN。当前会话实现，独立子代理审查。变更为 docs/planning 的审计、路线、验收、风险，docs/adr 的 0001、0002 和本记录。

## 执行证据

| 命令 | 退出 | 范围与结果 |
|---|---|---|
| `sha256sum --check CONTENTS_SHA256.txt` | 0 | 附件 31 个列入文件匹配 |
| `git status -sb`、`git rev-parse HEAD`、`git worktree list`（AtlasRAG） | 0 | 版本、入口、未跟踪文件见[审计](../docs/planning/repository-audit.md) |
| `git ls-remote --symref https://github.com/Melon235/Cairn.git HEAD 'refs/heads/*'` | 0 | 起始无远程分支 |
| `codex --version`、`codex --help`、`codex mcp --help` | 0 | CLI 能力，未调用模型 API |
| `docker ps`、`nvidia-smi --query-gpu=name,driver_version,memory.total,memory.used --format=csv` | 0 | 宿主实查，沙箱不允许相同访问 |
| 下列 AtlasRAG 定向单测 | 143 / 0 | 首次沙箱挂起后人工终止。宿主相同选择 45 passed，0 skipped，0.92 s |

```bash
# 在 AtlasRAG main，禁用测试缓存与字节码
PYTHONDONTWRITEBYTECODE=1 timeout 75 .venv/bin/python -m pytest -q -p no:cacheprovider \
  tests/stage3/test_markdown_parser.py \
  tests/stage6/{test_scope,test_retrieval,test_fusion,test_reranking_sufficiency,test_selection}.py \
  tests/stage10/test_runtime_admission.py
```

未运行 Cairn 产品测试、真实数据库接入、GPU 推理或宿主调用。知识维护为 BOOTSTRAP_NO_MCP。下一任务为 S1 领域与存储，详见实施路线。

## 独立复核与 gate

初审树 `26be7890507c8002da3779b8ccc3a1a1eb58ccea`。依复核建议补记树标识，在 ADR 0002 说明包级复用和拟定接口。SDK 协议兼容性 UNKNOWN，留到 S3 实测。七份 Markdown 的本地链接和围栏检查、`git diff --cached --check` 均退出 0。

独立审查 PASS。复核者重算 31 项校验和、源码入口、两套环境、容器和 GPU，文档检查退出 0。独立 pytest 在沙箱 timeout 12 退出 124，在宿主使用上述选择和 `python -B` 复跑退出 0，45 passed in 0.76s。未验证真实数据库操作、推理、全量 verify、产品和账号。S0 gate PASS，范围仅审计与规划，无未关闭的正确性阻塞。
