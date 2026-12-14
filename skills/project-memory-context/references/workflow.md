# 调用说明

```json
{"task":"核实导入重试","phase":"plan","scope":{"paths":["src/importer.py"],"modules":["ingestion"]},"token_budget":6000}
```

将实际 project_status.code_snapshot 放入请求。phase 取 plan、implement 或 review。未提供可比较的范围时，检查 unresolved_scope_count 并补齐信息。全集用 memory_query，省略 scope 表示当前视图全范围。游标过期后从第一页重查。Web 不提供后备检索。
