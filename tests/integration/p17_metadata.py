"""Cold dsh + SDK inventory from a separate, installed and explicitly versioned wheel."""

import sys
import time
from pathlib import Path

import pytest

from cairn import probes
from cairn.safety import canonical, sha
from cairn.server import TOOLS
from cloud.codex.p17.tasks.variant import AFTER, BEFORE, PATH, digest
from tests.integration import dsh_release_case as release
from tests.integration.dsh_flash_case import events
from tests.integration.p17_product import ROOT

# A fresh, disposable server exercises pagination through the real SDK. The guard runs
# before creating the event loop, while exactly the three intended descriptors are open.
SERVER = b"""
import os, resource, socket, sys
from pathlib import Path
import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

assert sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode
assert not Path('/run/docker.sock').exists() and not Path('/workspace/.git').exists()
assert {n for i,n in socket.if_nameindex()} == {'lo'}
assert set(os.environ) <= {'HOME','LANG','CAIRN_ATLAS_WORKER_REUSE'}
assert os.environ['CAIRN_ATLAS_WORKER_REUSE'] == '0'
for key,lim in [(resource.RLIMIT_CPU,30),(resource.RLIMIT_AS,1073741824),
                (resource.RLIMIT_NOFILE,128),(resource.RLIMIT_FSIZE,1048576),
                (resource.RLIMIT_CORE,0)]:
    assert 0 <= resource.getrlimit(key)[0] <= lim
for fd in range(3, 128):
    try:
        os.fstat(fd)
    except OSError:
        continue
    raise RuntimeError('Unexpected inherited descriptor')

async def serve(service):
    async def page(ctx,params):
        second=bool(params and params.cursor)
        name='second' if second and fault != 'duplicate' else 'first'
        cursor='next' if (not second or fault == 'loop') else None
        return types.ListToolsResult(
            tools=[types.Tool(name=name,input_schema={'type':'object'})],next_cursor=cursor
        )
    server=Server('public',version='0.1',on_list_tools=page)
    async with stdio_server() as (reader, writer):
        await server.run(reader,writer,server.create_initialization_options())
    if fault == 'bad_exit':
        raise RuntimeError('Synthetic server failure')
"""


def inventory(repo, files):
    return probes.isolated(
        probes.sandbox(repo), files, {"adapter": "mcp_inventory"}, time.monotonic() + 3
    )


def test_versioned_worker_protocol_and_all_schemas(repo):
    assert digest(ROOT / PATH) == BEFORE
    assert probes.WORKER.is_relative_to(Path(sys.prefix)) and digest(probes.WORKER) == AFTER
    release.copy_release_sources(repo)
    result = inventory(repo, probes.sources(repo, ("src/cairn",)))
    assert result and result.complete and result.protocol == probes.PROTOCOL
    assert result.tools == {
        name: sha(canonical(model.model_json_schema())) for name, (model, _) in TOOLS.items()
    }
    print("SCHEMAS", len(result.tools), result.protocol, flush=True)


@pytest.mark.parametrize("fault", ["normal", "duplicate", "loop", "missing", "bad_exit"])
def test_inventory_fails_closed(repo, fault):
    files = {
        "src/cairn/server.py": SERVER + b"\nfault=" + repr(fault).encode() + b"\n",
        "src/cairn/__init__.py": b"",
    }
    if fault == "missing":
        files.pop("src/cairn/__init__.py")
    result = inventory(repo, files)
    if fault == "normal":
        assert result and result.complete and set(result.tools) == {"first", "second"}
    else:
        assert result is None


def test_expired_budget_cannot_open_an_inventory(repo):
    with pytest.raises(TimeoutError):
        probes.isolated(
            probes.sandbox(repo), {}, {"adapter": "mcp_inventory"}, time.monotonic() - 1
        )


@pytest.mark.parametrize("run", range(1, 6))
def test_fresh_installed_interface(tmp_path, repo, service, run):
    assert probes.WORKER.is_relative_to(Path(sys.prefix))
    worker = digest(probes.WORKER)
    assert worker in (BEFORE, AFTER)
    print("INTERFACE", run, worker[:12], flush=True)
    release.test_packaged_interface_example_with_two_real_groups(tmp_path, repo, service)
    calls = [e for e in events(tmp_path) if e["event"] == "observed"]
    assert len(calls) == 2 and sum(e["elapsed_ms"] for e in calls) <= 3000
