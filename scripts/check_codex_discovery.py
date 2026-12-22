"""Probe local Codex inventory in an isolated home. No chat, model turn or live config."""

import json
import os
import selectors
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from cairn.binding import bind
from cairn.server import TOOLS

# The probe needs local project skills and MCP only. An asynchronous
# marketplace checkout can otherwise outlive the disposable client home.
CLIENT_SETTINGS = """
[analytics]
enabled = false
[features]
plugins = false
remote_plugin = false
"""


def rpc(proc, seq, method, params):
    req = {"method": method, "params": params}
    if seq:
        req["id"] = seq
    proc.stdin.write(json.dumps(req).encode() + b"\n")
    proc.stdin.flush()
    if seq is None:
        return None
    with selectors.DefaultSelector() as wait:
        wait.register(proc.stdout, selectors.EVENT_READ)
        while wait.select(25):
            raw = proc.stdout.readline()
            if not raw:
                break
            message = json.loads(raw)
            if message.get("id") == seq:
                if "error" in message:
                    raise RuntimeError(f"{method}: {message['error']['code']}")
                return message["result"]
    raise RuntimeError(f"No response to {method}")


def check(base):
    project = base / "project"
    home = base / "client"
    project.mkdir()
    home.mkdir()
    subprocess.run(["git", "init", "-qb", "main"], cwd=project, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Local",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "--allow-empty",
            "-qm",
            "initial",
        ],
        cwd=project,
        check=True,
    )
    bind(base / "config", base / "data", project, "fixture", "dev")
    root = Path(__file__).resolve().parents[1]
    shutil.copytree(root / "skills", project / ".agents" / "skills")
    executable = Path(sys.executable).parent / "cairn"
    config = (
        (root / "examples" / "mcp.toml")
        .read_text()
        .replace('command = "cairn"', f"command = {json.dumps(str(executable))}")
    )
    config += f'\n[projects.{json.dumps(str(project))}]\ntrust_level = "trusted"\n'
    (home / "config.toml").write_text(CLIENT_SETTINGS + config)
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(base),
        "CODEX_HOME": str(home),
        "CAIRN_CONFIG": str(base / "config"),
        "GIT_ALLOW_PROTOCOL": "file",
        "LANG": "C.UTF-8",
    }
    with subprocess.Popen(
        ["codex", "app-server", "--stdio"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=project,
        env=env,
        bufsize=0,
    ) as proc:
        try:
            info = rpc(
                proc,
                1,
                "initialize",
                {
                    "clientInfo": {"name": "cairn-check", "version": "0.1.0"},
                    "capabilities": {"experimentalApi": True},
                },
            )
            rpc(proc, None, "initialized", {})
            status = rpc(
                proc, 2, "mcpServerStatus/list", {"serverName": "cairn", "detail": "full"}
            )
            skills = rpc(proc, 3, "skills/list", {"cwds": [str(project)], "forceReload": True})
            listed = {
                s["name"]
                for entry in skills["data"]
                for s in entry["skills"]
                if s["name"].startswith("project-memory-") and s["enabled"]
            }
            tools = {
                name
                for entry in status["data"]
                if entry["name"] == "cairn"
                for name in entry["tools"]
            }
            print(
                json.dumps(
                    {
                        "host": info.get("userAgent", "").split(" ")[0],
                        "tools": sorted(tools),
                        "skills": sorted(listed),
                    }
                )
            )
            assert tools == set(TOOLS)
            assert listed == {s.name for s in (root / "skills").iterdir() if s.is_dir()}
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=5)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        check(Path(temp))
