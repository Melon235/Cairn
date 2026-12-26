"""Verify rejection in scratch space. No unverified input is executed."""

import os
import shutil
import tempfile
import zipfile
from pathlib import Path

from materials import MANIFEST, require, verify


def check(inputs, validate):
    config = MANIFEST["dotenv"]
    verify(inputs, "dotenv")
    for fault in ("modified", "missing", "extra", "link", "shared"):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            root = Path(tmp)
            local = root / "dotenv"
            shutil.copytree(inputs / "dotenv", local)
            src = local / config["package"]
            if fault == "modified":
                with src.open("ab") as stream:
                    stream.write(b"altered")
            elif fault == "missing":
                src.unlink()
            elif fault == "extra":
                (local / "unexpected").write_bytes(b"extra")
            elif fault == "link":
                src.rename(root / "moved")
                src.symlink_to(root / "moved")
            else:
                os.link(src, root / "other")
            try:
                verify(root, "dotenv")
            except ValueError:
                continue
            raise AssertionError("Admitted invalid input")
    package = config["package"].removesuffix(".tar.gz")
    for fault in ("clean", "changed", "escape", "extra", "entry", "bytecode"):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            root = Path(tmp)
            out = root / "warehouse"
            out.mkdir()
            target = "dotenv/__main__.py"
            file = root / "src" / target
            file.parent.mkdir(parents=True)
            file.write_bytes(b"def cli(): pass\n")
            with zipfile.ZipFile(out / (package + "-py3-none-any.whl"), "x") as z:
                z.writestr(target, b"pass\n" if fault == "changed" else file.read_bytes())
                entry = "wrong" if fault == "entry" else "cli"
                z.writestr(
                    package + ".dist-info/entry_points.txt",
                    "[console_scripts]\ndotenv=dotenv.__main__:" + entry + "\n",
                )
                if fault == "escape":
                    z.writestr("dotenv/../other", b"x")
                if fault == "extra":
                    z.writestr("dotenv/other.py", b"x")
                if fault == "bytecode":
                    z.writestr("dotenv/__main__.pyc", b"x")
            try:
                validate(out, "dotenv", root)
            except ValueError:
                require(fault != "clean", "Rejected control")
                continue
            require(fault == "clean", "Admitted invalid wheel")
    print("INTEGRITY rejected_inputs=5 rejected_wheels=5 controls=2", flush=True)
