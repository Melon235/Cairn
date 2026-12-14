# 在新会话中实现安全的导入重试

从[仓库首页](../README.md)完成依赖安装。演示所有改动只写入临时业务 Git、独立记忆目录和测试数据库。它提供有固定实现的可执行案例，不能用来估计模型的编码能力。

## 两种入口

```sh
# 本地 Docker，已缓存 postgres:17.8-alpine，自动分配端口和临时凭据
make demo-docker
```

或者，使用[独立临时 PostgreSQL](operations.md#准备测试库)。以下两条任选一条。

```sh
make demo
# 保留本次目录，便于手动比较
.venv/bin/python -I examples/import_demo/run.py --keep
```

第二种方式从环境中读取 CAIRN_DSN。不要用正式业务数据库。脚本会执行迁移，在独立的存储 ID 下写入数据。默认临时文件随进程正常结束清理，数据库内的数据由测试库的所有者管理。带 --keep 时，开头的 directory 事件给出本机私有路径。该路径和其中的配置均不应提交。

## 按输出核对

[演示入口](../examples/import_demo/run.py)用官方 SDK 创建独立的 stdio 服务进程。每次变更都核对完整代码快照、相同载荷幂等重放和 CLI closure check。使用实际的工作区审批代码，审批由验证过固定内容的脚本模拟。演示不修改真实项目的审批或代码。命令行只输出简短事件、标识与示例规则，业务测试结果由 unittest 输出到标准错误。

| 事件 | 实际动作 | 验收 |
|---|---|---|
| F1 | 提交[接口约定](../examples/import_demo/contract.md)和 [SQLite 实现](../examples/import_demo/ledger.py)，运行两个写入测试，从空上下文提交业务规则 | 客户端收到 PROPOSED。批准前没有硬约束。单独的管理员进程核实内容、摘要和预期提交后批准 |
| F2 | 新会话取得 F1 的完整规则与来源，再加入[重试实现](../examples/import_demo/retries.py)并执行[故障测试](../examples/import_demo/check_retries.py) | 第一次提交成功后丢失响应，再次发送相同批次号和内容。两次请求返回同一行编号，库中恰有一行。持续超时最多调用两次。写回一条带关系的实现事实 |
| F3 | 在新进程先查到 F2 事实和原回执，再提交[替代方案](../examples/import_demo/proposed.md)，绑定 F1 的确切版本 | F3 仍为待审，effective 为 false，F1 的记录和版本保持不变。F2 的实现事实只适用于原指纹，新提交下不自动套用 |
| interrupted | 三次闭环达到演示阈值。独立子进程调用真实到期操作，在 BUILDING 状态落库后以 73 退出 | 尚未验证，截止点等于 F3 之后的记忆提交。73 是预期的子进程退出码 |
| verified | 中断后另写一份有理由的 no-op，再运行维护 tick。重试并额外执行 archive verify | 原作业尝试两次，PUBLISHED 且 verified。固定三个回执、两个提案记录、一条关系和五条来源。第四份回执留到下次归档 |
| restored | 恢复到新的空目录，另行绑定同一演示仓，在新进程核对查询与回执 | 规则集合、正文、条件、例外、来源、待审提案和截止点内回执相同。原库可查第四份回执，恢复库返回 NOT_FOUND。PG 已重建，语义索引需另建 |

实际运行示例见 [S8 验收](acceptance.md)和[测量事件](evidence/demo.jsonl)。每轮 ID、提交、时间和摘要会变化。演示把闭环阈值改为 3，正常部署默认 30 次或 7 天。脚本没有安装守护进程、定时器、全局 MCP 或技能。子进程中断仅使用演示进程内的测试注入，CLI 与 MCP 不提供中断接口。

## 保留目录后的手动检查

在同一个已设置专用 CAIRN_DSN 的 shell 中，把 DIR 设为 directory 事件中的 path。比较两个绑定前保持原业务仓不变。

```sh
export PATH="$PWD/.venv/bin:$PATH"
export CAIRN_ARCHIVE_CLOSURES=3
cairn --config "$DIR/original.json" archive status
cairn --config "$DIR/original.json" change-get later
cairn --config "$DIR/recovered.json" status
printf '%s\n' '{"mandatory_only":true}' | cairn --config "$DIR/recovered.json" query -
cairn --config "$DIR/recovered.json" change-get F3
```

恢复后第一处可见差异是作业与调度状态。归档包含完整记忆历史，登记和调度属于原部署。新根不继承原作业队列。两个根中的 F1 回执仍显示提交时的 PROPOSED，当前批准状态应查看有效规则。详情见[绑定与恢复](operations.md#归档和恢复)。
