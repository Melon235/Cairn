# S0 · 仓库与环境审计

2026-12-14，基于 Cairn v0.1 设计和本地代码。下文描述检查当时的状态。

## 边界

- Cairn 起点为空目录，无 Git 历史、AGENTS、贡献规则、CI 或待保留源码。通过 GitHub 仓库元数据、登录身份、`git ls-remote --symref` 确认 Melon235/Cairn 为空、公开、默认 main。已初始化 main，绑定 HTTPS origin。阶段提交和推送仅限本仓，禁止强推。
- 同级 AtlasRAG 的 main 为 `328aaafae4c7c4b0afb0b60271bdd6957a2d5481`，版本 1.0.0。一个未跟踪手册保留原状。其 AGENTS 要求保护冻结契约、生产不依赖测试、禁止提交运行数据。另有独立的 stage/13-enterprise-mcp 检出，未将分支能力归给 main。
- 随包基线 SHA-256 `c08624b70eada952d1b0df1c6708ce84ce24ef54e86e0dd703596023f389f269`。本机未跟踪手册与之不同，后者含 §24A 和局部充分性策略等细化。保留随包 §23、28–34 的维护、混检、父证据边界，实际接口以 pinned main 源码为准。两份手册都不代表测试结果。

## 接口实查

以下路径相对 AtlasRAG 的 `src/atlasrag/`，测试相对 `tests/`。复用边界限定在 Part I 与 Local Evidence，禁止调用问答的 Web 路由。

| 实际入口 | 输入 → 输出 | 已有测试 | 缺口与适配 |
|---|---|---|---|
| `services/sync/scanner.py::KnowledgeDirectoryScanner`、`providers/parsing/routing.py::ParserRouter.parser_for`、`providers/parsing/markdown.py::MarkdownParser.parse` | 固定目录 → SourceFile、构建上下文 → DocumentContainer | stage5/test_scanner.py、stage3/test_markdown_parser.py | 在固定 revision 的私有目录导出，校验文件清单 |
| `services/ingestion/candidate.py::parse_candidate`、`services/ingestion/chunking.py::CanonicalChunker` | 解析后复核内容散列，构造父子块 | stage3/test_source_mutation_flow.py、test_chunking.py | 版本映射在适配层维护 |
| `application/index_sync.py::IndexSyncApplication.run`、`services/indexing/candidate.py::index_candidate`、`services/indexing/publication.py::publish_revision` | SyncRequest → SyncResult，候选校验后发布 | stage4/test_candidate_indexing.py、test_publication.py、stage5/test_index_graph.py | 使用独立 PG 和 Milvus 范围，不能指向已有业务索引 |
| `services/local_evidence/scope.py::PublishedRevisionSnapshotService.load`、`RetrievalFilterCompiler.compile` | PG 当前版本集合及 scope → Milvus 表达式 | stage6/test_scope.py | 原集合指向全部已发布文档，需先与可信当前可见映射取交集 |
| `services/local_evidence/retrieval.py::HybridRetrievalService.retrieve`、`fusion.py::fuse` | LocalRetrievalRequest → Dense / BM25 → CandidatePool | stage6/test_retrieval.py、test_fusion.py | 注入裁剪后的 PublishedSnapshot，两支共享过滤；不可用时报告分支状态 |
| `services/local_evidence/reranking.py::RerankerService.rerank`、`providers/reranker/bge.py::BgeRerankerProvider` | 原查询与候选池 → 排序结果 | stage6/test_reranking_sufficiency.py、providers/test_reranker.py | 仅本地受信输入，失败显式降级 |
| `services/local_evidence/selection.py::UniqueEvidenceSelector.select`、`parent_context.py::ParentContextService.expand`、`repositories/postgres/chunks.py::ChunkRepository.list_by_ids` | 候选池 → 去重 EvidenceRef → LocalEvidence | stage6/test_selection.py、stage10/test_parent_cache.py | EvidenceRef 无全部子块 ID，选择前保留命中映射，校验父块与文档版本 |
| `domain/evidence.py::LocalProvenance`、`LocalEvidence`，`application/local_evidence.py::LocalEvidenceRunner.run` | 证据含相对路径、版本、上下文块 | stage6/test_local_evidence_graph.py | 直接复用本地组件，Cairn 拼接来源与 record_version，不进入回答生成 |
| `runtime/config.py::load_runtime_config`、`runtime/gate.py::RuntimeGate`、`runtime/maintenance.py::MaintenanceCoordinator.run` | 配置、查询租约、排空、维护、恢复 | stage10/test_runtime_admission.py | 多 stdio 进程需另有同一索引互斥，维护时仍可读结构化记忆 |

AtlasRAG Makefile 已有 verify、test-integration、stage6-model-smoke 等入口。S0 只跑选定离线测试，未运行整个 verify、迁移或推理。

## 实测环境

| 检查 | 观察与限制 |
|---|---|
| Python、Git、uv | 系统 3.12.3，uv 提供 3.11.16，AtlasRAG 要求 3.11。Git 2.43.0，uv 0.12.8 |
| AtlasRAG main 隔离环境 | Pydantic 2.13.5，psycopg 3.3.6，pymilvus 2.6.17，pytest 9.0.3，ruff 0.16.4，mypy 1.19.0；无 torch 或官方 mcp 包 |
| 独立 MCP 工作区环境 | 有 torch 2.13.0+cu126、transformers 5.19.0；未装 mcp 分发包。不能据此认定兼容官方 SDK |
| 宿主检查 | Docker 报 PostgreSQL 17.8 和 Milvus 2.6.20 healthy；未读写这些数据库。RTX 3070 Laptop 8192 MiB 可见，Qwen3-Embedding-0.6B、bge-reranker-v2-m3 有本地权重文件，推理留到 S4 |
| Codex | CLI 0.177.4，help 可见 model、mcp、agents。会话提供的模型目录列出 gpt-6.3-astra max/high、gpt-6.2-sol max。CLI 实际账号调用能力 UNKNOWN。没有更改客户端配置或运行额外的 Codex 会话 |
| 执行方式 | 当前会话串行规划和实现，用户准许每阶段独立子代理复核。模型精确标识与 effort 未暴露时记 UNKNOWN。独立复核是职责分离，同一 OS 用户不构成安全隔离 |
