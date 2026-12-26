# 检查打包入口、升级与恢复

适用于已配置 `cairn dsh-release` 的本机操作者。产品须为可用标准库启动的 Python JSON Lines 程序，入口为 `__main__.py`。用 `python -I -m cairn.acceptance` 同时检查原最低测试、原成品示例和多进程行为。它不修改记忆、不审批、不连模型。它也不能替代任意 HTTP 服务、外部数据库或完整系统的验收。

## 准备

1. 使用新安装的 Cairn、Linux、Bubblewrap 和固定的 Python 测试环境。进入已绑定的业务工作区根目录。不要在受测仓库中存放绑定、验收策略或答案。
2. 先准备[原有发布策略](../src/cairn/dsh_release.py)。私有目录归操作者所有、禁止组和其他用户写入，两个输入文件均使用绝对路径、禁止符号链接，权限设为 0600。
3. 在新的场景文件中固定审核过的发布策略原始字节的 SHA-256。用旧版写入状态时，填写该版本的完整 Git 提交号。必须能在本地读取，且在当前分支的祖先链上。新旧包使用相同的 `package_roots`，旧版本从 Git 直接读取，不切换工作区。两个包相同则不接受升级验证。
4. 审查并独立保存场景文件的 SHA-256。启动时从受信记录传入摘要，防止被替换的文件自行提供新摘要。场景文件和基础策略分别限制在 128 KiB。

下例使用计数程序。把两个占位值替换为实际审核值。只验证新包时省略 `previous_commit` 和涉及旧版的场景。

```json
{
  "schema": 1,
  "policy_sha256": "<64 位小写十六进制>",
  "previous_commit": "<40 位小写十六进制>",
  "scenarios": [
    {
      "key": "explicit-step",
      "batches": [
        {"version":"current","examples":[
          {"key":"four","request":{"step":4},"expected":{"count":4}}
        ]}
      ]
    },
    {
      "key": "upgrade",
      "batches": [
        {"version":"previous","examples":[
          {"key":"seed","request":{"seed":7},"expected":{"seeded":7}}
        ]},
        {"version":"current","examples":[
          {"key":"read","request":{},"expected":{"count":8}}
        ]},
        {"version":"current","examples":[
          {"key":"restart","request":{},"expected":{"count":9}}
        ]}
      ]
    }
  ]
}
```

## 运行

```bash
"$VENV/bin/python" -I -m cairn.acceptance \
    --config "$PRIVATE/binding.json" --policy "$PRIVATE/release.json" \
    --plan "$PRIVATE/scenarios.json" --plan-sha256 "$APPROVED_PLAN_SHA256"
```

- 每个场景独享一次性断网沙箱。每个批次新开解释器，同一场景里的批次共用临时目录。一个批次可以连续发多个请求。外层只将请求送入沙箱，按顺序严格比较返回的 JSON 对象，布尔值和整数分开判断。外部策略、期望、工作区、数据库及个人环境留在沙箱外。
- 默认只允许新版本，或旧版升级到新版。若需验证灾后回退，单独建立 `"rollback": true` 的场景，依次用旧版备份、新版处理、旧版恢复。场景必须显式给出输入和期望。程序只检查实际返回结果，建议恢复后再读一次。最多 16 个场景，每个场景 32 个批次，整份计划最多 512 个示例。
- 基础发布检查不通过时不执行扩展场景。通过时重新核对当前打包摘要、运行环境、工作树、记忆版本及两个策略文件。验收总时间共同计时，额外每个场景最多 30 秒。原有 dsh 回合内探针与此命令独立，原 3 秒限制保持不变。
- 退出码 0 且 `disposition=PASSED` 表示指定的全部检查通过。退出码 2 表示失败或无法确认，检查 `modules`、`product` 和 `scenarios`。退出码 1 表示配置、版本或环境错误。只有当前运行有效，不能把不同运行的通过项拼在一起。
- 结果含摘要、示例标识和失败清单。仅在本机查看，禁止把真实验收输入、答案及未脱敏输出交给受测程序或提交到 Git。

完整公开样例见[安装包回归测试](../tests/integration/p17_release.py)。在专用 Cloud 主机运行 `bash cloud/codex/p17/check.sh product`，它会用本机缓存重新打包并安装，启动一次性 PostgreSQL，最后打印 `CLEAN`。
