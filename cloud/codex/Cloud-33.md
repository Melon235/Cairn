# Cloud-33　P2.2 F 语境修订和安装复验

[修订前的反例和范围](p22/revision.md)已记录。示例、引用和否定中的命令会干扰正文，通用动作与同一词的多个别名也会造成误续接。产品 [9195f69](https://github.com/Melon235/Cairn/commit/9195f696e2e05b9e052f307c5cb614820fd40f96) 针对这两类问题修正。自编的 53 个中英文反例由原来的 5 个通过提高到 53 个通过。合入后，相关专项测试 148 个通过。[复验程序](p22/unseen.md)在 [3cb13aa](https://github.com/Melon235/Cairn/commit/3cb13aa11833770568432b06ccec4a1dce8ebdad) 固定。锁版前公开检查 1,957 项通过。

## 对照结果

在空目录创建全新的观察和接收记录。只读使用已封存的输入，各组重建 wheel 和数据。以下结果分别与原轮逐行一致，不增加独立样本数。文件名中的 `final-` 指这一轮确认，不能视为生产发布。

| 复验 | 关键结果 | 新证据 |
|---|---|---|
| [A](Cloud-27.md) 长报告 | 90 题各两次。G、B 每组首次接手、明确查询、长报告首项都是 18/18，负例误报 0/36。108 次详情和 288 次本地回环请求 | [180 行 CSV](p22/final-reports.csv) 与[复算表](p22/final-reports.json) |
| [B](Cloud-28.md) 相邻会话 | 2 次初始加 30 次分叉。每组正确读取 8 次、正确弃答 7 次。6 次验签与 24 次越界或过期拒绝通过 | [接续记录](p22/final-sessions.json) |
| [C](Cloud-29.md) 四组对照 | 8 个区组各 4 份。8 次实际顺序读取并修改，4 次改变选址，8 次验证后更正。72 次客户端启动、296 次回环请求 | [使用记录](p22/final-factors.json) |
| [D](Cloud-30.md) 独立成品判定 | N 2/8、G 3/8、V 4/8、B 6/8。24 份局部通过中 9 份成品未通过。10 个注入缺陷全部被发现 | [安装结果](p22/final-release.json) |

32 份交付和 12 个对照再次从头重建。两轮各 1,804 项安装行为检查，结果完全相同。重新验证了 C 的实收证据与 D 的输入绑定。A 的 CSV 逐字节一致，B 与 C 的行、D 的行和控制表逐项一致。安装收据 3,553 个文件，摘要 `9b820ed8ab6c8760ed7ac293e8f770c855dd94daf15762e5d704cf9b6d714108`。新安装和签收使用自己的摘要，不能复用早期身份。

这组只能说明封存的旧用例未回退。更长时间线下的[换题错误](Cloud-35.md)仍然存在。报告可能因为过滤掉有用的复现上下文而丢失候选。盲测必须独立报告，不能从 18/18 推断未见工单的实际表现。

## 可复核断点

在本阶段提交用 `bash cloud/codex/p22/lab.sh` 分别加 `confirm-audit`、`confirm-session-audit`、`confirm-factor-audit`，再用 `bash cloud/codex/p22/release.sh confirm-audit` 和 `confirm-rebuild` 复核。上述入口已在保管主机完成核对。

| 文件 | SHA-256 |
|---|---|
| final-reports.json | `deb12f1609ec1b854b6da3f6f5243352b331a163a0fb397fe506af9bfec105c0` |
| final-sessions.json | `1e8d61c5700eb94ea5442cf6927ab6ba52b05de812802db589dc45c0ce85c510` |
| final-factors.json | `f966e744cc37cc3ec8e93a65f3b599ccb335b59f588af1be7795e9584c0341c5` |
| final-release.json | `5f335b297a6ca67af2665558bd1d31bc7976b70afcadd6968bfe41ae011499bd` |

试点 37 位关账、38 冻结、缺签收不可重试。未接触真实提供方或账户，预算和启动保护不变。
