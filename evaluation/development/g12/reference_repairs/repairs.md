# G11 参考补丁的 G12 离线修复副本

按原提交只应用下列差异，在临时导出中核验，不更改任何原始参考、题面或得分。H04 另保留已领取但未获槽位时停止的语义及原异常消息，作为加强约束。

## H01 · 2ae5bec97ae1eaffa67a90ff8c62af7c9c1ec0d8

~~~diff
--- a/src/atlasrag/server/events.py
+++ b/src/atlasrag/server/events.py
@@ -87,7 +87,6 @@
         self._max_progress_bytes = server_config.max_progress_event_bytes
         self._max_response_bytes = server_config.max_response_bytes
         self._loop = asyncio.get_running_loop() if loop is None else loop
-        self._loop_thread_id = threading.get_ident()
         self._state_lock = threading.Lock()
         self._accepted_event = asyncio.Event()
         self._wakeup = asyncio.Event()
@@ -135,6 +134,22 @@
     def is_closed(self) -> bool:
         return self._closed

+    def _outside_loop(self) -> bool:
+        try:
+            return asyncio.get_running_loop() is not self._loop
+        except RuntimeError:
+            return True
+
+    def _set_on_loop(self, event: asyncio.Event) -> None:
+        if not self._outside_loop():
+            event.set()
+            return
+        try:
+            self._loop.call_soon_threadsafe(event.set)
+        except RuntimeError:
+            if not self._loop.is_closed():
+                raise
+
     def mark_admitted(self, trace_id: str) -> None:
         """Bind the authoritative trace_id after real coordinator admission."""

@@ -150,8 +165,8 @@
                 return
             self._trace_id = trace_id
             self._accepted_frame = frame
-        self._accepted_event.set()
-        self._wakeup.set()
+        self._set_on_loop(self._accepted_event)
+        self._set_on_loop(self._wakeup)

     def observe(self, event: ProductionObservation) -> None:
         """Accept an observation without blocking or waiting for a slow consumer."""
@@ -168,7 +183,7 @@
         frame = format_sse_frame("progress", projected.model_dump_json())
         if len(frame) > self._max_progress_bytes:
             return
-        outside = threading.get_ident() != self._loop_thread_id
+        outside = self._outside_loop()
         if self._loop.is_closed():
             return
         with self._state_lock:
@@ -255,7 +270,7 @@
         self._set_terminal_frame(format_sse_frame("error", payload.model_dump_json()))

     def _set_terminal_frame(self, frame: bytes) -> None:
-        outside = threading.get_ident() != self._loop_thread_id
+        outside = self._outside_loop()
         with self._state_lock:
             if self._closed or self._terminal_frame is not None:
                 return
@@ -269,7 +284,7 @@
             self._closed = True
             self._discarded += len(self._buffer)
             self._buffer.clear()
-        self._wakeup.set()
+        self._set_on_loop(self._wakeup)

     def pop_progress_nowait(self) -> bytes | None:
         with self._state_lock:
--- a/src/atlasrag/server/app.py
+++ b/src/atlasrag/server/app.py
@@ -330,6 +330,10 @@
                         continue
                     terminal_frame = channel.terminal_frame
                     if terminal_frame is not None:
+                        # No further progress is admitted after terminal publication.
+                        # Drain anything accepted since the preceding empty pop.
+                        if channel.has_pending_progress():
+                            continue
                         await self._send_with_timeout(
                             send,
                             {
~~~

## H03 · 729567514393a2b73ff7b6418fad3f02a81ce558

~~~diff
--- a/src/atlasrag/services/rag_core/query.py
+++ b/src/atlasrag/services/rag_core/query.py
@@ -97,9 +97,15 @@
                 if not isinstance(output, QueryRewriteOutput):
                     reasons.append("INVALID")
                     continue
-                rewritten = QueryRewriteOutput.model_validate(
-                    output
-                ).retrieval_query.strip()
+                try:
+                    rewritten = QueryRewriteOutput.model_validate(
+                        output
+                    ).retrieval_query.strip()
+                except AttributeError:
+                    # A forged model can lack Pydantic state. The provider call
+                    # itself is outside this narrow recovery boundary.
+                    reasons.append("INVALID")
+                    continue
                 rewritten.encode("utf-8")
             except (ProviderResponseError, ValidationError, UnicodeError):
                 reasons.append("INVALID")
~~~

## H04 · cbf73961c170152d4e9082eb41991325ca3fed61

~~~diff
--- a/src/atlasrag/services/sync/execution.py
+++ b/src/atlasrag/services/sync/execution.py
@@ -156,8 +156,11 @@
         scan: ScanSnapshot,
         pipeline_fingerprint: str,
         target: RecoveryTarget | None,
+        cancelled: Callable[[], bool],
     ) -> BuildExecutionItem:
         async with self._semaphore:
+            if cancelled():
+                raise asyncio.CancelledError
             try:
                 if target is not None:
                     return await self._resume(action, scan, target)
@@ -256,7 +259,7 @@
                 raise ValueError("stale recovery")
             targets[t.document_id] = t
         it = iter(enumerate(actions))
-        results: dict[int, BuildExecutionItem | Exception] = {}
+        results: dict[int, BuildExecutionItem | Exception | asyncio.CancelledError] = {}
         owner = asyncio.current_task()
         original = owner.cancelling() if owner else 0
         stopped = False
@@ -273,7 +276,12 @@
                         scan,
                         plan.pipeline_fingerprint,
                         targets.get(action.document_id),
+                        lambda: stopped or bool(owner and owner.cancelling() != original),
                     )
+                except asyncio.CancelledError as err:
+                    if stopped or (owner and owner.cancelling() != original):
+                        raise
+                    results[i] = err
                 except Exception as err:
                     results[i] = err

@@ -299,7 +307,7 @@
         items = []
         for j in range(len(actions)):
             result = results[j]
-            if isinstance(result, Exception):
+            if isinstance(result, (Exception, asyncio.CancelledError)):
                 raise result
             items.append(result)
         return BuildExecutionSummary(
~~~

## H05 · 5084e8f8d00851738c99ce485a59f5dc0d908c42

~~~diff
--- a/src/atlasrag/services/indexing/failure.py
+++ b/src/atlasrag/services/indexing/failure.py
@@ -18,6 +18,14 @@
 )
 from atlasrag.services.indexing.ports import Clock, IndexingUnitOfWorkFactory
 from atlasrag.services.ingestion.mapping import load_document_parse_metadata_envelope
+
+
+class PreflightLimit(RepresentationInputLimitError):
+    """Retain the candidate against which preflight ran, before state transition."""
+
+    def __init__(self, actual: int, budget: int, original: StoredDocument) -> None:
+        self.original = original
+        super().__init__(actual_bytes=actual, max_bytes=budget)


 def classify_index_failure(error: BaseException) -> FailedStage | None:
@@ -45,7 +53,7 @@
     *,
     clock: Clock,
 ) -> StoredDocument:
-    """Fail only the matching INDEXING candidate in one short explicit commit.
+    """Fail only the matching indexing or preflight candidate in one short explicit commit.

     The caller holds the whole-build document lease. Provider operations and
     retries are outside this capability. No error contents are persisted;
@@ -69,8 +77,15 @@
             raise InvariantViolationError
         document = StoredDocument.model_validate(document)
         source = canonical.source
+        origin = IngestionStatus.INDEXING
+        if isinstance(error, PreflightLimit):
+            if document != error.original or document.ingestion_status not in (
+                IngestionStatus.CHUNKED, IngestionStatus.INDEXING,
+            ):
+                raise InvariantViolationError
+            origin = error.original.ingestion_status
         if (
-            document.ingestion_status is not IngestionStatus.INDEXING
+            document.ingestion_status is not origin
             or document.document_id != canonical.document_id
             or document.relative_source_path != source.relative_source_path
             or document.file_name != source.file_name
--- a/src/atlasrag/services/indexing/candidate.py
+++ b/src/atlasrag/services/indexing/candidate.py
@@ -19,6 +19,7 @@
     CanonicalCandidate,
     load_canonical_candidate,
 )
+from atlasrag.services.indexing.failure import PreflightLimit
 from atlasrag.services.indexing.ports import (
     CandidateIndex,
     Clock,
@@ -145,10 +146,21 @@
         for i, c in enumerate(retrievable):
             width = 0
             if max_batch_bytes is not None:
-                width = len(builder.build(c).dense_text.encode("utf-8"))
+                try:
+                    width = len(builder.build(c).dense_text.encode("utf-8"))
+                except RepresentationInputLimitError as error:
+                    # Attribute both violations to the caller's batch limit.
+                    budget = (
+                        max_batch_bytes
+                        if error.actual_bytes > max_batch_bytes
+                        else error.max_bytes
+                    )
+                    raise PreflightLimit(
+                        error.actual_bytes, budget, candidate.stored_document
+                    ) from error
                 if width > max_batch_bytes:
-                    raise RepresentationInputLimitError(
-                        actual_bytes=width, max_bytes=max_batch_bytes
+                    raise PreflightLimit(
+                        width, max_batch_bytes, candidate.stored_document
                     )
             if i - left == batch_size or (
                 i > left
~~~

## X01 · 8747b1291d0f9337ffe1a6cb1af097d4e2765492

~~~diff
--- a/src/atlasrag/services/local_evidence/reranking.py
+++ b/src/atlasrag/services/local_evidence/reranking.py
@@ -94,11 +94,11 @@
         except OverflowError:
             return pool.model_copy(update={"degraded": True})
         ranked = sorted(
-            zip(candidates, map(float, scores), indices, strict=True),
+            zip(candidates, scores, indices, strict=True),
             key=lambda t: (-t[1], t[2]),
         )
         reranked = tuple(
-            _with_score(candidate, score) for candidate, score, _ in ranked
+            _with_score(candidate, float(score)) for candidate, score, _ in ranked
         )
         return CandidatePool(
             candidates=reranked + tail,
~~~

## X04 · dd4753c7bfdddf48618a5626d43aff4918bb575e

~~~diff
--- a/benchmarks/ingestion/readiness.py
+++ b/benchmarks/ingestion/readiness.py
@@ -126,6 +126,6 @@
         return CorpusReadinessResult(
             status=status,
             expected_sources=len(expected),
-            published_sources=len(evidence.published_source_paths),
+            published_sources=len(published),
             reasons=tuple(sorted(set(reasons))),
         )
~~~
