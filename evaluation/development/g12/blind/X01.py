"""Merged cells in sparse worksheets, before filtering and pagination."""

from io import BytesIO
from zipfile import ZipFile

import pytest
from atlasrag.mcp.parsers import LocalDocumentParseError, parse_local_document

_S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_P = "http://schemas.openxmlformats.org/package/2006/relationships"


def _parse(*sheets, shared="Group|Label"):
    content = BytesIO()
    names, rels = [], []
    with ZipFile(content, "w") as archive:
        for i, (rows, refs) in enumerate(sheets, 1):
            names.append(f'<sheet name="表{i}" sheetId="{i}" r:id="s{i}"/>')
            rels.append(
                f'<Relationship Id="s{i}" Type="{_R}/worksheet" Target="worksheets/s{i}.xml"/>'
            )
            merges = "".join(
                "<mergeCell/>" if ref is None else f'<mergeCell ref="{ref}"/>' for ref in refs
            )
            archive.writestr(
                f"xl/worksheets/s{i}.xml",
                f'<worksheet xmlns="{_S}"><sheetData>{rows}</sheetData>'
                f'<mergeCells count="{len(refs)}">{merges}</mergeCells></worksheet>',
            )
        archive.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{_S}" xmlns:r="{_R}"><sheets>{"".join(names)}</sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="{_P}">{"".join(rels)}</Relationships>',
        )
        archive.writestr(
            "xl/sharedStrings.xml",
            f'<sst xmlns="{_S}"><si><t xml:space="preserve">{shared}</t></si></sst>',
        )
    return parse_local_document("sparse.xlsx", content.getvalue()).blocks


def test_derived_header_and_formula_survive_page_boundary_with_real_coordinates():
    rows = (
        '<row r="3"><c r="Z3" t="s"><v>0</v></c></row>'
        '<row r="5"><c r="Z5"><f>SUM(D1:D2)</f><v>9</v></c></row>'
        '<row r="6"><c r="AA6" t="b"><v>0</v></c></row>'
        '<row r="68"><c r="Z68" t="inlineStr"><is><t>  </t></is></c></row>'
        '<row r="69"><c r="AA69"><v>4</v></c></row>'
    )
    first, last = _parse((rows, ("Z5:Z69", "Z3:AA3", "A200:B201")))
    assert first.source_anchor.cell_range == "Z3:AA67"
    assert last.source_anchor.cell_range == "Z68:AA69"
    assert first.source_anchor.sheet_name == last.source_anchor.sheet_name == "表1"
    header = r"| Group\|Label | Group\|Label |"
    formula = "| =SUM(D1:D2) → 9 | "
    assert (
        first.text.splitlines()
        == [header, formula + " |", formula + "FALSE |"] + [formula + " |"] * 61
    )
    assert last.text.splitlines() == [header, formula + " |", formula + "4 |"]


def test_adjacent_rectangles_fill_missing_rows_before_character_paging():
    body = "x" * 3000
    rows = (
        '<row r="5"><c r="B5" t="b"><v>1</v></c></row>'
        f'<row r="10"><c r="B10" t="str"><v>{body}</v></c><c r="D10"><v>7</v></c></row>'
    )
    first, last = _parse((rows, ("D10:D12", "B10:C12", "B5:D5")))
    assert [p.source_anchor.cell_range for p in (first, last)] == ["B5:D11", "B12:D12"]
    header = "| TRUE | TRUE | TRUE |"
    line = f"| {body} | {body} | 7 |"
    assert first.text == "\n".join([header, line, line])
    assert last.text == "\n".join([header, line])


def test_empty_merges_count_toward_area_per_sheet_but_do_not_widen_output():
    rows = '<row r="1048576"><c r="XFC1048576"><v>9</v></c></row>'
    limit = ("B1:B32767", "XFC1048576:XFD1048576", "A1:A32767")
    blocks = _parse((rows, limit), (rows, limit))
    assert [b.source_anchor.sheet_name for b in blocks] == ["表1", "表2"]
    assert all(b.text == "| 9 | 9 |" for b in blocks)
    assert all(b.source_anchor.cell_range == limit[1] for b in blocks)
    with pytest.raises(LocalDocumentParseError):
        _parse((rows, ("B1:B32768", limit[1], limit[2])))


def test_invalid_empty_rectangles_are_rejected_even_on_an_otherwise_blank_sheet():
    good = ("<row><c><v>7</v></c></row>", ("A1:B1",))
    invalid = (
        None,
        "",
        "A1",
        "A1:A1",
        "B3:A4",
        "B3:C2",
        "A0:B1",
        "A01:B2",
        "A1:B２",
        "A1:B1２",
        "a1:B2",
        "B1:XFE2",
        "A1048576:B1048577",
        "$A$1:$B$2",
        "AA1:AB2 ",
        "B2:C3:D4",
    )
    for ref in invalid:
        with pytest.raises(LocalDocumentParseError):
            _parse(good, ("", (ref,)))
    for pair in (("A1:C4", "C4:E6"), ("B1:B7", "A4:C4"), ("B1:C2", "B1:C2")):
        with pytest.raises(LocalDocumentParseError):
            _parse(good, ("", pair))


def test_non_anchor_values_are_rejected_even_when_equal_or_anchor_absent():
    for source in ("", '<c r="D4"><v>1</v></c>'):
        for child in ("<v>1</v>", "<f>A1</f>"):
            rows = f'<row r="4">{source}</row><row r="6"><c r="F6">{child}</c></row>'
            rows += '<row r="7"><c r="A7"><v>visible</v></c></row>'
            with pytest.raises(LocalDocumentParseError):
                _parse((rows, ("D4:F6",)))


def test_generated_copies_spend_the_same_decoded_character_budget_as_input_cells():
    # Whitespace shared strings count before empty-row removal. This leaves
    # 8192 decoded characters, enough for two 3000-character cells, not three.
    blanks = '<c t="s"><v>0</v></c>' * 1023
    value = "v" * 3000
    rows = f'<row r="1">{blanks}</row><row r="2"><c r="A2" t="str"><v>{value}</v></c></row>'
    shared = " " * 8192
    (block,) = _parse((rows, ("A2:B2",)), shared=shared)
    assert block.text == f"| {value} | {value} |"
    with pytest.raises(LocalDocumentParseError):
        _parse((rows, ("A2:C2",)), shared=shared)
