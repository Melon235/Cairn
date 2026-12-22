"""Directory publications, content reuse, failure and two-domain recovery."""

import os
from unittest.mock import patch

import pytest
from atlasrag.mcp import local_runtime as module
from stage13 import test_m5_mcp_http_and_runtime as web
from stage13 import test_stage13_5_multiformat as fixtures


def directory(root):
    for name in ("a.md", "b.md", "c.md"):
        (root / name).write_text("line one")
    fixtures.manifest(root, [fixtures.grant("a.md"), fixtures.grant("b.md", "ops")])
    return module.LocalDirectoryMcpRuntime(root, web.config())


@pytest.mark.asyncio
async def test_recovery_does_not_count_a_failed_publication(tmp_path):
    runtime = directory(tmp_path)
    await runtime.refresh()
    domains = ["finance", "ops"]
    baseline = await runtime.get_epochs(domains)
    manifest = tmp_path / ".atlasrag-mcp.json"
    data = manifest.read_bytes()
    manifest.write_text("{")
    with pytest.raises(ValueError):
        await runtime.refresh()
    assert await runtime.get_epochs(domains) == {}
    failed = runtime.refresh_stats()
    assert (failed["generation"], failed["added"], failed["failures"], failed["valid"]) == (
        1,
        2,
        1,
        False,
    )
    manifest.write_bytes(data)
    with patch.object(
        module, "parse_local_document", wraps=module.parse_local_document
    ) as parse:
        await runtime.refresh()
        epochs = await runtime.get_epochs(domains)
        assert epochs == {k: v + 1 for k, v in baseline.items()}
        await runtime.refresh()
        assert epochs == await runtime.get_epochs(domains)
        assert parse.call_count == 0
    s = runtime.refresh_stats()
    assert (s["runs"], s["generation"], s["unchanged"], s["reparsed"]) == (4, 3, 2, 0)


@pytest.mark.asyncio
async def test_move_plus_replace_and_grant(tmp_path):
    runtime = directory(tmp_path)
    await runtime.refresh()
    (tmp_path / "b.md").write_text("new content")
    fixtures.manifest(
        tmp_path, [fixtures.grant("b.md") | {"document_version": "v2"}, fixtures.grant("c.md")]
    )
    await runtime.refresh()
    s = runtime.refresh_stats()
    assert (s["added"], s["removed"], s["regranted"], s["changed"], s["unchanged"]) == (
        1,
        1,
        0,
        1,
        0,
    )
    assert s["passages"] == 2
    s.clear()
    assert runtime.refresh_stats()["changed"] == 1


@pytest.mark.asyncio
async def test_byte_identical_replacement_and_relabel_do_not_reparse(tmp_path):
    runtime = directory(tmp_path)
    await runtime.refresh()
    sibling = tmp_path / "temp"
    sibling.write_text("line one")
    os.replace(sibling, tmp_path / "a.md")
    fixtures.manifest(
        tmp_path,
        [fixtures.grant("a.md"), fixtures.grant("b.md", "ops") | {"document_version": "next"}],
    )
    with patch.object(module, "parse_local_document", side_effect=AssertionError):
        await runtime.refresh()
    s = runtime.refresh_stats()
    assert (s["reparsed"], s["unchanged"], s["regranted"]) == (0, 1, 1)
    fixtures.manifest(tmp_path, [])
    await runtime.refresh()
    assert (runtime.refresh_stats()["removed"], runtime.refresh_stats()["passages"]) == (2, 0)
