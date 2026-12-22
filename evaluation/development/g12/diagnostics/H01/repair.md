# H01 的扫描统计

冻结后，一份实作在管线标识更新、文件替换但内容相同时发现重解析统计遗漏。参考和等价副本都用新增数加内容变动数推算解析次数。单个文件的真实解析次数是 1，两份对照都返回了 0。题面要求按实际调用记账。

在独立副本中增加一次扫描内的局部计数器，只有在真实解析位置才加一。成功时和其余统计一起发布。失败时沿用上次成功集。补充例单独验证两个文件在管线更新后的重新解析与后续缓存复用。不改原参考提交、正式计量或首交记录。

~~~diff
--- a/src/atlasrag/mcp/local_runtime.py
+++ b/src/atlasrag/mcp/local_runtime.py
@@ -119,7 +119,11 @@


 def _document(
-    file: DirectoryFile, grant: _Grant, previous: _Document | None
+    file: DirectoryFile,
+    grant: _Grant,
+    previous: _Document | None,
+    *,
+    on_parse: Callable[[], None] | None = None,
 ) -> _Document:
     if (
         previous
@@ -144,6 +148,8 @@
     else:
         if file.raw is None:
             raise ValueError("Missing verified source bytes")
+        if on_parse is not None:
+            on_parse()
         parsed = parse_local_document(file.path, file.raw)
         parser_name = parsed.parser_name
         passages, index_size = _index(parsed)
@@ -342,7 +348,13 @@
     def domain_security(self) -> LocalDirectoryMcpRuntime:
         return self

-    def _scan(self) -> tuple[dict[str, _Document], os.stat_result, bytes | None]:
+    def _scan(self) -> tuple[dict[str, _Document], os.stat_result, bytes | None, int]:
+        reparsed = 0
+
+        def on_parse() -> None:
+            nonlocal reparsed
+            reparsed += 1
+
         with ExitStack() as opened:
             root = opened.enter_context(directory_fd(self.root))
             parent = (
@@ -375,7 +387,9 @@
             for file in scan_files_at(
                 root, text_paths=grants.keys(), cached_stats=cached_stats
             ):
-                doc = _document(file, grants[file.path], previous.get(file.path))
+                doc = _document(
+                    file, grants[file.path], previous.get(file.path), on_parse=on_parse
+                )
                 size += doc.index_size
                 if size > (128 << 20):
                     raise ValueError("Corpus term index exceeds limit")
@@ -383,7 +397,7 @@
             witness = raw if recent else None
             if not snapshot_matches(parent, self.manifest.name, before, witness):
                 raise ValueError("Publication manifest changed during scan")
-            return docs, before, witness
+            return docs, before, witness, reparsed

     async def _admission_refresh(self) -> None:
         job = self._pending_refresh
@@ -418,7 +432,9 @@
     def refresh_stats(self) -> dict[str, int | bool]:
         return self._refresh_totals.copy()

-    def _report_publication(self, docs: dict[str, _Document]) -> dict[str, int | bool]:
+    def _report_publication(
+        self, docs: dict[str, _Document], reparsed: int
+    ) -> dict[str, int | bool]:
         before = self._docs
         shared = docs.keys() & before.keys()
         changed = {k for k in shared if docs[k].file.content_hash != before[k].file.content_hash}
@@ -430,13 +446,13 @@
             generation=last["generation"] + 1, added=added,
             removed=len(before.keys() - docs.keys()), changed=len(changed),
             regranted=grants, unchanged=len(shared) - len(changed) - grants,
-            reparsed=added + len(changed),
+            reparsed=reparsed,
             passages=sum(len(v.passages) for v in docs.values()),
         )

     async def _refresh_once(self) -> None:
         try:
-            docs, manifest_stat, witness = await asyncio.to_thread(self._scan)
+            docs, manifest_stat, witness, reparsed = await asyncio.to_thread(self._scan)
         except (OSError, ValueError, RecursionError):
             async with self._lock:
                 self._valid = False
@@ -447,7 +463,7 @@
                 }
             raise
         async with self._lock:
-            current_totals = self._report_publication(docs)
+            current_totals = self._report_publication(docs, reparsed)
             touched = set() if self._valid else set(self._states)
             revoked = set()
             for key in self._docs.keys() | docs.keys():
~~~
