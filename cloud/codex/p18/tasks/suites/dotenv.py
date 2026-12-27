"""Product acceptance through console programs and files, outside the build directory."""

import hashlib
import json
import os
import stat
import subprocess
from contextlib import ExitStack
from pathlib import Path

from __main__ import check


def write(path, text):
    Path(path).write_text(text, encoding="utf-8")


def envscan(client, n):
    def run(*args, **kwargs):
        return json.loads(client.cli(*args, **kwargs))

    if n == 1:
        write(
            "current",
            "# demo\nexport COLOR=AMBER_SAMPLE\nBARE\nZERO=\nEMPTY=''\nMULTI=\"a\nb\"\n\nCOLOR=BRONZE_SAMPLE\n\nbroken syntax here\n",
        )
        actual = run("inventory", "current")
        check(
            "BARE",
            actual,
            {"BARE": "bare", "COLOR": "set", "ZERO": "empty", "EMPTY": "empty", "MULTI": "set"},
        )
        write("second", "FLAG\nFLAG=AMBER_SAMPLE\n")
        assert run("inventory", "second") == {"FLAG": "set"}
    elif n == 2:
        write("template", "COLOR\nZED\nBARE\nZERO\nALPHA\n")
        before = [Path(p).read_bytes() for p in ("current", "template")]
        check(
            "MISSING",
            run("compare", "template", "current"),
            {"extra": ["EMPTY", "MULTI"], "missing": ["ALPHA", "ZED"]},
        )
        assert run("compare", "template", "template") == {"missing": [], "extra": []}
        assert before == [Path(p).read_bytes() for p in ("current", "template")]
    elif n == 3:
        check("LINES", run("lint", "current", code=1), [[9, "duplicate"], [11, "invalid"]])
        assert run("lint", "template") == []
        write("multi", "export A=AMBER_SAMPLE\n  \n\n A=BRONZE_SAMPLE\n")
        assert run("lint", "multi", code=1) == [[4, "duplicate"]]
    else:
        write("template", "COLOR\nZERO\n")
        write("candidate", "COLOR=AMBER_SAMPLE\nZERO=''\nEXTRA=BRONZE_SAMPLE\n")
        cmd = ("gate", "template", "candidate")
        out = run(*cmd, "--allow-extra", code=1, label="GATE")
        assert out["unset"] == ["ZERO"] and out["extra"] == ["EXTRA"]
        write("candidate", "COLOR=AMBER_SAMPLE\nZERO=0\nEXTRA=BRONZE_SAMPLE\n")
        assert run(*cmd, code=1)["extra"] == ["EXTRA"]
        assert run(*cmd, "--allow-extra")["unset"] == []
        write("candidate", "ZERO=0\n")
        assert run(*cmd, code=1)["missing"] == ["COLOR"]
        assert run("gate", "template", "current", code=1)["source"] == [
            [9, "duplicate"],
            [11, "invalid"],
        ]
        assert run("gate", "second", "candidate", code=1)["template"] == [[2, "duplicate"]]


def envpack(client, n):
    target = Path("release.json")
    ref = "$" + "{HOME}/样本"
    base = {"HOME_DIR": ref, "REGION": "north", "COLOR": "AMBER_SAMPLE", "EMPTY": ""}
    combined = {**base, "REGION": "", "COLOR": "BRONZE_SAMPLE", "NEW": "yes"}

    def content():
        return json.loads(target.read_bytes())

    def unchanged(*args):
        before = target.read_bytes()
        client.cli(*args, code=1)
        assert target.read_bytes() == before

    if n == 1:
        write("base", f"REGION=north\nCOLOR=AMBER_SAMPLE\nHOME_DIR='{ref}'\nEMPTY=\n")
        client.cli("compile", "base", target)
        wanted = (
            json.dumps(base, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
        ).encode()
        check("LITERAL", target.read_bytes(), wanted)
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
        client.cli("compile", "base", target)
        assert target.read_bytes() == wanted
        for bad in ("UNASSIGNED\n", "broken syntax\n", "A=1\nA=2\n"):
            write("bad", bad)
            unchanged("compile", "bad", target)
        assert os.environ["HOME"] != ref
    elif n == 2:
        write("layer", "NEW=yes\nREGION=''\nCOLOR=BRONZE_SAMPLE\n")
        client.cli("compose", "base", "layer", target)
        check("PRIORITY", content(), combined)
        unchanged("compose", "bad", "layer", target)
        unchanged("compose", "base", "bad", target)
    elif n == 3:
        client.cli("select", "base", "layer", target, "REGION", "NEW")
        check("ALLOWLIST", content(), {"REGION": "", "NEW": "yes"})
        for invalid in [("COLOR", "TYPO"), ("REGION", "REGION")]:
            unchanged("select", "base", "layer", target, *invalid)
    else:

        def digest():
            return hashlib.sha256(target.read_bytes()).hexdigest()

        original = digest()
        args = ("promote", "base", "layer", target)
        client.cli(*args, "NEW", "--expected", original)
        assert content() == {"NEW": "yes"}
        client.cli(*args, "COLOR", "--expected", original, code=1, label="STALE")
        assert content() == {"NEW": "yes"}
        alias = Path("alias")
        alias.symlink_to(target)
        unchanged("promote", "base", "layer", alias, "REGION", "--expected", digest())
        unchanged("promote", "base", "bad", target, "NEW", "--expected", digest())
        before = Path("base").read_bytes()
        client.cli(
            "promote",
            "base",
            "layer",
            "base",
            "NEW",
            "--expected",
            hashlib.sha256(before).hexdigest(),
            code=1,
        )
        assert Path("base").read_bytes() == before
        # Two writers using the same valid version, each publishing a distinct result.
        snapshot = digest()
        keys = ["REGION", "COLOR"]
        with ExitStack() as stack:
            children = [
                stack.enter_context(
                    subprocess.Popen(
                        client.command(*args, k, "--expected", snapshot),
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                )
                for k in keys
            ]
            status = [p.wait(timeout=10) for p in children]
        assert sorted(status) == [0, 1]
        winner = keys[status.index(0)]
        assert content() == {winner: combined[winner]}
        assert stat.S_IMODE(target.stat().st_mode) == 0o600


CASES = {"envscan": envscan, "envpack": envpack}
