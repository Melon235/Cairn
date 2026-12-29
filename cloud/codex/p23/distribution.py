"""Build and inspect the exact wheel; compare the independently installed inventory."""

import configparser
import io
import subprocess
import tempfile
import tomllib
import zipfile
from contextlib import contextmanager
from pathlib import Path

from cloud.codex.p21 import boxes, libraries, packet
from cloud.codex.p21.core import IDENTIFIER, decode, exact, file, need, raw, sha

from .common import HERE, hashes


def describe(files):
    project = tomllib.loads(files[packet.MANIFEST])["project"]
    name = project["name"].removeprefix("offline-")
    need(IDENTIFIER.fullmatch(name) and project["name"] == "offline-" + name)
    scripts = project["scripts"]
    need(1 <= len(scripts) <= 2 and all(IDENTIFIER.fullmatch(k) for k in scripts))
    return name, project["version"], scripts


def inspect_wheel(files, blob):
    name, version, scripts = describe(files)
    meta = f"offline_{name}-{version}.dist-info"
    source = {p[4:]: v for p, v in files.items() if p.startswith("app/") and p.endswith(".py")}
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        members = libraries.record(archive, meta)
        fields = {
            "METADATA",
            "RECORD",
            "WHEEL",
            "top_level.txt",
            "entry_points.txt",
            "licenses/LICENSE",
        }
        need(members == set(source) | {meta + "/" + k for k in fields}, "WHEEL_FILES")
        for p, code in source.items():
            need(archive.read(p) == code.encode(), "WHEEL_SOURCE")
        need(
            archive.read(meta + "/licenses/LICENSE") == files["app/LICENSE"].encode(), "LICENSE"
        )
        conf = configparser.ConfigParser(interpolation=None)
        conf.optionxform = str
        conf.read_string(archive.read(meta + "/entry_points.txt").decode())
        exact(conf.sections(), ["console_scripts"])
        exact(dict(conf["console_scripts"]), scripts)
    return {"files": hashes(source), "scripts": scripts}


def build(base, files):
    name, version, _ = describe(files)
    t = Path(tempfile.mkdtemp(dir=base))
    source = {k[4:]: v.encode() for k, v in files.items() if k.startswith("app/")}
    wheel = boxes.assemble(t / "wheel", {})
    result = boxes.single(
        "build",
        [],
        {
            "/source": boxes.assemble(t / "app", source),
            "/out": wheel,
            "/wheels": boxes.assemble(t / "wheels", boxes.toolkit()),
        },
    )
    exact(result, {"built": True})
    (path,) = wheel.iterdir()
    exact(path.name, f"offline_{name}-{version}-py3-none-any.whl")
    blob = file(path)
    inventory = inspect_wheel(files, blob)
    return wheel, inventory, sha(blob), [name, version]


def command(wheel, identity, tmp, data):
    mounts = {"/app": wheel, "/wheels": boxes.assemble(tmp / "empty", {}), "/data": data}
    cmd = boxes.command("invoke", identity, mounts)
    target = cmd.index("/job.py")
    exact(str(cmd[target - 1]), str(boxes.HERE / "guest.py"))
    cmd[target - 1 : target + 1] = [
        boxes.HERE / "guest.py",
        "/engine.py",
        "--ro-bind",
        HERE / "guest.py",
        "/job.py",
    ]
    return cmd


@contextmanager
def installed(base, package, state):
    wheel, expected, _, identity = package
    tmp = Path(tempfile.mkdtemp(dir=base))
    state.mkdir(mode=0o700, exist_ok=True)
    with subprocess.Popen(
        command(wheel, identity, tmp, state),
        env={},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as child:
        try:
            exact(boxes.read(child.stdout, 90), expected, "INSTALLED")

            def call(command, request):
                need(command in expected["scripts"])
                child.stdin.write(raw(dict(command=command, request=request)) + b"\n")
                child.stdin.flush()
                answer = boxes.read(child.stdout)
                need(
                    set(answer) == {"exit", "output", "changed"}
                    and type(answer["exit"]) is int
                    and type(answer["changed"]) is bool
                )
                return [answer["exit"], decode(answer["output"].encode()), answer["changed"]]

            yield call
            child.stdin.close()
            need(child.wait(timeout=20) == 0 and not child.stdout.read(1), "INSTALL_EXIT")
        finally:
            if child.poll() is None:
                child.kill()
