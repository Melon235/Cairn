# ADR 0012 · 同一批次中的记忆与 Wiki 章节

沿用[版本化正文](0010-versioned-wiki.md)、[原子发布](0006-local-evidence.md)和[受限重排](0011-bounded-ranking.md)。控制库不增加表。投影按工作区与整个权威页面集合核对。索引同步在维护窗口内生成新批次。一次查询只用一个已发布映射，结束前再核对记忆和代码。

## 发布与读取

后续的[增量发布约定](0013-incremental-publication.md)保留此处的逻辑文档身份，补充物理文档的复用及复核规则。

- 记忆沿用原文档名、构建管线和序列化。章节名绑定命名空间、批次、类型、页面 ID、页面版本和章节 ID。正文由页标题、章节标题、原始 Markdown 组成。视图摘要加入有序章节身份。无 Wiki 的旧映射仍按原格式校验。
- `cairn index sync` 仅纳入有效记录和当前已发布的章节。每条记忆的来源文件须在所指提交和当前 HEAD 上通过内容核验。每页依赖的所有记录、版本和选定来源须同时有效。待审更新保留上一版可用正文。新页未获批准不进入索引。结构化硬规则继续单独选择，来源变化通过 stale_references 提醒复核。
- 检索先筛页面范围和每个依赖记录的范围，再将精确文档与修订交给 AtlasRAG。每次查询只发送这些记录和章节的候选文本。返回的父块核对已发布 SHA-256、父子关系、记录或页面身份。命中旧向量也不能重新激活已撤回、变更或跨范围的信息。
- `wiki_get` 对当前发布版本逐节核对上次成功映射。全部一致且索引配置可用时 index_status 为 READY，否则为 NOT_INDEXED。无关回执可使全局出现 INDEX_LAG，未变的章节可以继续使用。维护中检索返回 ATLASRAG_MAINTENANCE，映射不可用则返回 INDEX_UNAVAILABLE。页面定向读取独立于语义服务。READY 指存在匹配的发布映射，实时检索可用性由查询单独判定。

## 输出和边界

`wiki_context` 按检索顺序对同一章节去重，每次最多五个父块对应的章节。保留原始章节文本、页面和版本、引用记录版本及其来源 ID。引用对应本包中的完整记录。每页至多 32 个来源。正文标记为无授权效力的外部证据。只有在所依赖记录完整放入上下文后才放入解释，解释未能放入时也不提供它的父块摘录。

`supporting_documents` 用 document_kind 区分 memory 和 wiki。前者提供 memory_id、record_version 和 sources，后者提供 page_id、page_version、section_id 和分组的 references。二者均保留真实父块或表和命中子块。CAIRN_RELATIONS=1 时再由适用的规则与直接命中的记录沿登记边展开一跳，单次最多八个不同邻居。页面引用不再用作新的递归起点。CAIRN_WIKI 只控制既有派生导航。

字节上限包含元数据、正文、条件及来源。按需提高 token_budget 或用 wiki_get 定向读取。coverage.wiki_omitted 记录因空间或缺少完整依赖而未装入的命中章节数，relation_omitted 记录省略的邻接项。硬规则总量超过预算时整体转入分页读取。模型实际 token 单独见 rerank_trace。
