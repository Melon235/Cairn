# 从干净检出复核 P1.8

[综合报告](../../Cloud-15.md)包含两组按相同协议执行的离线排演。第一组使用开发主机上已有的安装。第二组每场都来自一个空目录和新安装。两组使用同一版本的执行源码，安装元数据与文件系统执行位有差异。这个区别会改变完整运行清单。

## 只读核对两组表格

在仓库根目录执行。使用系统 Python 和公开数据，不需要数据库、私有记录或网络。核对故障顺序、模拟金额、签名计数、交接结果、分组、身份和前后树的一致性。两组三场分别判定。比较时只省去每次尝试的计时列，每一组的计时顺序仍由 `verify` 逐行检查。

```bash
python3 -B - <<'PY'
import csv
from cloud.codex.p18.series import HERE, verify, verify_matrix

def records(base, name):
    with (base / name).open(encoding="ascii", newline="") as f:
        return list(csv.DictReader(f))

clean = HERE / "clean"
assert __debug__ and verify_matrix() == {"STOPPED": 5, "FROZEN": 9, "CLOSED": 6}
primary, second = verify(), verify(clean)
assert primary == second
assert records(HERE, "arms.csv") == records(clean, "arms.csv")
def events(folder):
    return [{k: v for k, v in row.items() if k != "elapsed_s"}
            for row in records(folder, "stress.csv")]
assert events(HERE) == events(clean)
all_runs = records(HERE, "series.csv") + records(clean, "series.csv")
for column, count in (("signer", 6), ("tip", 6), ("manifest", 2), ("artifacts", 1)):
    assert len({r[column] for r in all_runs}) == count
print("ORIGINAL", primary)
print("CLEAN INSTALLS", second)
print("ARTIFACTS", all_runs[0]["artifacts"])
PY
```

[新安装的逐次尝试](stress.csv)、[分组](arms.csv)与[场次](series.csv)采用[原三场](../README.md)相同的字段和审计程序。两份 `series.csv` 中的签名身份摘要、末项摘要和用时应分开核对。公开表格本身不能恢复签名服务。

## 核对 Git 内容

以下为该提交受检范围内的 Git 文件核对。建议在独立检出的本次提交运行。逐个核对本地文件与 Git 对象，按 Git 中的可执行标记计算摘要。需要安装依赖。这里只回答执行源码是否一致。后面的完整运行清单还会核对实际执行位、生成文件和新增输入。

```bash
.venv/bin/python -B - <<'PY'
import hashlib
import subprocess
from cloud.codex.p18.recovery import FILES, TREES, ROOT, digest

def scope(name):
    parts = name.split("/")
    return name in FILES or (
        any(name.startswith(group + "/") for group in TREES)
        and "__pycache__" not in parts
        and not (name.startswith("cloud/codex/") and name.endswith((".md", ".csv")))
    )

tree = {}
entries = subprocess.check_output(["git", "--no-replace-objects", "ls-tree", "-r", "-z", "HEAD"])
for entry in filter(None, entries.split(b"\0")):
    meta, raw = entry.split(b"\t", 1)
    mode, kind, oid = meta.split()
    path = raw.decode()
    if not scope(path):
        continue
    source = ROOT / path
    assert kind == b"blob" and mode in (b"100644", b"100755")
    assert source.resolve() == source and source.is_file() and source.stat().st_nlink == 1
    data = source.read_bytes()
    assert hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest().encode() == oid
    tree[path] = [int(mode, 8) & 0o111, hashlib.sha256(data).hexdigest()]
assert __debug__ and len(tree) == 904
assert digest(tree) == "fd638a9f6b0bcb45f566b987072362227028499c33269bffa8c83e703149adf3"
print("GIT", len(tree), digest(tree))
PY
```

## 核对实际安装

请使用带有本项目锁定工具的全新 Cloud 开发副本。不要覆盖已有工作区。准备材料时以 `umask 022` 检出本提交的受版本控制文件。只对新检出设置该值。安装和测试使用 `umask 077`，工作目录的父目录仅所有者可进入。安装前不复用其他版本的 `.venv`、`build` 或 `src/*.egg-info`。原主机的 `SOURCES.txt` 与 `PKG-INFO` 都可以用 [01c5c9c](https://github.com/Melon235/Cairn/commit/01c5c9ccd394ad95cdddd31fbe8e1c26c0f9fb11) 的锁定构建重现。这只用于解释历史差异。新检出应使用当前版本的安装产物。

本次使用预先核对的 Python 3.11.16、uv 0.12.8、锁定的 setuptools 83.0.0 和本地包缓存。在独立断网安装环境中运行下列命令。需要预先备妥依赖缓存，如缺失应先单独准备公开依赖。只挂载当前临时检出，不挂载已有仓库、正式状态或凭据。

```bash
umask 077
UV_LINK_MODE=copy uv --offline --no-config sync --frozen --python 3.11.16 \
    --no-python-downloads --reinstall-package cairn-project-memory
.venv/bin/python -B - <<'PY'
from cloud.codex.p18.series import HERE, verify

print(verify(HERE / "clean", current=True))
PY
```

三个新安装都得到 910 项，摘要为 `53432fd46366c31892f29906bcd260a3dbac3be3ade66b7f550c56a7a66eb229`。原开发主机用 `.venv/bin/python -B -m cloud.codex.p18.series --current` 验证[原三场](../series.csv)。该命令只对原安装的完整清单放行。两个入口都对实际运行环境做精确对照。换机或重新安装时不要改旧表、忽略元数据、改变现有文件权限或在失败后改选另一份表来获得通过。

若要复跑，在每份新安装上按[主复验说明](../README.md)检查环境和故障用例。每份安装运行一场 `stress`，按顺序完成全部三场。必须为各场建立新的合成身份、工作区、日志及独立的临时 PostgreSQL，不能挪用已有记录或重新使用原批次的发送许可。应重新计算部署清单并单独保存新测量数据。
