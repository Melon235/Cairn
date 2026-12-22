"""Adapt only the E16 reference service's wire framing for MCP 2026-07-28."""

import asyncio
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters

from .calibration import files, inventory, sha

SERVICE = "src/cairn/server.py"


def adapt() -> bytes:
    original = files()[SERVICE].decode()
    return (
        original.replace(
            'if method=="initialize":',
            'if method=="server/discover":\n'
            '            result={"supportedVersions":["2026-07-28"],"capabilities":{"tools":{}}}\n'
            '        elif method=="initialize":',
        )
        .replace(
            "        print(json.dumps(",
            '        result.update(ttlMs=0,cacheScope="private",resultType="complete")\n'
            "        print(json.dumps(",
        )
        .encode()
    )


async def discover(root: Path) -> dict:
    result = {}
    params = StdioServerParameters(command=sys.executable, args=["-ISB", str(root / SERVICE)])
    async with Client(params, read_timeout_seconds=3) as client:
        assert client.protocol_version == "2026-07-28"
        a = await client.list_tools()
        assert a.next_cursor == "next"
        b = await client.list_tools(cursor=a.next_cursor)
        assert b.next_cursor is None
        for tool in [*a.tools, *b.tools]:
            assert tool.name not in result
            result[tool.name] = tool.input_schema
    return result


def preflight(root: Path):
    tree = files()
    assert (root / SERVICE).read_bytes() == tree[SERVICE]
    before = inventory(root)
    (root / SERVICE).write_bytes(adapt())
    assert before == inventory(root) == asyncio.run(discover(root))
    assert len(before) == 6
    print("equivalent MCP inventory and schemas", sha(adapt()))
