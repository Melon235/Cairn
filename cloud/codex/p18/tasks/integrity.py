"""Negative controls modify only private copies. Never install the deliberately invalid files."""

import os
import shutil
import tempfile
import zipfile
from pathlib import Path

from inputs import WEB, check_web, materials, require


def tampered_sources(root):
    require(len(check_web(root)) == 47, "Invalid original")
    for label in ("archive", "missing", "wheel", "extra", "link", "hardlink"):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            local = Path(tmp) / "bottle"
            shutil.copytree(root / "bottle", local)
            package = local / WEB["package"]
            if label == "archive":
                with package.open("ab") as stream:
                    stream.write(b"extra")
            elif label == "missing":
                package.unlink()
            elif label == "wheel":
                next(local.glob("*.whl")).write_bytes(b"truncated")
            elif label == "extra":
                (local / "unexpected").write_bytes(b"extra")
            elif label == "link":
                package.rename(local.parent / "elsewhere")
                package.symlink_to(local.parent / "elsewhere")
            else:
                os.link(package, local.parent / "elsewhere")
            try:
                check_web(local.parent)
            except ValueError:
                continue
            raise AssertionError("Admitted an unexpected source")


def broken_artifacts(inputs, toolchain, build, validate):
    materials.verify(inputs, "dotenv")
    with tempfile.TemporaryDirectory(dir="/tmp") as stamp:
        root = Path(stamp)
        wheels = toolchain("dotenv", root)
        out, digest, _ = build(root / "app", "dotenv", "envscan", wheels, 1)
        (wheel,) = out.iterdir()
        package = "cairn_p18_envscan-0.1.0"
        meta = package + ".dist-info/"

        def check(directory):
            return validate(directory, package, "py3", "envscan", "envscan", root / "app/src")

        require(check(out) == digest, "Positive wheel check")
        with zipfile.ZipFile(wheel) as zf:
            original = {p: zf.read(p) for p in zf.namelist()}
        for label, reason in {
            "module": "Corrupt package",
            "entry": "CLI drift",
            "metadata": "Wheel record mismatch",
            "escape": "Invalid package path",
            "extra": "Unexpected modules",
            "bytecode": "Invalid package path",
            "missing": "Incomplete wheel record",
            "record": "Unexpected self-reference",
        }.items():
            copy = original.copy()
            if label == "module":
                copy["envscan.py"] += b"\n"
            elif label == "entry":
                copy[meta + "entry_points.txt"] = b"[console_scripts]\nenvscan=envscan:other\n"
            elif label == "metadata":
                copy[meta + "METADATA"] += b"extra"
            elif label == "escape":
                copy[meta + "../path"] = b"not read"
            elif label == "extra":
                copy["other.py"] = b"pass\n"
            elif label == "bytecode":
                copy["envscan.pyc"] = b"not code"
            elif label == "missing":
                del copy[meta + "WHEEL"]
            else:
                copy[meta + "RECORD"] = copy[meta + "RECORD"].replace(b"RECORD,,", b"RECORD,,1")
            trial = root / label
            trial.mkdir()
            with zipfile.ZipFile(trial / wheel.name, "x") as modified:
                for name, body in copy.items():
                    modified.writestr(name, body)
            try:
                check(trial)
            except ValueError as exc:
                require(str(exc) == reason, "Wrong rejection")
                continue
            raise AssertionError("Accepted invalid wheel")


def verdicts(evaluate):
    valid = {key: {"result": "PASS", "calls": 1} for key in ("prior", "upgrade", "fresh")}
    require(evaluate(valid, "PASS") == 3, "Positive evaluation")
    for bad in (
        {"prior": valid["prior"], "upgrade": valid["upgrade"]},
        {**valid, "upgrade": {"result": "PASS", "calls": 0}},
        {**valid, "prior": {"result": "BROKEN", "calls": 1}},
        {**valid, "fresh": {"result": "ABSENT", "calls": 1}},
        {**valid, "upgrade": {"result": "STALE", "calls": 1}},
    ):
        try:
            evaluate(bad, "PASS")
        except ValueError:
            continue
        raise AssertionError("Accepted incomplete evidence")


def check(extra, inputs, toolchain, build, validate, evaluate):
    tampered_sources(extra)
    broken_artifacts(inputs, toolchain, build, validate)
    verdicts(evaluate)
    print("CONTROLS sources=6 wheels=8 evaluations=5 valid=3", flush=True)
