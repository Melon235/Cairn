# ADR 0006 · 本地 AtlasRAG 与证据发布

S4 落实 [ADR 0002](0002-atlasrag-adapter.md)。Cairn 使用独立进程和独立库。只支持 [AtlasRAG 固定提交](https://github.com/Melon235/AtlasRAG/tree/328aaafae4c7c4b0afb0b60271bdd6957a2d5481) 的 Markdown 路径，索引和查询都由本机服务持有配置。AtlasRAG 源码保持原状。

## 运维边界

本文记录最初实现。当前的进程复用和维护操作见[运行指南](../operations.md)及[增量发布约定](0013-incremental-publication.md)。

先执行 `cairn migrate`。专属 PostgreSQL 数据库另行使用该提交的 `ATLASRAG_POSTGRES_DSN` 和 `alembic upgrade head` 初始化。专属 Milvus 实例需支持原生 BM25。禁止共用问答部署或通过其他程序并发修改专属库、集合。服务进程在仓库之外设置以下变量。

| 变量 | 约定 |
|---|---|
| CAIRN_ATLAS_ROOT | 经信任的原始检出绝对路径，固定 HEAD，src 目录干净 |
| CAIRN_ATLAS_PYTHON | 安装 AtlasRAG 依赖、PyTorch CUDA、Transformers 和 pymilvus 的独立 Python 3.11 绝对路径 |
| CAIRN_ATLAS_DSN | 独立本机 postgresql URI，主机 127.0.0.1，库名以 cairn_atlas_ 开头，不支持额外查询参数 |
| CAIRN_MILVUS_URI | 仅 http://127.0.0.1 加端口 |
| CAIRN_MILVUS_COLLECTION | 以 cairn_ 开头，限小写字母、数字、下划线 |

预置 Qwen/Qwen3-Embedding-0.6B 和 BAAI/bge-reranker-v2-m3 在上游固定版本的本地缓存。模型配置引用上游常量。离线模式，禁止下载和远程模型代码。使用本机 CUDA 0，释放嵌入模型后再加载 BGE。没有联网补充、会话缓存、生成模型或远端重排。只传必要环境变量，不把项目正文或连接串放进命令行。服务端校验目标地址并限制 Python socket，原生库与本机程序仍属受信计算环境。高要求部署应另配操作系统出站限制。

## 清单、水位和故障

管理员在维护窗口运行 `cairn index sync`。服务连接持有 PG 排他 advisory lock，排空共享读取。子进程在 Atlas 库内另持一把会话锁限制 GPU 并发。索引期间抓取一次当前 Git 视图，允许继续提交新 capture。当前工作区仅导出适用的 accepted 版本，文件名绑定存储、工作区、随机批次、记录和版本。独立目录封存前后及索引完成后均验文件集与散列。DocumentBuildRunner 完成每个文档的解析、构建与验证。全部成功后用单条 SQL 发布 mappings 与水位。崩溃留下的导出和不可见向量可由管理员核对，没有自动删除。重试生成新批次，空间随维护次数增长。

检索前按最新投影、范围和精确版本求交。使用受限的 PublishedRevisionSet 编译同一对文档和版本的过滤条件。检索子块进入本机 BGE 前复核内容与 ID。RRF、唯一父块选择、PG 扩展后再校验父级散列、原始来源和子块关系。调用期间工作区状态改变时要求重读。已同步水位表示上次发布成功，不能证明当前依赖在线。读时遇到维护、落后、断连、缺证等情况分别标记，保留结构化规则。结构化列表本身已覆盖可见新记录，未另建词法引擎。

一次查询一个冷启动进程，适合小规模验收。若配置缺失、超时、并发 GPU 被占用或任一路报错，允许降级。移除该组变量即关闭适配；权威 Git 和 PostgreSQL 投影不受影响。需要全量恢复时重建索引，不保存 GPU、Milvus 或模型状态。

不可用与成功分支都重新检查工作区记忆和代码版本。可选分组内部按首次语义命中排序，同分保留稳定顺序。只有当完整的结构化条目已经放进预算，才允许附带对应版本的父块。避免片段脱离原条件、例外和验证等级。

使用上游 DEFAULT_CHUNKER_BEHAVIOR_VERSION（chunker-v7）、schema-v1、representation-v1 及本地模型生成 Part I 指纹 `91562c1705cc9f7cac47cf8447422afccc225bf2904aff3bb490d5c356c853f1`。构建与读时分别比对指纹。旧映射不可继续使用，升级后需执行 index sync。
