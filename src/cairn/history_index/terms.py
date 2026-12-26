"""Read one Recall request from stdin. Search local BM25 with Chinese technical synonyms."""

import argparse
import re
import sys
from pathlib import Path
from types import MappingProxyType

from ..binding import load
from ..dsh_recall import Recall, recall
from ..dsh_search import focus
from ..errors import CairnError
from ..safety import MAX_FILE, canonical, scan
from ..service import MemoryService

TERMS = MappingProxyType(
    {
        "命令行": "cli",
        "入口": "entry",
        "配置": "config",
        "路径": "path",
        "字符串": "string",
        "空字符串": "empty string",
        "空白": "whitespace",
        "引号": "quote",
        "反斜杠": "backslash",
        "转义": "escape",
        "注释": "comment",
        "键名": "key",
        "键值": "key value",
        "空值": "empty value",
        "赋值": "assignment",
        "换行": "newline",
        "多行": "multiline",
        "下一行": "line",
        "上一行": "line",
        "首行": "line",
        "空行": "blank line",
        "行号": "line number",
        "行尾": "end line",
        "行首": "start line",
        "行内": "inline",
        "保存": "save",
        "更新": "update",
        "读取": "read",
        "读不到": "read",
        "读出": "read",
        "写不进": "write",
        "写出": "write",
        "写入": "write",
        "解析": "parse",
        "数据库": "database",
        "表格": "table",
        "列名": "column",
        "一列": "column",
        "单列": "column",
        "添加": "add",
        "插入": "insert",
        "索引": "index",
        "主键": "primary key",
        "重复": "duplicate",
        "合并": "merge",
        "删除": "delete",
        "备份": "backup",
        "恢复": "restore",
        "导入": "import",
        "导出": "export",
        "提交": "commit",
        "历史": "history",
        "记录": "record",
        "回执": "receipt",
        "检索": "search",
        "排序": "sort",
        "新建": "create",
        "失败": "failure",
        "异常": "exception",
        "缺失": "missing",
    }
)


_PHRASE = re.compile("|".join(re.escape(k) for k in sorted(TERMS, key=len, reverse=True)))


def aliases(text: str) -> str:
    """Longest match first, no inferred paths, scopes or commands."""
    tokens = (word for key in _PHRASE.findall(text) for word in TERMS[key].split())
    return " ".join(dict.fromkeys(tokens))


def expand(request: Recall) -> Recall:
    """Retain the original task verbatim. Explicit operator intents always take priority."""
    if request.intents:
        return request
    primary = focus(request.task)
    hints = aliases(primary)
    if not hints or len(primary) + 1 + len(hints) > 32768:
        return request
    return Recall.model_validate({**request.model_dump(), "intents": [primary, hints]})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(MAX_FILE + 1)
        scan(raw)
        request = expand(Recall.model_validate_json(raw))
        service = MemoryService(load(args.config))
        result = recall(service, request, Path.cwd(), retrieval="lexical", host_json=True)
        visible = canonical(result["display"])
        scan(visible)
    except CairnError as exc:
        error = exc
    except (ValueError, RecursionError, OverflowError):
        error = CairnError("INVALID_REQUEST")
    except (OSError, KeyError):
        error = CairnError("MEMORY_NOT_READY")
    else:
        sys.stdout.buffer.write(visible + b"\n")
        return 0
    print(canonical(error.public()).decode(), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
