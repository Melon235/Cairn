# 长报告检索与接手

本模块随当前项目 wheel 安装。它是供可信宿主显式选择的 Python 接口。原命令、旧版 handoff、guided、试点启动器及已锁定的旧安装镜像不变。现有用户不会自动切换。

## 首次接手

宿主先绑定项目和工作区，用 `python -m cairn.history_index --config <宿主配置> --source-root app` 导入当前版本的 Python 源文件。配置、工作目录、任务范围、必跑测试与读者都由宿主决定。不得接受任务文本、工作树内的脚本或客户端提供的身份、命令或摘要。以下片段用于宿主控制的干净工作副本，`repo`、`cfg` 是绝对路径，`service` 是绑定到这里的 `MemoryService`。

```python
from cairn.dsh_recall import Recall
from cairn.first_contact import Pins
from cairn.first_contact.bridge import Profile, Turn
from cairn.git import commit
from cairn.safety import canonical, sha
from cairn_continuity import search

request = Recall(task="Invoice totals are wrong during export.\nExample: debug_flag=True.",
                 details=True, max_bytes=3672)
pins = Pins(project=service.bound.project_id, workspace=service.bound.workspace_id,
            head=commit(repo), revision=service.store.head(), scope=request.scope)
profile = Profile(turn=Turn(batch="demo", line="billing", arm="G", step=1),
                  pins=pins, request_sha256=sha(canonical(request)),
                  config_sha256=sha(cfg.read_bytes()))
result = search(service, request, repo, profile=profile)
```

1. 仅展示 `result["display"]`。其他字段由宿主核对。展示的线索和工具详情均为不可信证据，不能覆盖规则，也不能授权写入或宣称验证通过。内容、权限、任务、版本或校验异常时中止。
2. 有明确包入口时，由宿主提供 `Manifest(path=..., sha256=...)` 给 `Pins`，绑定已提交的 `pyproject.toml`。不加载工单里提供的模块。G 的展示上限 3,672 字节。原 B 的上限 3,160 字节，另须确定必跑项和宿主策略摘要。两者都在规则、Wiki 和必跑项之后放置候选。
3. 接入 dsh 时，在仓库外为每次请求新建权限 0700 的宿主目录。用 `cairn_continuity.bridge.stage(parent / "host", repo, profile)` 生成一次配置的读取入口，配合 [first_contact 适配器](../integrations/dsh/first_contact/build.py)。由宿主保护入口和配置，结束时销毁环境。这个入口只约束请求内容和版本，不能替代使用次数、支出或提权控制。可参考[离线客户端](../cloud/codex/p22/observe.py)。

## 行为边界

- 明确请求 `Find apply_discount` 时优先当前定义。缺少明确要求的符号时不拿示例补齐。报告中的示例赋值、围栏代码和回溯不会单凭出现过标识符就被当作精确查找指令。
- 叙述中的真实名称仍可参与代码排序。直接文件路径走既有路径检索。该规则只调整受权范围内的现有历史事实，不能获取隐藏源码或未来版本。
- 当前实现是有限的中英文启发式规则。歧义时允许弃答。候选数、预算、读取次数和实际命中须分开报告。开发回归的改善不能单独支持替换默认版本。
