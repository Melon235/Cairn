"""Layout variations over a real local parser fixture. No SDK or network."""

import copy

import pytest
from atlasrag.domain.errors import ProviderResponseError
from atlasrag.providers.parsing import mineru
from atlasrag.providers.parsing.mineru_normalizer import normalize_mineru_output
from stage3.test_mineru_adapter import FakeResult, fake_sdk
from stage3.test_mineru_normalizer import output_payload, prepared_pdf


def relaxed(payload, tmp_path):
    return normalize_mineru_output(payload, *prepared_pdf(tmp_path), allow_real_layout=True)


@pytest.mark.parametrize(
    "kind",
    [
        "equation",
        "image",
        "image_body",
        "image_caption",
        "table_body",
        "table_caption",
        "page_number",
        "page_footnote",
        "page_header",
        "header",
        "footer",
        "aside_text",
    ],
)
def test_layout_exclusions_are_opt_in_and_keep_source_order(kind, tmp_path):
    data = output_payload()
    blocks = data["pages"][0]["blocks"]
    blocks[1]["type"] = kind
    doc = relaxed(data, tmp_path)
    assert len(doc.elements) == 6
    assert [e.order for e in doc.elements] == list(range(6))
    assert doc.elements[1].content.endswith("Alpha item")
    assert doc.elements[-1].table_data.rows[-1] == ("beta", "2")
    with pytest.raises(ProviderResponseError):
        normalize_mineru_output(data, *prepared_pdf(tmp_path))


def test_continued_text_links_keep_visible_content_and_blank_spans(tmp_path):
    data = output_payload()
    para = data["pages"][0]["blocks"][1]
    para.update(
        continues_prev=True,
        content=[
            dict(type="text", styles=[], content="甲"),
            dict(type="text", styles=[], content=" "),
            dict(
                type="hyperlink",
                content=[dict(type="text", content="A"), dict(type="text", content="B")],
            ),
            dict(type="text", styles=[], content="乙"),
        ],
    )
    assert relaxed(data, tmp_path).elements[1].content == "甲 AB乙"
    para["content"][2]["content"][0]["type"] = "image"
    with pytest.raises(ProviderResponseError):
        relaxed(data, tmp_path)


def test_mixed_table_siblings_and_literal_cell_text(tmp_path):
    data = output_payload()
    tbl = data["pages"][0]["blocks"][-1]
    body = tbl["content"][0]
    tbl.update(cell_merge=[[1, 2]], continues_prev=True)
    body.update(content="A & B > C", image_path="copy.jpg")
    tbl["content"].insert(0, dict(type="table_caption", content="Sample"))
    assert relaxed(data, tmp_path).elements[-1].table_data.rows == (("A & B > C",),)
    tbl["content"].append(copy.deepcopy(body))
    with pytest.raises(ProviderResponseError):
        relaxed(data, tmp_path)


@pytest.mark.parametrize("broken", ["code", "table"])
def test_recoverable_bad_block_keeps_other_elements(broken, tmp_path):
    data = output_payload()
    blocks = data["pages"][0]["blocks"]
    bad = next(b for b in blocks if b["type"] == broken)
    if broken == "code":
        bad["content"] = []
    else:
        bad["content"][0]["content"] = "<table><tr><td>"
    doc = relaxed(data, tmp_path)
    assert len(doc.elements) == 6
    assert doc.elements[0].content == "AtlasRAG PDF Fixture"
    assert all(e.element_type.value.upper() != broken.upper() for e in doc.elements)


@pytest.mark.parametrize("problem", ["no_elements", "index", "bbox", "unknown", "bad_page"])
def test_nonrecoverable_layout_still_rejected(problem, tmp_path):
    data = output_payload()
    page = data["pages"][0]
    a, b = page["blocks"][:2]
    b["type"] = "header"
    if problem == "no_elements":
        page["blocks"] = [b]
    if problem == "index":
        b["index"] = a["index"]
    if problem == "bbox":
        b["bbox"] = [0, 0, 1, 2]
    if problem == "unknown":
        b["type"] = "new-block"
    if problem == "bad_page":
        page["page_idx"] = 2
    with pytest.raises(ProviderResponseError):
        relaxed(data, tmp_path)
    # A failed relaxed parse must not change the default.
    strict = output_payload()
    strict["pages"][0]["blocks"][1]["type"] = "header"
    with pytest.raises(ProviderResponseError):
        normalize_mineru_output(strict, *prepared_pdf(tmp_path))


@pytest.mark.asyncio
async def test_adapter_respects_independent_instance_options(monkeypatch, tmp_path):
    payload = output_payload()
    payload["pages"][0]["blocks"][1]["type"] = "header"
    monkeypatch.setattr(
        mineru, "_load_mineru_sdk", lambda: fake_sdk(lambda *a, **k: FakeResult(payload))
    )
    args = prepared_pdf(tmp_path)
    strict = mineru.MinerUParser()
    real = mineru.MinerUParser(allow_real_layout=True)
    assert len((await real.parse(*args)).elements) == 6
    with pytest.raises(ProviderResponseError):
        await strict.parse(*args)
    assert len((await real.parse(*args)).elements) == 6
