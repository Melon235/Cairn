# H02 关停开始与拒绝新工作之间的空档

一条新增回归在参考和等价对照上均触发测试替身缺少 state 的异常。参考在独立任务中关门，任务排队到真正执行前，协调器仍可接收工作。补充例提供完整的可信状态和持有中的查询，用事件标出 shutdown 开始后第一次暂停。通过新租约是否实际进入来复核，避免把替身报错直接解释为产品错误。

独立修复副本在关停任务发布后立即拒绝协调器新操作及新租约，保留已进入操作的排空与清理机制。兼容性检查只在导出副本运行。题面没有要求固定的事件循环轮次数，此项不追加到首交判分。

~~~diff
--- a/src/atlasrag/runtime/coordinator.py
+++ b/src/atlasrag/runtime/coordinator.py
@@ -114,9 +114,15 @@
     def tasks(self) -> InFlightTaskRegistry:
         return self._deps.tasks

+    def _check_admission(self) -> None:
+        # The published job closes admission before its first scheduled step.
+        if self._shutdown_job is not None:
+            raise RuntimeShuttingDownError
+
     def _begin_operation(self, kind: TaskKind) -> asyncio.Task[object]:
         """Track the current task as owning runtime resources until settlement."""

+        self._check_admission()
         current = asyncio.current_task()
         if current is None:
             raise RuntimeError("runtime operation requires an asyncio task")
@@ -194,6 +200,7 @@
     @asynccontextmanager
     async def local_evidence_lease(self) -> AsyncIterator[bool]:
         """Track local evidence work through maintenance and shutdown, without a web probe."""
+        self._check_admission()
         lease = await self._deps.gate.acquire_query()
         try:
             current = self._begin_operation(TaskKind.QUERY)
@@ -244,6 +251,7 @@
                 raise RuntimeNotReadyError
         finally:
             self._deps.tasks.unregister(current)
+        self._check_admission()
         lease = await self._deps.gate.acquire_query()
         try:
             current = self._begin_operation(TaskKind.QUERY)
~~~
