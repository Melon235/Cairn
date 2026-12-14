"""Build release artifacts, then exercise the installed wheel outside the checkout."""

import hashlib
import json
import os
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
VERSION = PROJECT["version"]
STEM = PROJECT["name"].replace("-", "_") + "-" + VERSION
SQL = {"001_projection.sql", "002_evidence.sql", "003_archives.sql"}
HELP = {
    "": ["--config", "closure", "capture"],
    "project bind": ["--repo", "--home", "--project", "--workspace"],
    "serve": ["--transport", "stdio"],
    "context": ["request"],
    "query": ["request"],
    "capture": ["request"],
    "change-get": ["key"],
    "closure": ["check", "--key", "--change-id"],
    "proposal": ["--digest", "--expected-revision", "approve", "reject"],
    "maintenance tick": ["--due-only"],
    "archive create": ["--project", "--key"],
    "archive status": ["archive_id"],
    "archive verify": ["archive_id"],
    "archive retry": ["archive_id"],
    "archive restore": ["archive_id", "--target"],
    "index": ["sync"],
    "wiki": ["build"],
    "rebase": ["--expected-revision", "--code-commit"],
}


def inspect_release(artifacts, clean):
    (wheel,) = artifacts.glob("*.whl")
    (source,) = artifacts.glob("*.tar.gz")
    assert source.name == STEM + ".tar.gz" and wheel.name.startswith(STEM + "-")
    with zipfile.ZipFile(wheel) as pkg:
        assert pkg.testzip() is None
        names = set(pkg.namelist())
        assert len(names) == len(pkg.namelist())
        assert all(name.startswith(("cairn/", STEM + ".dist-info/")) for name in names)
        expected = {
            "cairn/" + name
            for name in SQL | {p.name for p in (ROOT / "src/cairn").glob("*.py")}
        }
        assert {name for name in names if name.startswith("cairn/")} == expected
        for name in expected:
            assert pkg.read(name) == (ROOT / "src" / name).read_bytes()
    # Read the lock and demo from the distribution. Do not make the checkout
    # or even an extracted src/ tree available to the installed client.
    with tarfile.open(source, "r:gz") as archive:
        needed = {
            "uv.lock",
            "pyproject.toml",
            "README.md",
            ".python-version",
            "Makefile",
            "scripts/demo_postgres.sh",
            "docs/demo.md",
            "docs/evidence/demo.jsonl",
            "docs/interface.md",
            "docs/operations.md",
            "docs/acceptance.md",
            "examples/mcp.toml",
            "examples/AGENTS-bridge.md",
            "evaluation/pilot/results/observations.jsonl",
        }
        for name in ("archive", "context", "update"):
            needed.update(
                f"skills/project-memory-{name}/{path}"
                for path in ("SKILL.md", "references/events.json", "references/workflow.md")
            )
        needed |= {
            str(f.relative_to(ROOT))
            for f in (ROOT / "examples/import_demo").iterdir()
            if f.suffix in {".py", ".md"}
        }
        supplied = set()
        for entry in archive:
            if entry.isdir():
                continue
            assert entry.isfile() and entry.name.startswith(STEM + "/")
            name = entry.name.split("/", 1)[1]
            assert name not in supplied
            supplied.add(name)
            assert not Path(name).is_absolute()
            assert not {"..", ".git", ".cairn", ".runtime", "__pycache__"} & set(
                Path(name).parts
            )
            assert not Path(name).name.startswith(".env")
            if name in needed:
                data = archive.extractfile(entry).read()
                assert data == (ROOT / name).read_bytes()
                destination = clean / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
                needed.remove(name)
        assert not needed, needed
    for file in (source, wheel):
        print(file.name, hashlib.sha256(file.read_bytes()).hexdigest(), flush=True)
    return wheel


def check(base):
    if not os.getenv("CAIRN_DSN") or not __debug__:
        raise SystemExit("Set CAIRN_DSN for a disposable database and run without -O.")
    environment = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("CAIRN_", "PYTHON", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"))
    }
    clean = base / "client"
    clean.mkdir()
    artifacts = base / "out"
    venv = base / "environment"
    environment["UV_PROJECT_ENVIRONMENT"] = str(venv)

    def run(*cmd, cwd=clean, output=False, demo=False):
        env = environment.copy()
        if demo:
            env["CAIRN_DSN"] = os.environ["CAIRN_DSN"]
        return subprocess.run(
            cmd,
            env=env,
            cwd=cwd,
            check=True,
            text=True,
            stdout=subprocess.PIPE if output else None,
            timeout=300,
        ).stdout

    run("uv", "lock", "--check", cwd=ROOT)
    run("uv", "build", "--no-build-logs", "--out-dir", artifacts, cwd=ROOT)
    wheel = inspect_release(artifacts, clean)
    run("uv", "sync", "--frozen", "--no-dev", "--no-install-project")
    python = venv / "bin/python"
    cli = venv / "bin/cairn"
    assert not cli.exists()
    run("uv", "pip", "install", "--python", python, "--no-deps", wheel)
    run("uv", "pip", "check", "--python", python)
    run(
        python,
        "-I",
        "-c",
        "from pathlib import Path\n"
        "import sys, cairn, importlib.util\n"
        "path = Path(cairn.__file__).resolve()\n"
        "assert path.is_relative_to(sys.prefix) and 'site-packages' in path.parts\n"
        "assert importlib.util.find_spec('pytest') is None\n"
        "print(sys.version.split()[0], cairn.__version__, 'installed in site-packages')",
    )
    assert run(cli, "--version", output=True).strip() == VERSION
    for command, expected in HELP.items():
        help_text = run(cli, *command.split(), "--help", output=True)
        assert all(token in help_text for token in expected), command
    schemas = json.loads(run(cli, "schema", output=True))
    assert {"ChangeReceipt", "ContextPack", "ArchiveManifest", "Verification"} <= schemas.keys()
    print(f"Validated {len(HELP)} help screens and {len(schemas)} schemas", flush=True)
    run(python, "-I", "examples/import_demo/run.py", demo=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="cairn-release-") as tmp:
        check(Path(tmp))
