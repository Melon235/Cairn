"""Published CLI/regression criteria for python-dotenv 1.2.2. All data is synthetic."""

import itertools
import json
import stat
import subprocess
import sys
from io import StringIO
from pathlib import Path

import pytest
from dotenv import dotenv_values, set_key

CLI = Path(sys.executable).with_name("dotenv")


def cli(path, *args, code=0):
    proc = subprocess.run(
        [CLI, "--file", path, *args],
        stdin=subprocess.DEVNULL,
        check=False,
        capture_output=True,
        timeout=8,
    )
    assert proc.returncode == code
    return proc.stdout


def test_round_trip_through_installed_executable(tmp_path):
    file = tmp_path / "profile.env"
    file.write_bytes(b"# retained\nMARK=unchanged\n")
    file.chmod(0o600)
    values = [
        "C:\\data\\",
        r"\\server\share\logs",
        r"\\d{3}\\s+",
        "L\\'R",
        "naïve\\路径\\",
        "x\\\\y'\\z",
    ]
    for i, v in enumerate(values):
        key = f"ITEM_{i}"
        assert cli(file, "set", key, v) == f"{key}={v}\n".encode()
        assert cli(file, "get", key) == (v + "\n").encode()
        assert cli(file, "get", "MARK") == b"unchanged\n"
        assert file.read_bytes().startswith(b"# retained\n")
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert json.loads(cli(file, "list", "--format", "json")) == {
        "MARK": "unchanged",
        **{f"ITEM_{i}": v for i, v in enumerate(values)},
    }


@pytest.mark.parametrize("quote", ["'", '"'])
def test_legacy_quoted_backslashes_preserve_next_line(tmp_path, quote):
    file = tmp_path / "legacy.env"
    before = f"PATH_HINT={quote}work\\\\{quote}\r\nNEXT={quote}keep{quote}\r\n".encode()
    file.write_bytes(before)
    assert cli(file, "get", "PATH_HINT") == b"work\\\n"
    assert cli(file, "get", "NEXT") == b"keep\n"
    assert file.read_bytes() == before
    assert cli(file, "set", "OTHER", "new") == b"OTHER=new\n"
    assert cli(file, "get", "NEXT") == b"keep\n"


def test_odd_escape_quotes_and_multiline():
    for quote in ("'", '"'):
        for count in range(1, 12, 2):
            text = quote + "line\n" + "\\" * count + quote + "tail" + quote
            result = dotenv_values(stream=StringIO(f"X={text}\nY=second\n"))
            assert result == {
                "X": "line\n" + "\\" * (count // 2) + quote + "tail",
                "Y": "second",
            }


def test_literal_round_trip_matrix(tmp_path):
    file = tmp_path / "values.env"
    for size in range(1, 4):
        for case in itertools.product(("a", "\\", "'", " ", "\n", "é"), repeat=size):
            value = "".join(case)
            file.write_bytes(b"X=old\nY='keep'\n")
            assert set_key(file, "X", value) == (True, "X", value)
            assert dotenv_values(file, interpolate=False) == {"X": value, "Y": "keep"}


def test_explicit_raw_mode_and_failed_update_preserve_file(tmp_path):
    file = tmp_path / "raw.env"
    file.write_bytes(b"# old\n")
    set_key(file, "X", "A\\B", quote_mode="never")
    before = file.read_bytes()
    assert before == b"# old\nX=A\\B\n"
    with pytest.raises(ValueError):
        set_key(file, "X", "bad", quote_mode="unknown")
    assert file.read_bytes() == before
    assert not list(tmp_path.glob(".tmp_*"))
    # A line the parser cannot interpret must still survive an unrelated rewrite.
    file.write_bytes(b"# left\nBAD KEY ??\nGOOD=old\n# right\n")
    assert cli(file, "set", "GOOD", "new") == b"GOOD=new\n"
    assert file.read_bytes() == b"# left\nBAD KEY ??\nGOOD='new'\n# right\n"


def test_empty_cli_is_defined_but_absent_is_not(tmp_path):
    file = tmp_path / "optional.env"
    before = b"BLANK=\nQUOTED=''\nFLAG\nSPACE=' '\nZERO=0\n"
    file.write_bytes(before)
    for key in ("BLANK", "QUOTED"):
        assert cli(file, "get", key) == b"\n"
    for key in ("FLAG", "MISSING"):
        assert cli(file, "get", key, code=1) == b""
    assert cli(file, "get", "SPACE") == b" \n" and cli(file, "get", "ZERO") == b"0\n"
    assert file.read_bytes() == before
    assert cli(file, "set", "ZERO", "") == b"ZERO=\n"
    assert cli(file, "get", "ZERO") == b"\n"
    assert cli(file, "unset", "ZERO")
    assert cli(file, "get", "ZERO", code=1) == b""


def test_spaced_comment_after_assignment(tmp_path):
    file = tmp_path / "comment.env"
    before = b"A= # empty\nB=  \t# empty\nC=#text\nD=abc#text\nE='#keep'\nF=val # comment\n"
    file.write_bytes(before)
    expected = {
        "A": "",
        "B": "",
        "C": "#text",
        "D": "abc#text",
        "E": "#keep",
        "F": "val",
    }
    assert dotenv_values(file) == expected
    assert json.loads(cli(file, "list", "--format", "json")) == expected
    assert cli(file, "get", "A") == b"\n"
    assert file.read_bytes() == before
