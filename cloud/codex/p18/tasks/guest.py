"""One offline wheel build or installation in a new private, read-only guest."""

import json
import os
import socket
import sys
from pathlib import Path

sys.path.insert(0, "/")
from prior import BIN, ENV, PYTHON, TMP, build, checked, install, test, uv  # noqa: E402

MODULES = {
    "bottle": ("bottle", "bottle", "0.13.4"),
    "dotenv": ("dotenv", "python-dotenv", "1.2.2"),
    "sqlite": ("sqlite_utils", "sqlite-utils", "3.38"),
}


def prepare():
    assert __debug__ and sys.version_info[:3] == (3, 11, 16)
    assert {n for _, n in socket.if_nameindex()} == {"lo"}
    assert not any(
        Path(x).exists()
        for x in (
            "/ops",
            "/cases",
            "/workspace",
            "/run/docker.sock",
            "/input",
            "/extra",
        )
    )
    assert (
        not {"DEEPSEEK_API_KEY", "CAIRN_DSN", "HTTP_PROXY", "HTTPS_PROXY"} & os.environ.keys()
    )
    os.environ.update(
        OPENBLAS_NUM_THREADS="1",
        UV_PYTHON_DOWNLOADS="never",
        UV_LINK_MODE="copy",
        RAYON_NUM_THREADS="2",
        SOURCE_DATE_EPOCH="1700000000",
        PYTHONDONTWRITEBYTECODE="1",
        PATH=f"{BIN}:/usr/bin:/bin",
    )
    assert uv("--version").split()[:2] == [b"uv", b"0.12.8"]
    uv("venv", "--quiet", "--python", PYTHON, ENV)
    install(*sorted(Path("/wheels").glob("*.whl")))


def installed(project):
    assert not Path("/source").exists()
    (wheel,) = Path("/artifact").glob("*.whl")
    install(wheel)
    module, dist, version = MODULES[project]
    checked(
        [
            BIN / "python",
            "-IBc",
            f"import {module} as app,sys,pathlib,importlib.metadata; "
            "assert pathlib.Path(app.__file__).resolve().is_relative_to(sys.prefix); "
            f"assert importlib.metadata.version({dist!r}) == {version!r}",
        ]
    )


def upstream(project):
    import shutil

    if project == "sqlite":
        import compileall
        import py_compile

        assert compileall.compile_dir(
            str(ENV / "lib/python3.11/site-packages"),
            quiet=2,
            invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH,
        )
    installed(project)
    _, _, version = MODULES[project]
    executable = {"bottle": "bottle", "sqlite": "sqlite-utils", "dotenv": "dotenv"}[project]
    assert version in checked([BIN / executable, "--version"]).decode()
    folder = "test" if project == "bottle" else "tests"
    shutil.copytree("/public", TMP / folder)
    if project == "sqlite":
        shutil.copytree("/docs", TMP / "docs")
        checked(
            [
                "/usr/bin/gcc",
                "-fPIC",
                "-shared",
                "-I/headers",
                "tests/ext.c",
                "-o",
                "tests/ext.so",
            ]
        )
    if project == "bottle":
        # The unmodified ResourceManager test checks for a missing "test/" sibling
        # of a mkdtemp path. Keep the test checkout outside the temporary parent.
        scratch = TMP / "scratch"
        scratch.mkdir()
        os.environ["TMPDIR"] = str(scratch)
        checked([BIN / "python", "-IBc", "import jinja2,mako,markupsafe"])
    return test(folder)


def check_product(project, phase):
    import hashlib
    import zipfile

    installed(project)
    request = json.loads(Path("/case.json").read_bytes())
    app, step = request["app"], request["step"]
    assert step in range(1, 5)
    assert phase in {"previous", "reference", "changed", "fresh", "fresh-old"}
    clean = phase in {"fresh", "fresh-old"}
    assert Path("/previous").exists() != clean
    modes = ("fresh",) if clean else ("prior", "upgrade")
    report = {}
    for mode in modes:
        if not (mode == "upgrade" and phase == "previous"):
            folder = "/previous" if mode == "prior" else "/delivery"
            (artifact,) = Path(folder).glob("*.whl")
            install(artifact)
            with zipfile.ZipFile(artifact) as bundle:
                os.environ["MODULE_SHA256"] = hashlib.sha256(
                    bundle.read(app + ".py")
                ).hexdigest()
            os.environ["DELIVERY_VERSION"] = (
                f"0.{step - int(mode == 'prior' or phase == 'fresh-old')}.0"
            )
            checked(
                [
                    BIN / "python",
                    "-IBc",
                    "import importlib.metadata as m; assert len([d for d in m.distributions() if d.name.startswith('cairn-p18-')])==1",
                ]
            )
        outcome = json.loads(
            checked([BIN / "python", "-IB", "/judge.py", app, str(step), mode])
        )
        assert "result" in outcome
        report[mode] = outcome
    return report


def main(project, phase):
    assert project in MODULES
    prepare()
    if phase == "build":
        build()
        return {}
    if phase == "upstream":
        return upstream(project)
    return check_product(project, phase)


if __name__ == "__main__":
    os.umask(0o077)
    print(json.dumps(main(*sys.argv[1:]), sort_keys=True))
