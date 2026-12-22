"""Supplementary only. Two unchanged inputs get fresh revisions after a pipeline change."""

import os
from unittest.mock import patch

import pytest
from atlasrag.mcp import directory_files
from atlasrag.mcp import local_runtime as runtime
from stage13 import test_m5_mcp_http_and_runtime as web
from stage13 import test_stage13_5_multiformat as fixtures


@pytest.mark.asyncio
async def test_parse_count_tracks_invocations_not_content_delta(tmp_path, monkeypatch):
    docs = ["a.md", "b.md"]
    for name in docs:
        (tmp_path / name).write_text(name)
    fixtures.manifest(tmp_path, [fixtures.grant(name) for name in docs])
    local = runtime.LocalDirectoryMcpRuntime(tmp_path, web.config())
    await local.refresh()
    pipeline = "1" * 64 if directory_files.DIRECTORY_PIPELINE != "1" * 64 else "2" * 64
    for source in (directory_files, runtime):
        monkeypatch.setattr(source, "DIRECTORY_PIPELINE", pipeline)
    for name in docs:
        incoming = tmp_path / "incoming"
        incoming.write_bytes((tmp_path / name).read_bytes())
        os.replace(incoming, tmp_path / name)
    with patch.object(
        runtime, "parse_local_document", wraps=runtime.parse_local_document
    ) as count:
        await local.refresh()
        outcome = local.refresh_stats()
        assert count.call_count == 2 and outcome["unchanged"] == 2
        assert outcome["reparsed"] == count.call_count
        await local.refresh()
        assert count.call_count == 2 and local.refresh_stats()["reparsed"] == 0
