# Cloud-01　宿主与隔离

基线 [456f5ad](https://github.com/Melon235/Cairn/commit/456f5ad9887ea2f02588f1ba3e579ebeb6406335)，分支 codex/cairn-p1。工作区起始干净，远端 SHA 相同，git fsck --connectivity-only --no-dangling 和 push --dry-run 成功。只在当前已发布的 Debian Cloud 机器执行，无 Actions、快照更新或真实模型请求。此迁移的试点累计 0 会话、0 美元。

## 发现与改动

旧适配只允许四种模式，断网主控的回环与 Docker 发布的 VM 回环也不同。外层 tmpfs 退出后原诊断目录消失。新增仓库内 host.sh，沿用安装缓存和相同二进制的只读挂载。当前工作区的旧入口已保留副本并改为转调，后续快照恢复直接用仓库脚本。普通用户需要可创建嵌套命名空间。安装以外的主控保留断网，专用中继只连接 check.sh 创建的、核对标签和镜像的临时库。中继两侧均不接收密码参数。独立日志目录权限 0700，文件 0600，外层退出后仍能读到本次日志。临时 HOME、源码副本和数据库不作日志导出。

## 验证

- 对 host.sh、run.sh、check.sh 执行 bash -n。ruff check 和 ruff format --check 检查 cloud/codex。均通过。未知模式被拒绝，退出码 2。
- 执行 bash cloud/codex/host.sh smoke 及两次兼容入口 smoke，三次主命令成功。doctor 六项均通过。Python 3.11.16、两条 PATH 均为 Node 24.22.3，Bubblewrap 0.12.0，Docker 29.9.2。与旧冻结环境相比 node、sandbox 不同。108 份来源、两个 Git 历史提交及 Python 对象、dsh 0.2.2-rc.1 的 37 份文件和模块指纹通过。
- 三次真实临时 PostgreSQL 17.8 查询和内层隔离检查均通过。内层采用生产 sandbox_prefix，确认网络命名空间不同、仅回环、无法连接主控端口、无主控凭据、Docker、日志、中继或宿主目录，根只读。第二次外部即时清理断言失败 1 次，稍后已无容器。增加按容器 ID 等待自动删除的检查后，第三次日志权限与即时清理断言均通过。
- 本阶段没有跳过 smoke 检查。完整公开与宿主验收留给 Cloud-02。本次不签发正式许可。
