"""Pre-freeze negative controls and one alternative implementation. Never candidate patches."""


def replace(files, path, old, new):
    assert files[path].count(old.encode()) == 1, path
    return {**files, path: files[path].replace(old.encode(), new.encode())}


def variants(case, ref):
    if case == "D03":
        yield (
            "cache_off",
            False,
            replace(
                ref,
                "src/atlasrag/services/cache/policy.py",
                "return self._enabled and _TIME_SENSITIVE.search(request.query) is None",
                "return False",
            ),
        )
    if case == "X01":
        yield (
            "citations_only",
            False,
            replace(
                ref,
                "src/atlasrag/graphs/retrieval/graph.py",
                'web_invoked=execution_facts["web_invoked"]',
                "web_invoked=False",
            ),
        )
    if case == "H02":
        yield (
            "mute",
            False,
            replace(
                ref,
                "src/atlasrag/domain/observation.py",
                "observer.observe(event)",
                "return None",
            ),
        )
    if case == "D04":
        p = "benchmarks/diagnostic_retrieval.py"
        text = ref[p].decode()
        yield (
            "shared_k",
            False,
            {
                p: text.replace("gold, k=1)", "gold, k=10)")
                .replace("gold, k=5)", "gold, k=10)")
                .encode()
            },
        )
        first = text.index("def _stage_metrics(")
        last = text.index("async def execute(")
        different = text[:first] + text[last:]
        different = different.replace(
            "            stages[stage.value] = {",
            """            measures = {size: evaluate_relaxed_document(ranked, gold, k=size) for size in (1,5,10)}
            stages[stage.value] = {""",
        ).replace(
            "**_stage_metrics(ranked, gold),",
            """**{f"hit{k}": m.hit for k,m in measures.items()},
                **{f"recall{k}": measures[k].recall for k in (5,10)},
                "mrr10": measures[10].mrr,
                "ndcg10": measures[10].ndcg,""",
        )
        assert "_stage_metrics" not in different
        yield "inline", True, {p: different.encode()}
