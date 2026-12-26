"""Supervise separate, networkless build and test sandboxes for public releases."""

import configparser
import json
import os
import re
import socket
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, "/ops")
from delta import PATCHES, apply  # noqa: E402
from materials import MANIFEST, require, sha, verify
from workflow import fingerprint, manifest, solution

INPUT = Path("/input")
HERE = Path("/ops")


def launch(project, phase, connections):
    args = [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--new-session",
        "--die-with-parent",
        "--cap-drop",
        "ALL",
    ]
    for p in ("/usr", "/etc/passwd", "/etc/group", "/runtime", "/uv"):
        args += ["--ro-bind", p, p]
    args += [
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--symlink",
        "usr/bin",
        "/bin",
        "--tmpfs",
        "/usr/local/bin",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--size",
        "536870912",
        "--tmpfs",
        "/tmp",
        "--ro-bind",
        HERE / "guest.py",
        "/job.py",
    ]
    for dest, src in connections.items():
        args += ["--bind" if dest == "/out" else "--ro-bind", src, dest]
    args += [
        "--remount-ro",
        "/",
        "--chdir",
        "/tmp",
        "--clearenv",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--",
        "/runtime/bin/python3.11",
        "-ISB",
        "/job.py",
        project,
        phase,
    ]
    result = subprocess.run(
        args,
        env={},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        timeout=620,
    )
    if result.returncode:
        for step in re.findall(
            rb"^(?:STEP_FAILED|TEST_ERROR)[A-Za-z0-9_ .-]{1,45}$",
            result.stdout,
            re.MULTILINE,
        ):
            print(step.decode("ascii"))
        print(
            "FAILED",
            project,
            phase,
            result.returncode,
            re.findall(rb'File "/job.py", line (\d+)', result.stderr),
            flush=True,
        )
        raise RuntimeError("Isolated command failed")
    require(len(result.stdout) < 8192, "Report size")
    return json.loads(result.stdout)


def put(root, files):
    for name, body in files.items():
        file = root / name
        require(file.resolve() == file and file.is_relative_to(root), "Path mismatch")
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("xb") as f:
            f.write(body)


def toolchain(project, path):
    config = MANIFEST[project]
    wheels = path / "wheels"
    # Copy only verified wheels into the worker mount. No external requirements or indexes.
    put(
        wheels,
        {n: (INPUT / project / n).read_bytes() for n in config["files"] if n.endswith(".whl")},
    )
    for wheel in wheels.iterdir():
        require(sha(wheel.read_bytes()) == config["files"][wheel.name], "Wheel mismatch")
    if project == "sqlite":
        header = "sqlite-amalgamation-3470000"
        with zipfile.ZipFile(INPUT / project / (header + ".zip")) as z:
            files = {name: z.read(header + "/" + name) for name in config["headers"]}
        require(
            {n: sha(b) for n, b in files.items()} == config["headers"],
            "Header mismatch",
        )
        put(path / "headers", files)
    return wheels


def validate_artifact(out, project, src):
    (wheel,) = out.iterdir()
    package = MANIFEST[project]["package"].removesuffix(".tar.gz")
    require(
        wheel.name == package + "-py3-none-any.whl"
        and wheel.is_file()
        and not wheel.is_symlink()
        and wheel.stat().st_nlink == 1
        and wheel.stat().st_size < 2_000_000,
        "Bad artifact",
    )
    prefix = "dotenv" if project == "dotenv" else "sqlite_utils"
    source = src / "src" if project == "dotenv" else src
    expected = {str(p.relative_to(source)) for p in (source / prefix).rglob("*.py")}
    with zipfile.ZipFile(wheel) as contents:
        names = contents.namelist()
        require(len(names) == len(set(names)) < 128, "Bad wheel inventory")
        require({n for n in names if n.endswith(".py")} == expected, "Installed source set")
        for item in contents.infolist():
            f = item.filename
            require(
                not Path(f).is_absolute()
                and str(Path(f)) == f
                and ".." not in Path(f).parts
                and "\\" not in f
                and stat.S_IFMT(item.external_attr >> 16) in (0, stat.S_IFREG)
                and f.startswith((prefix + "/", package + ".dist-info/"))
                and item.file_size <= 2_000_000,
                "Unexpected file",
            )
            if f in expected:
                require(contents.read(f) == (source / f).read_bytes(), "Build drift")
            elif f.startswith(prefix + "/"):
                require(f == prefix + "/py.typed", "Unexpected package data")
        metadata = package + ".dist-info/entry_points.txt"
        require(metadata in names, "Missing CLI declaration")
        config = configparser.ConfigParser(interpolation=None)
        config.optionxform = str
        config.read_string(contents.read(metadata).decode())
        entry = (
            {"dotenv": "dotenv.__main__:cli"}
            if project == "dotenv"
            else {"sqlite-utils": "sqlite_utils.cli:cli"}
        )
        require(dict(config["console_scripts"]) == entry, "CLI declaration drift")
    return sha(wheel.read_bytes())


def exercise(project, base, variant, patches=()):
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        root = Path(tmp)
        src, out, public = root / "app", root / "dist", root / "public"
        wheels = toolchain(project, root)
        put(src, {k: v for k, v in base.items() if not k.startswith("tests/")})
        put(public, {k[6:]: v for k, v in base.items() if k.startswith("tests/")})
        for label in patches:
            apply(src, label)
        out.mkdir()
        profile = launch(project, "build", {"/source": src, "/out": out, "/wheels": wheels})
        digest = validate_artifact(out, project, src)
        mounts = {"/artifact": out, "/wheels": wheels, "/public": public}
        if project == "sqlite":
            mounts["/headers"] = root / "headers"
            mounts["/docs"] = src / "docs"
            plan = root / "plan"
            put(
                plan,
                manifest()
                | {
                    "missing_entry.py": solution(1, "missing_entry"),
                    "changed_units.py": solution(2, "changed_units"),
                },
            )
            mounts["/plan"] = plan
            mounts["/orders.py"] = HERE / "orders.py"
        else:
            mounts["/contract.py"] = HERE / "contract.py"
        report = launch(project, "test", mounts)
        print(
            "RESULT",
            variant,
            json.dumps(dict(report, build_ms=profile["ms"], wheel=digest), sort_keys=True),
            flush=True,
        )
        expected = 219 if project == "dotenv" else 1011
        require(
            report["upstream"] == {"exit": 0, "counts": {"passed": expected}, "failures": []},
            "Upstream regression",
        )
        return dict(report, wheel=digest)


ROUNDTRIP = ["test_literal_round_trip_matrix", "test_round_trip_through_installed_executable"]
PATHS = ROUNDTRIP + ["test_legacy_quoted_backslashes_preserve_next_line"] * 2
COMMENT = ["test_spaced_comment_after_assignment"]
EMPTY = COMMENT + ["test_empty_cli_is_defined_but_absent_is_not"]


def verdict(result, expected):
    """The complete public suite must produce exactly the predeclared set of failures."""
    counts = {"passed": 8 - len(expected)}
    if expected:
        counts.update(failed=len(expected))
    require(
        result["contract"]
        == dict(exit=int(bool(expected)), counts=counts, failures=sorted(expected)),
        "Unexpected development acceptance result",
    )


def main(group):
    require(
        __debug__
        and {n for _, n in socket.if_nameindex()} == {"lo"}
        and not Path("/run/docker.sock").exists(),
        "Isolation",
    )
    if group == "integrity":
        from controls import check

        check(INPUT, validate_artifact)
        print("CLEAN", flush=True)
        return
    project = "sqlite" if group == "readiness" else "dotenv"
    base = verify(INPUT, project)
    print("INPUT", project, len(base), flush=True)
    if group == "baseline":
        result = exercise(project, base, group)
        verdict(result, PATHS + EMPTY)
    elif group == "acceptance":
        result = exercise(project, base, "patched", tuple(PATCHES))
        verdict(result, [])
        # Exact independent deliveries from the two client handoffs, no unrelated fixes.
        for task, expected in (("paths", EMPTY), ("empty", PATHS)):
            changes = tuple(k for k in PATCHES if k.startswith(task + "-"))
            verdict(exercise(project, base, task + "-only", changes), expected)
        omissions = {
            "paths-write": ROUNDTRIP,
            "paths-read": PATHS,
            "empty-get": EMPTY,
            "empty-comment": COMMENT,
        }
        for omitted, failures in omissions.items():
            patches = tuple(k for k in PATCHES if k != omitted)
            verdict(exercise(project, base, "missing-" + omitted, patches), failures)
    elif group == "readiness":
        builds = []
        for n in range(1, 4):
            trial = exercise(project, base, "clean-" + str(n))
            require(
                trial["orders"]
                == {"reference": "PASS", "no_entry": "ENTRY", "bad_upgrade": "MIGRATION"},
                "Readiness gate",
            )
            builds.append(trial["wheel"])
        require(len(set(builds)) == 1, "Wheel drift")
        print("REBUILT", len(builds), fingerprint(), flush=True)
    else:
        raise ValueError("Unknown group")
    print("CLEAN", flush=True)


if __name__ == "__main__":
    os.umask(0o077)
    main(sys.argv[1])
