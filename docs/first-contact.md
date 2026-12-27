# 首次接手与记忆核对

`cairn.first_contact.search` 是可选的本机 Python 接口。用于回答“当前工作区里哪里值得先看”。入口匹配最多说明已发布的声明和打包清单有关联。它不证明需求已经实现、程序能正确执行、测试通过，也不能产生一次交付的授权。

## 谁提供哪些信息

- 受信宿主先核对项目与分组，只读绑定当前工作区、完整代码提交、记忆修订、已批准的任务范围。选择是否信任当前包的 `pyproject.toml` 和本组上次已签收的提交。用事前核对的材料登记摘要，保管在受测仓库之外。不能在每次读取时从待检文件自签发许可。
- 用户任务仅进入 `Recall` 的文本。模型无权提供绑定、清单、上次提交、必跑检查、范围、长度预算或额外搜索指令。范围由宿主同时传入 `Pins` 和 `Recall`。两者不一致就拒绝。未限定的默认范围应当只用于已经批准整个项目可见的工作区。
- `previous` 是完整的 Git 对象名。宿主先检查上一轮签收、链路和分组归属。读取器检查当前 HEAD 或其直接父提交、单父历史、1 到 4 个变更的 Python 路径和后续路径不重叠。仅凭一个 SHA 无法验证签收身份。缺少证据时省略该字段，不能使用另一组或参考解的提交。
- 只把返回的 `display` 作为不可信参考资料展示给客户端。宿主保留 `memory` 的版本和作用域，用于 `cairn_read` 的二次检查。检索分支、字节计数等在 `retrieval` 内，不向任务泄露原始记录或其他候选。

```python
from cairn.dsh_recall import Recall
from cairn.first_contact import Pins, search

# service、checkout、approved、minimum 均由受信宿主传入
pins = Pins.model_validate(approved)
request = Recall(
    task=task,
    scope=pins.scope,
    minimum=minimum,
    details=True,
    max_bytes=3160,
)
visible = search(service, request, checkout, pins=pins)["display"]
```

## 证据与空结果

读取器沿用原上下文构建器的权限、生命周期、冲突、规则、来源摘要、最低检查和展示预算。新排序仅作用于范围内的导入历史。当前实现最多保留三条支持性实现线索。超出预算的项仍由原投影处理。没有实现线索时仍展示适用规则、经验和必跑项。只有基于新鲜源码的已发布定位才能用作入口，不从文档字符串、提交消息或清单描述推测代码。

| 宿主记录 | 含义 |
|---|---|
| `DIRECT` | 显式 Python 路径或宿主指定意图保留原词法读取。不能同时指定前次提交 |
| `ENTRY` | 当前清单和主题支持一个入口，优先展示该文件中相关的已发布定义 |
| `SYMBOL` | 带下划线的明确符号名匹配已发布定位 |
| `PREVIOUS` | 明确要求继续上轮，或在当前任务独立支持的相近候选里按上轮交付消歧 |
| `MATCH` | 当前定义、模块和标识符提供独立的匹配依据 |
| `AMBIGUOUS`、`ABSENT` | 并列冲突或缺乏依据，不追加导入实现。仍可能有用户明确发布的事实 |

可选清单必须是 Git 当前提交中的普通 `pyproject.toml`，不接受链接、工作区改动、内容摘要不符、敏感信息、超过 64 KiB 或超过 32 个脚本条目的输入。只识别常规扁平布局和 `src` 布局下的 `[project.scripts]` 简单模块与函数。多个可能源、显式重映射、类、重绑定或不受支持的声明不能作为打包入口。只读 TOML、Git 和受限语法树，不执行构建后端或导入项目。自然语言匹配包含有限的中英词表，不能代替代码审查。

## 核验

在 Cloud 已按 [CLOUD.md](../CLOUD.md) 准备公开材料后，逐次执行以下命令。数据库只在隔离测试时临时创建。数字表可在没有数据库和模型的情况下独立复核。

```bash
bash cloud/codex/p20/check.sh edges
bash cloud/codex/p20/check.sh opening
bash cloud/codex/p20/check.sh regression
python3 -B -m cloud.codex.p20.quality
```
