"""The existing Milvus SDK filter contract must also scope projection reads."""

import json

import pytest
from providers.test_milvus_provider import (
    FakeMilvusClient,
    FakeQueryIterator,
    calls_named,
    provider,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(("doc", "rev"), [("doc-2", "rev-5"), ('manual "A"', "edition-乙")])
async def test_projection_query_matches_existing_revision_scope(doc, rev):
    client = FakeMilvusClient()
    client.iterator = FakeQueryIterator(client.calls, [[]])
    assert [r async for r in provider(client).iter_revision_projection(doc, rev)] == []
    (query,) = calls_named(client, "query_iterator")
    assert (
        query.kwargs["filter"]
        == f"document_id == {json.dumps(doc)} and revision_id == {json.dumps(rev)}"
    )
