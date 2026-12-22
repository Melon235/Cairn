from io import BytesIO
from zipfile import ZipFile

import pytest
from atlasrag.mcp.parsers import LocalDocumentParseError, parse_local_document
from stage13 import test_stage13_5_multiformat as sample


def workbook(refs, rows=1):
    source = BytesIO(sample.excel("row|title", rows))
    out = BytesIO()
    with ZipFile(source) as src, ZipFile(out, "w") as target:
        for name in src.namelist():
            body = src.read(name)
            if name.endswith("/sheet1.xml"):
                merges = "".join(f'<mergeCell ref="{key}"/>' for key in refs)
                body = body.replace(
                    b"</worksheet>", f"<mergeCells>{merges}</mergeCells></worksheet>".encode()
                )
            target.writestr(name, body)
    return parse_local_document("cost.xlsx", out.getvalue()).blocks


def test_merged_label_reaches_next_page_preserving_rows():
    pages = workbook(["A67:B68"], 63)
    assert pages[0].source_anchor.cell_range == "A1:D67"
    assert pages[1].source_anchor.cell_range == "A68:D68"
    assert pages[1].text.splitlines() == [
        pages[0].text.splitlines()[0],
        r"| row\|title | row\|title |  |  |",
    ]
    assert pages[-1].source_anchor.sheet_name == "核算"


def test_non_anchor_conflict_even_with_empty_top_left():
    with pytest.raises(LocalDocumentParseError):
        workbook(["B2:D5"])


@pytest.mark.parametrize(
    "rectangles",
    [
        ("F10:G11", "G11:H12"),
        ("E1:E2", "E1:E2"),
        ("B0:B2",),
        ("XFC1:XFE2",),
        ("A1:B01",),
        ("A1:A1",),
    ],
)
def test_reject_invalid_or_overlapping_empty_ranges(rectangles):
    with pytest.raises(LocalDocumentParseError):
        workbook(rectangles)


def test_sum_of_empty_areas_is_per_worksheet():
    assert workbook(("E1:E32768", "F1:F32768"))[0].source_anchor.cell_range == "A1:D5"
    with pytest.raises(LocalDocumentParseError):
        workbook(("E1:E32768", "F1:F32769"))
