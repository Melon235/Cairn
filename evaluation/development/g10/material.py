"""Reconstruct fixed behavioral checks from the trusted local history and audited probes."""

import ast
import hashlib
import json
import re
from pathlib import Path

import screen

HERE = Path(__file__).resolve().parent
CASES = {q["id"]: q for q in json.loads((HERE / "cases.json").read_bytes())}
BRIEFS = json.loads((HERE / "briefs.json").read_bytes())

# Source revision, tests/<file>.py, inclusive selection of top-level test functions.
SUITES = {
    "H01": [
        (
            "reference",
            "stage3/test_persistence_mapping",
            (
                r"document_parse_metadata_|document_metadata_json_|document_read_|load_rejects_|"
                r"building_triple_|current_and_building_|current_metadata_|post_parse_|"
                r"every_element_|every_chunk_|reconstructed_elements_|sparse_element_|"
                r"reads_revalidate_|write_mapping_"
            ),
        ),
    ],
    "H02": [
        ("reference", "stage4/test_index_provider", ""),
        (
            "start",
            "providers/test_milvus_provider",
            "replace_revision_set_projects|chunk_id_enumeration_pages|iterator_cleanup_|count_revision_validates",
        ),
    ],
    "H03": [
        ("reference", "stage9/test_" + name, "")
        for name in ["runs", "metrics_alignment", "isolation", "snapshot_adapter"]
    ],
    "H04": [("reference", "stage9/test_ingestion_quality", "")],
    "H05": [
        ("reference", "stage9/test_metric_replay", ""),
        ("reference", "stage9/test_observation_artifacts", ""),
        (
            "start",
            "stage9/test_metrics_alignment",
            "metrics_perfect_|document_ranking_|graded_ndcg_|strict_and_relaxed_",
        ),
    ],
    "H06": [
        (
            "start",
            "stage3/test_mineru_normalizer",
            (
                "real_mineru_|provider_declared_|fully_rowspan_|non_null_|paragraph_title_|"
                "nested_block_|table_side_|normalizer_rejects_missing|required_|normalizer_rejects_unsupported|"
                "table_html_has_a_hard_input_budget"
            ),
        )
    ],
    "X01": [
        ("reference", "providers/test_redis_cache", "(?!redis_provider_has_no_blocking)"),
        (
            "start",
            "contract/test_result_contracts",
            "final_response_preserves_|final_response_rejects_duplicate_|final_local_citation_enforces_",
        ),
    ],
    "X02": [
        *[
            ("reference", "stage3/test_" + name, "")
            for name in ["parser_routing", "text_parser", "markdown_parser"]
        ],
        (
            "start",
            "stage3/test_source_identity",
            "source_file_routes_|canonical_source_excludes_|source_file_rejects_unsupported_",
        ),
    ],
    "X03": [
        ("reference", "stage4/test_candidate_verification", ""),
        (
            "start",
            "stage4/test_candidate_indexing",
            "persisted_canonical_order_|model_identity_mismatch_|partial_four_of_ten_|only_chunked_",
        ),
    ],
    "X04": [
        ("reference", "stage4/test_publication", ""),
        (
            "start",
            "stage4/test_candidate_verification",
            "exact_persisted_projection_|missing_stale_and_foreign_|technical_read_failures_",
        ),
    ],
    "X05": [
        ("reference", "stage6/test_fusion", ""),
        ("reference", "stage6/test_selection", ""),
        (
            "start",
            "contract/test_requests_and_retrieval",
            "candidate_scores_are_|candidate_scores_reject_non_finite|table_candidate_may_omit|text_parent_is_not_",
        ),
    ],
    "X06": [
        ("reference", "stage7/test_answer_pipeline", "(?!control_leakage_|prompt_injection_)"),
        (
            "start",
            "contract/test_answer_contracts",
            "answer_local_evidence_accepts_|answer_web_evidence_accepts_|answer_input_preserves_",
        ),
    ],
}
SUPPORT = {
    "H02": ["providers/__init__.py"],
    "X02": ["fixtures/stage3/simple.txt", "fixtures/stage3/simple.md"],
    "X05": ["stage6/__init__.py"],
    "X06": ["stage7/__init__.py", "stage7/helpers.py"],
}
# New public APIs do not exist on the clean start. Test their absence at use,
# keeping other contracts in the same module independently executable.
LATE = {
    "H01": ("atlasrag.services.ingestion.mapping",),
    "H02": ("atlasrag.providers.index.projection",),
    "H03": ("benchmarks.metrics.retrieval",),
    "H04": ("benchmarks.ingestion.accounting",),
    "H05": ("benchmarks.metrics.replay",),
    "X01": ("atlasrag.providers.cache.",),
    "X02": ("atlasrag.providers.parsing.",),
    "X05": ("atlasrag.services.local_evidence.",),
    "X06": (
        "atlasrag.application.answer",
        "atlasrag.providers.generation.",
        "atlasrag.services.answer.",
    ),
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sources(repo, ident):
    q = CASES[ident]
    return {f: screen.git(repo, "show", q["reference"] + ":" + f) for f in q["reference_files"]}


def adapt(ident, text):
    # Incidental exception text and an English fallback phrase are not contracts.
    text = re.sub(r'(pytest\.raises\([\w.]+), match="[^"]+"\)', r"\1)", text)
    text = text.replace(
        'assert "verified answer" in response.answer_text',
        "assert response.answer_text.strip()",
    )
    if ident == "H02":
        # Resolve the newly added exception at execution, not during collection.
        text = text.replace("), IndexWriteRejectedError),", '), "IndexWriteRejectedError"),')
        text = text.replace(
            "    with pytest.raises(expected) as caught:",
            '    if expected == "IndexWriteRejectedError":\n        expected = IndexWriteRejectedError\n    with pytest.raises(expected) as caught:',
        )
    source = text.splitlines(keepends=True)
    for node in reversed(ast.parse(text).body):
        if not isinstance(node, ast.ImportFrom) or not (node.module or "").startswith(
            LATE.get(ident, ())
        ):
            continue
        # Defer just the missing name. A missing required symbol fails at
        # runtime; never inject an implementation, result or skip.
        lines = []
        for name in node.names:
            assert not name.asname and name.name != "*"
            lines.append(
                f"try:\n    from {node.module} import {name.name}\nexcept ImportError:\n    pass\n"
            )
        source[node.lineno - 1 : node.end_lineno] = lines
    return "".join(source).encode()


def material(repo, ident):
    q = CASES[ident]
    selectors = {}
    files = {}

    def select(name, blob, include):
        names = [
            row.name
            for row in ast.parse(blob).body
            if isinstance(row, (ast.FunctionDef, ast.AsyncFunctionDef))
            and row.name.startswith("test_")
            and re.match(include, row.name[5:])
        ]
        assert names and name not in files and len(set(names)) == len(names)
        selectors[name] = names
        files[name] = blob

    for version, path, include in SUITES[ident]:
        name = "tests/" + path + ".py"
        blob = screen.git(repo, "show", q[version] + ":" + name)
        select(name, adapt(ident, blob.decode()) if version == "reference" else blob, include)
    if ident in {"H03", "H05"}:
        files["tests/g10_schedule.py"] = (HERE / "probes/schedule.py").read_bytes()
    for path in SUPPORT.get(ident, []):
        name = "tests/" + path
        blob = screen.git(repo, "show", q["reference"] + ":" + name)
        files[name] = adapt(ident, blob.decode()) if name.endswith(".py") else blob
    probe = HERE / "probes" / (ident.lower() + ".py")
    if probe.exists():
        select("tests/test_g10_" + ident.lower() + ".py", probe.read_bytes(), "")
    return dict(q, selectors=selectors), files
