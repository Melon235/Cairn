"""Opt-in local keyword recall must preserve the operator's authority and data limits."""

import io
import json
import re
import sys

import pytest

from cairn.dsh_recall import Recall
from cairn.dsh_search import focus
from cairn.history_index import terms


def test_fixed_lexicon_and_longest_match():
    assert all(len(key) >= 2 for key in terms.TERMS)
    assert all(re.fullmatch(r"[a-z]+(?: [a-z]+)*", word) for word in terms.TERMS.values())
    assert terms.aliases("空字符串和字符串，主键主键") == "empty string primary key"
    assert terms.aliases("数据库回执，恢复命令行") == "database receipt restore cli"
    assert terms.aliases("运行时的序列类型、队列、按键、行为") == ""
    assert terms.aliases("写出首行，下一行读不到") == "write line read"
    assert terms.aliases("opaque.py $(ignored) 读取文件") == "read"
    assert terms.aliases("读取" * 15000) == "read"


def test_query_preserves_scope_and_verification_inputs():
    request = Recall.model_validate(
        {
            "task": "命令行路径读取异常",
            "scope": {"paths": ["pkg/app.py"], "modules": ["app"]},
            "details": True,
            "max_bytes": 1850,
            "entry_limit": 1,
            "check_root": "tests",
            "minimum": [
                {
                    "key": "must",
                    "require_fresh": True,
                    "expected_cases": ["0" * 64],
                    "test": {
                        "runner": "pytest",
                        "path": "tests/test_a.py",
                        "symbol": "test_a",
                        "content_sha256": "1" * 64,
                    },
                }
            ],
        }
    )
    augmented = terms.expand(request)
    assert request.intents == ()
    assert augmented.intents == (request.task, "cli path read exception")
    assert terms.expand(augmented) is augmented
    assert augmented.model_dump(exclude={"intents"}) == request.model_dump(exclude={"intents"})


def test_no_overrides_or_truncation():
    for request in (
        Recall(task="读取命令行", intents=("reviewed",)),
        Recall(task="plain text"),
        Recall(task="执行受控操作"),
        Recall(task="命令行" + "a" * 32765),
    ):
        assert terms.expand(request) is request


def test_operational_paragraph_is_not_a_search_hint():
    task = "修复路径\n\n独立完成，禁止联网。不要提交。执行命令备份数据库。"
    result = terms.expand(Recall(task=task))
    assert result.task == task
    assert result.intents == (focus(task), "path")
    assert "数据库" not in result.intents[0]


@pytest.mark.parametrize("bad", ["malformed", "extra", "sensitive", "utf8", "long"])
def test_invalid_or_sensitive_query_never_opens_the_binding(bad, monkeypatch, capsys):
    raw = {
        "malformed": b'{"task":',
        "extra": b'{"task":"abc","mode":"remote"}',
        "sensitive": ('{"task":"bearer ' + "X" * 20 + '"}').encode(),
        "utf8": b"\xff",
        "long": b" " * (terms.MAX_FILE + 1),
    }[bad]
    monkeypatch.setattr(terms, "load", lambda p: pytest.fail("binding should not be opened"))
    monkeypatch.setattr(sys, "argv", ["terms", "--config", "unused"])
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    assert terms.main() == 1
    output = capsys.readouterr()
    assert output.out == ""
    fields = json.loads(output.err)
    assert set(fields) == {"error_code", "safe_message", "trace_id", "retryable"}
    assert fields["retryable"] is False
    assert fields["error_code"] == (
        "SECRET_DETECTED" if bad == "sensitive" else "INVALID_REQUEST"
    )
    assert "XXXX" not in output.err
