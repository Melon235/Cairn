"""An isolated Codex MCP integration probe. Never start a model turn."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from itertools import count
from pathlib import Path

from cairn.server import TOOLS
from scripts.check_codex_discovery import CLIENT_SETTINGS, rpc


@contextmanager
def codex_tools(project, config, *, archive_after=3):
    """Provide a disposable handle to the local app-server MCP transport.

    Caller supplies a test project with .agents/skills, a test-only binding
    and a dedicated PG database. The isolated home has no client credentials,
    deployments or remote rerank configuration.
    """
    executable = Path(sys.executable).parent / "cairn"
    assert executable.is_file() and config.is_file() and os.environ["CAIRN_DSN"]
    with tempfile.TemporaryDirectory(prefix="cairn-client-") as directory:
        base = Path(directory)
        home = base / "home"
        home.mkdir(mode=0o700)
        settings = (
            CLIENT_SETTINGS
            + f"""
[mcp_servers.cairn]
command = {json.dumps(str(executable))}
args = ["serve", "--transport", "stdio"]
env_vars = ["CAIRN_DSN", "CAIRN_CONFIG", "CAIRN_RELATIONS", "CAIRN_ALLOW_ARCHIVE_REQUEST", "CAIRN_ARCHIVE_CLOSURES"]
tool_timeout_sec = 60
[projects.{json.dumps(str(project))}]
trust_level = "trusted"
"""
        )
        (home / "config.toml").write_text(settings)
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(base),
            "CODEX_HOME": str(home),
            "GIT_ALLOW_PROTOCOL": "file",
            "LANG": "C.UTF-8",
            "CAIRN_DSN": os.environ["CAIRN_DSN"],
            "CAIRN_CONFIG": str(config),
            "CAIRN_RELATIONS": "1",
            "CAIRN_ALLOW_ARCHIVE_REQUEST": "1",
            "CAIRN_ARCHIVE_CLOSURES": str(archive_after),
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
            ids = count(1)
            try:
                info = rpc(
                    proc,
                    next(ids),
                    "initialize",
                    {
                        "clientInfo": {"name": "cairn-skill-check", "version": "1.0"},
                        "capabilities": {"experimentalApi": True},
                    },
                )
                rpc(proc, None, "initialized", {})
                status = rpc(
                    proc,
                    next(ids),
                    "mcpServerStatus/list",
                    {"serverName": "cairn", "detail": "full"},
                )
                tools = {
                    name
                    for entry in status["data"]
                    if entry["name"] == "cairn"
                    for name in entry["tools"]
                }
                assert tools == set(TOOLS)
                inventory = rpc(
                    proc,
                    next(ids),
                    "skills/list",
                    {"cwds": [str(project)], "forceReload": True},
                )
                skills = {
                    skill["name"]
                    for entry in inventory["data"]
                    for skill in entry["skills"]
                    if skill["name"].startswith("project-memory-")
                    and skill["enabled"]
                    and Path(skill["path"]).is_relative_to(project / ".agents/skills")
                }
                assert skills == {
                    "project-memory-context",
                    "project-memory-update",
                    "project-memory-archive",
                }
                # An ephemeral handle is required for tool calls. No turn/start,
                # no conversation, no login or use of an existing session.
                handle = rpc(
                    proc,
                    next(ids),
                    "thread/start",
                    dict(
                        ephemeral=True,
                        cwd=str(project),
                        approvalPolicy="never",
                        sandbox="read-only",
                    ),
                )["thread"]
                assert handle["ephemeral"]
                audit = {
                    "host": info["userAgent"].split()[0],
                    "skills": sorted(skills),
                    "calls": [],
                }

                def call(tool, arguments=None, *, error=None):
                    assert tool in tools
                    reply = rpc(
                        proc,
                        next(ids),
                        "mcpServer/tool/call",
                        dict(
                            threadId=handle["id"],
                            server="cairn",
                            tool=tool,
                            arguments=arguments or {},
                        ),
                    )
                    result = reply["structuredContent"]
                    assert result == json.loads(reply["content"][0]["text"])
                    audit["calls"].append({"tool": tool, "error": result.get("error_code")})
                    assert bool(reply.get("isError")) == bool(error), audit["calls"][-1]
                    if error:
                        assert result["error_code"] == error
                    return result

                yield call, audit
            finally:
                proc.stdin.close()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    proc.wait(timeout=5)


def install_fixture_skills(repo):
    source = Path(__file__).resolve().parents[1] / "skills"
    shutil.copytree(source, repo / ".agents/skills")
