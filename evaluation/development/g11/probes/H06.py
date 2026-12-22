"""Underlined Markdown headings and inline code in tables."""

import pytest
from atlasrag.domain.ingestion.enums import ElementType as E
from atlasrag.domain.ingestion.enums import ParseOutcome
from atlasrag.providers.parsing.markdown import MarkdownParser
from stage3.test_markdown_parser import prepared_markdown


async def parse(root, text, v="2"):
    return await MarkdownParser(subset_version=v).parse(*prepared_markdown(root, text.encode()))


@pytest.mark.parametrize("value", [1, 2, True, None, "v2", "3"])
def test_version(value):
    with pytest.raises(ValueError):
        MarkdownParser(subset_version=value)


@pytest.mark.asyncio
async def test_compat(tmp_path):
    old = await parse(tmp_path, "Top\n===\ntext\n", "1")
    assert (
        old.metadata.title is None
        and len(old.elements) == 1
        and old.parse_info.parser_version == "1"
    )
    fail = await parse(tmp_path, "~~~\na")
    assert (
        fail.parse_info.parser_version == "2"
        and fail.parse_info.failure_code == "UNCLOSED_CODE_FENCE"
    )


@pytest.mark.asyncio
async def test_stack(tmp_path):
    text = "   目录 \n  =====  \nintro\nTitle **A**\n---\n### Deep\nsample\nChild\n---\nMain\n===\nend"
    a = await parse(tmp_path, text)
    b = await parse(tmp_path, text)
    assert a.elements == b.elements and a.parse_info.parser_version == "2"
    assert a.metadata.title == "目录"
    assert [x.content for x in a.elements] == [
        "目录",
        "intro",
        "Title **A**",
        "Deep",
        "sample",
        "Child",
        "Main",
        "end",
    ]
    assert [x.metadata.heading_level for x in a.elements if x.element_type == E.HEADING] == [
        1,
        2,
        3,
        2,
        1,
    ]
    assert a.elements[4].section_path == ("目录", "Title **A**", "Deep")
    assert a.elements[5].section_path == ("目录", "Child")
    assert a.elements[-1].source_anchor.heading == "Main"
    assert [x.order for x in a.elements] == list(range(8))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text",
    [
        "Hi\n=--",
        "Name\n--",
        "Hi\n    ===",
        "- list\n---",
        "Nice\n\n---",
        "a|b\n===",
        "...\n----",
        "    word\n===",
    ],
)
async def test_plain(tmp_path, text):
    out = await parse(tmp_path, text)
    assert out.elements and not any(e.element_type == E.HEADING for e in out.elements)


@pytest.mark.asyncio
@pytest.mark.parametrize("v", ["1", "2"])
async def test_fence(tmp_path, v):
    doc = await parse(tmp_path, "# Top\n````py\n```\n# Hidden\n````\nAfter", v)
    a, b, c = doc.elements
    assert a.content == "Top" and b.element_type == E.CODE
    assert b.content == "```\n# Hidden\n" and c.section_path == ("Top",)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "a,b,first,second",
    [
        ("`a|b`", "`c|d`", "`a|b`", "`c|d`"),
        ("``x`|y``", r"`m\|n`", "``x`|y``", r"`m\|n`"),
        (r"m\|n", r"text\\", "m|n", "text\\"),
        ("`left", "right", "`left", "right"),
        ("``odd`x|y`", "final", "``odd`x|y`", "final"),
    ],
)
async def test_rows(tmp_path, a, b, first, second):
    out = await parse(tmp_path, f"Sheet\n===\n|`A|B`|V|\n|---|---|\n|{a}|{b}|\nAfter `m|n`")
    assert out.parse_info.outcome == ParseOutcome.SUCCESS
    h, table, tail = out.elements
    assert table.table_data.headers == ("`A|B`", "V")
    assert table.table_data.rows == ((first, second),)
    assert table.section_path == ("Sheet",) and tail.content == "After `m|n`"


@pytest.mark.asyncio
async def test_ragged(tmp_path):
    doc = await parse(tmp_path, "A|B\n---|---\n`x|y`|a|b")
    assert doc.parse_info.failure_code == "INVALID_TABLE" and not doc.elements
