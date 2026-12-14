# Cairn

**给编程客户端用的本地项目记忆服务。** 当另一个会话接手工作时，它可以查明哪些规则仍然有效、规则来自哪个提交、上次改动有没有成功写回。Cairn 通过 MCP stdio 和 CLI 提供记忆读写，审批和恢复使用本机管理 CLI。

例如，导入服务可能已经写入数据，但客户端没有收到响应。团队决定重试时必须沿用原批次号。下一位开发者可以在改代码前读回这条规则、适用条件和例外。即使有人刚提出按订单号去重，旧规则也会持续生效，直到新提案通过明确审查。

[安装与操作](docs/operations.md) · [动手演示](docs/demo.md) · [命令与 MCP](docs/interface.md) · [版本验收](docs/acceptance.md) · [试点数据](docs/evaluation/pilot.md) · [设计记录](docs/adr/0001-memory-authority.md)

## 运行一次完整演示

在 Linux 或 WSL 上准备好 Git、Python 3.11、uv 和 Make。以下方式使用本机 Docker 启动一次性 PostgreSQL，在仓库根目录运行。

```sh
uv sync --frozen
# 如果本机尚未缓存该镜像
docker pull postgres:17.8-alpine
make demo-docker
```

演示创建独立 Git 仓库和 SQLite 导入服务。三个会话依次提出规则、读取已批准的规则并实现超时重试、提交待审的替代提案。随后触发到期归档，在构建时中断进程，经独立维护命令重试，再恢复到空数据根。最后一行的 `step` 为 `restored`，会报告回执相等且不含截止点之后的新写入。

演示使用真实 PostgreSQL、官方 MCP SDK 和脚本化管理审批，无需 GPU、模型账号或外部 API。结束后移除本次演示容器和临时文件。已设好专用临时库 `CAIRN_DSN` 时可直接运行 `make demo`，该模式在数据库中保留测试投影和作业记录。见[演示说明](docs/demo.md)和[临时库的准备方式](docs/operations.md#准备测试库)。

没有数据库时，可先运行 `.venv/bin/cairn --help`、`make verify` 和 `make eval-memory-recorded`。

## 三个可以单独检查的结果

| 要回答的问题 | 取得证据 |
|---|---|
| 开始工作前，哪些约束适用 | `context_get` 核对项目、工作区、代码快照和作用域，优先给出完整规则与出处。超预算时明确阻塞，提供固定查询补读 |
| 功能完成后，记忆是否持久化 | `change_capture` 提交增量或说明无变化的理由。用同一个键调用 `change_get` 取回回执。审批、Git 发布、PG 投影和索引各有自己的状态 |
| 换环境后，能否取回同一份记忆 | 管理端将完整 Git 历史和截止点文件写入归档，经隔离恢复、重建 PG 和集合比对后发布。恢复时验证登记摘要，只写入新根，切换需单独绑定 |

```mermaid
flowchart LR
    Client["编程客户端与 Skills"] -->|stdio| MCP["8 个 MCP 工具"]
    MCP --> S["Cairn 服务"]
    Admin["本机管理员 CLI"] --> S
    S -->|核对代码和来源| Code["业务 Git"]
    S -->|提交、提案、回执| Memory["独立记忆 Git"]
    Memory -->|重建投影| PG["PostgreSQL"]
    PG -->|范围与版本| S
    Memory -.->|可选| Wiki["派生 Wiki"]
    PG -.->|可选维护同步| Index["本机 AtlasRAG 与 Milvus"]
    Index -.->|受限证据| S
    Memory -->|固定截止点| Snap["全量归档"]
    Snap --> Check["隔离恢复与比对"]
```

**部署边界**　面向同一受信主机。绑定配置、数据根和凭据留在业务仓外。只读核对代码提交，首次绑定会创建公开的 `.cairn/project.yaml`。审批与恢复仅在本地管理入口。归档不含外部业务仓、凭据、模型或向量库。未安装系统定时器，周期执行需要运维人员另行安排。见[归档恢复指南](docs/operations.md#归档和恢复)。

## 能力与证据

- **客户端**　[三个项目技能](skills)涵盖任务前读取、功能结束写回和归档检查。[兼容性记录](docs/evaluation/compatibility.md)列出 Python SDK、独立 Node 客户端和 Codex 清单发现的实际范围。
- **索引**　基础使用只需要 Git 和 PostgreSQL。本地混检需另备[固定提交的 AtlasRAG、CUDA 模型和 Milvus](docs/adr/0006-local-evidence.md)。依赖离线时保留结构化读取并报告降级。没有 Web 回退。
- **评测**　在[28 个历史任务](docs/evaluation/pilot.md)上，版本组的规则召回率从原文组的 84.13% 增至 95.24%，精确率从 67.09% 降至 58.25%。固定清单通过 7/28，对照为 6/28。试点未测生成式编码解决率。
- **复现**　`make package` 生成 wheel 与源码包。`make test-clean-install` 在新环境只装运行依赖和 wheel，执行完整演示。`make verify-release` 另需[实测服务和宿主](docs/acceptance.md)。各阶段测试、失败及独立复核见[工作记录](worklogs)。
