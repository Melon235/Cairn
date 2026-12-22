# Django 对照的复核与复现

## 不调用模型的复核

在 Cairn 源码根可以只读复核冻结时的代码、四道题和已记录的数字。要求 Python 3.11 或 3.12。

```sh
python3 -B evaluation/development/dsh_pr/summary.py --recorded
```

此命令重算两组汇总和版本指纹。它不会访问凭据，不会重跑 Django、dsh 或数据库。`frozen.json` 中的源文件哈希对应试验时的代码。更新代码后请在当时版本核查。精确的服务端缓存命中、完成时间、输出和价格无法承诺复现。

### 用留存的首交离线复判

原机私有证据位于本次 `.runtime/dsh-pr-712c8e9`。模型请求已经结束。复判只需要本机 Docker、原始公共 Git 镜像、预装依赖和封存材料。下列命令从仓库根执行，不连接数据库或模型。

```sh
export G="$PWD/evaluation/development/dsh_pr"
export W="$PWD/.runtime/dsh-pr-712c8e9"
export R="$W/django.git"
(cd "$W/proof" && sha256sum --check --quiet SHA256SUMS)
W="$W/proof" python3 -B "$G/verify_metrics.py"
python3 -B "$G/rejudge.py"
```

`rejudge.py` 重新截取四个起点，核验每个起点的文件和 Git 可达对象，移植封存的八份改动并校验工作树指纹，再从头执行行为评分和故障检出。程序核对全部测试 ID、结果及冻结判分。模型输入与 token 仅能从记录核对，不能由离线复判重新产生。私有目录不包含在源码发行包中。

## 在新私有目录重建输入和行为对照

使用本机 Linux 或 WSL、Git、uv、Node 22、已安装的 `@deepseek-ai/dsh 0.2.2-rc.1`、ripgrep、Unix 套接字形式的本地 Docker 和已缓存的 `postgres:17.8-alpine`、`python:3.12`。运行脚本需要带 PyYAML 的系统 Python 3.12，产品用 `uv.lock` 指定的 Cairn Python 3.11 环境。镜像内须可执行本机的 Node 和 rg。不要使用远程 Docker 上下文或共享业务数据库。保证 `.runtime` 为本人所有，不要把用户工作树交给评分脚本。

```sh
set -euo pipefail
umask 077
uv sync --frozen
export G="$PWD/evaluation/development/dsh_pr"
mkdir -p .runtime
export W="$(mktemp -d "$PWD/.runtime/dsh-pr.XXXXXX")"
export R="$W/django.git"
mkdir "$W/inspect" "$W/empty"
# DSH_BIN 指向已安装的 @deepseek-ai/dsh 的可执行文件
export D="$(dirname "$(realpath "$DSH_BIN")")/../../.."
export D="$(realpath "$D")"
test -f "$D/@deepseek-ai/dsh/package.json"
docker image inspect python:3.12 --format '{{.Id}}' > "$W/inspect/image"
git clone --bare --shallow-since=2024-01-01 --single-branch --no-tags \
  https://github.com/django/django.git "$R"
uv pip install --target "$W/deps" --python /usr/bin/python3.12 --only-binary :all: \
  asgiref==3.14.0 sqlparse==0.6.1 PyYAML==6.0.5 tblib==3.2.2
python3 -I -B "$G/bases.py" 4
python3 -I -B "$G/pg.py" up
trap 'python3 -I -B "$G/pg.py" down' EXIT
.venv/bin/python -I -B "$G/seed.py" 22025 22040 22177 22331
python3 -B "$G/host.py" B A
python3 -B "$G/profile_smoke.py"
python3 -B "$G/judge.py"
python3 -B "$G/verify_metrics.py"
python3 -B "$G/freeze.py"
```

`bases.py` 只选 `selection.json` 中前四条。末两条是未使用的候选，未进入正式分母。起点按各自合并哈希及提交数回退，和当前上游 HEAD 无关。本轮公开镜像 HEAD 为 `75c356457b9c742933124e6dc2eb7422135c5c30`。校准要求起点测试通过、上游最终实现及补充测试通过、放回缺陷能被相应断言或运行错误捕获。同步前后会核对可达对象、历史顺序、来源和回执。每次新建库的记忆 ID、回执、时间和提交哈希会不同。比较 `facts_sha256`、`history_sha256` 及起点树可以核对内容同源。

`host.py` 通过本机模拟响应验证 dsh 工具往返。`profile_smoke.py` 使用本机回环响应和一次性虚拟凭据验证安装路径。两者都不调用外部模型。Docker 里的 dsh 本身没有外网，仅允许通过单次会话的本地通道请求模型、读一份指定的记忆，以及记录测试。主机发出 HTTPS 请求，凭据不在模型容器内。两组都关闭网页、子代理、标题生成和自动重试。日志仅留用量、封存、工具计数与测试证据，模型对话存于容器临时内存并随退出清除。

## 单独授权才运行的正式复现

以下步骤会产生新的 DeepSeek 费用和公开代码出站。保持上方的专用数据库和环境变量有效。先审阅 `$W/freeze.json`、`protocol.md`、数据范围和计费规则。`meter.py` 使用本次 [DeepSeek 官方费率](https://api-docs.deepseek.com/quick_start/pricing/)，新运行前核对价格是否变化。不要将旧轮的调用许可用于新轮。没有相应授权只运行前面的离线检查。

```sh
python3 -B "$G/smoke.py" --live-synthetic
python3 -B "$G/run.py" --live-frozen "$(sha256sum "$W/freeze.json" | cut -d' ' -f1)"
python3 -B "$G/grade.py"
python3 -B "$G/summary.py"
```

结果生成在 `$W/results.json`。`runs/*/session.json`、`finish.json`、`checks.json`、`wire.json`、`verdict.json` 和 `observed.json` 分别保存会话摘要、封存状态、自测、输入注入核对、判分及测试 ID。用量见 `meter.json`，持久记录不含模型的输入和输出正文。`finish.state=sealed` 只说明产物已封存。判定交付要联合看退出码、最终回复、最后一个模型结束原因、上游及新增测试。请求次数只统计发往服务端的请求，超过会话上限被本机拒绝的下一步单独记录。

若只复核旧证据，不要启动新请求。`pg.py down` 校验本次容器标签和 ID 后仅回收对应数据库及专用卷、清除临时连接文件。上方 shell 的退出处理已包含该命令。请妥善保管私有目录和历史材料。
