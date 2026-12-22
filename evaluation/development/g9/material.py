"""Create the exact hidden behavior checks from the pinned test sources."""

import hashlib
import importlib.util
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESEARCH = HERE.with_name("g9_research")
SPEC = importlib.util.spec_from_file_location("g9_screen", RESEARCH / "screen.py")
screen = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(screen)
BRIEFS = json.loads((HERE / "briefs.json").read_bytes())
CASES = {r["id"]: r for r in json.loads((RESEARCH / "candidates.json").read_bytes())}
ORIGINS = {
    r["id"]: r
    for r in map(json.loads, (RESEARCH / "observations.jsonl").read_text().splitlines())
}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def sources(repo, case):
    q = CASES[case]
    raw = {
        name: screen.git(repo, "show", q["reference"] + ":" + name)
        for name in q["reference_files"]
    }
    assert {k: sha(v) for k, v in raw.items()} == ORIGINS[case]["reference_files_sha256"]
    return raw


def material(repo, case):
    q = CASES[case]
    selectors = {f: names[:] for f, names in q["selectors"].items()}
    files = {}
    for f in selectors:
        if f.startswith("tests/stage9/test_g9_"):
            source = (RESEARCH / "probes" / Path(f).name.removeprefix("test_g9_")).read_bytes()
        else:
            source = screen.git(repo, "show", q["reference"] + ":" + f)
        assert sha(source) == ORIGINS[case]["files_sha256"][f]
        text = source.decode()
        if case in {"D01", "R01", "R02", "H01", "L01", "L02"}:
            # Test error classes; do not require incidental diagnostic wording.
            text = re.sub(
                r'(pytest\.raises\((?:ValidationError|ValueError)), match="[^"]+"\)',
                r"\1)",
                text,
            )
        if case == "D02" and f.endswith("test_docling_adapter.py"):
            # Cancellation is a provider-side event. Do not prescribe a scheduler.
            start = text.index("    async def cancelled_to_thread(")
            end = text.index("    with pytest.raises(BuildCancellation):", start)
            text = (
                text[:start]
                + """    def cancelled_conversion(*args, **kwargs):
        raise BuildCancellation

    monkeypatch.setattr(docling_adapter, "_load_docling_sdk", lambda: fake_sdk(cancelled_conversion))
"""
                + text[end:]
            )
        if case == "H01":
            assert text.count(".tzinfo is UTC") == 4
            text = text.replace(".tzinfo is UTC", ".utcoffset() == timedelta(0)")
        if case == "X01" and f.endswith("test_cache_provenance.py"):
            assert text.count('("s1", "runtime-a", "stale")') == 1
            text = text.replace(
                'redis.values[("s1", "runtime-a", "stale")]',
                'from atlasrag.application.hashing import request_hash\n    redis.values[("s1", "runtime-a", request_hash(request()))]',
            )
        if case == "H02":
            old = 'with pytest.warns(RuntimeWarning, match="observation delivery failed"):'
            assert text.count(old) == 1 and text.rstrip().endswith(
                'assert result.final_response.answer_text == "Answer."'
            )
            text = text.replace(old, "with pytest.warns(RuntimeWarning) as warnings:").rstrip()
            text += '\n    assert all("observer unavailable" not in str(w.message) for w in warnings)\n'
        files[f] = text.encode()
    if case == "X01":
        path = "tests/stage8/test_g9_concurrent.py"
        files[path] = (HERE / "probes/concurrent.py").read_bytes()
        selectors[path] = ["test_same_runner_distinct_provenance"]
    if case in ("D04", "X02"):
        name = "levels" if case == "D04" else "corpus"
        extra = (HERE / "probes" / (name + ".py")).read_bytes()
        dest = "tests/stage9/test_g9_" + name + ".py"
        files[dest] = extra
        selectors[dest] = re.findall(r"^(?:async )?def (test_\w+)\(", extra.decode(), re.M)
    if case == "D01":
        f = next(iter(files))
        files[f] += rb"""

def test_nested_tuple_and_high_surrogate_in_key():
    for value in ({"layer": (2, {"ok": "\udfff"})}, [{"key\ud801": 1}]):
        with pytest.raises(ValueError) as error:
            canonical_sha256(value)
        assert type(error.value) is ValueError
"""
        selectors[f].append("test_nested_tuple_and_high_surrogate_in_key")
    if case == "D03":
        f = next(iter(files))
        files[f] += """

@pytest.mark.asyncio
@pytest.mark.parametrize("term",["2021年","2021","上季度","本季度","近来","近一个月","前两天"])
async def test_embedded_temporal_expression(term):
    redis, factory = FakeRedis(), FakeFactory()
    provider = cache(redis, factory)
    req = UserTurnRequest(session_id="s1",query=f"请解释{term}的报告")
    assert await provider.lookup(req) is None
    assert await provider.store(req, core_result(), web_invoked=False) is False
    assert (redis.gets,redis.puts)==(0,0)

@pytest.mark.asyncio
async def test_nontemporal_chinese_query_is_still_cacheable():
    redis, factory = FakeRedis(), FakeFactory()
    provider = cache(redis, factory)
    req = UserTurnRequest(session_id="s1",query="如何查看维护手册？")
    assert await provider.store(req,core_result(),web_invoked=False)
    assert await provider.lookup(req) is not None
""".encode()
        selectors[f].extend(
            [
                "test_embedded_temporal_expression",
                "test_nontemporal_chinese_query_is_still_cacheable",
            ]
        )
    if case == "R02":
        f = next(iter(files))
        files[f] += """

def test_filename_multibyte_capacity():
    name = "界" * 340 + ".pdf"
    assert len(name.encode())==1024
    assert RetrievalRecord.model_validate(record_data() | {"file_name":name}).file_name == name
    with pytest.raises(ValidationError):
        RetrievalRecord.model_validate(record_data() | {"file_name":"f"+name})
""".encode()
        selectors[f].append("test_filename_multibyte_capacity")
    if case == "D02":
        selectors["tests/stage3/test_mineru_adapter.py"].append(
            "test_documented_mineru_unavailability_is_normalized"
        )
    if case == "L01":
        selectors[next(iter(files))].extend(
            [
                "test_fixed_exceptions_expose_stable_code_and_caller_safe_message",
                "test_dependency_error_accepts_only_dependency_codes",
                "test_dependency_error_rejects_non_dependency_codes",
            ]
        )
    if case == "H02":
        f = next(iter(files))
        body = files[f].decode()
        sample = body[
            body.index(
                "@pytest.mark.asyncio\nasync def test_safe_failure_uses_terminal_attempt_two"
            ) : body.index("class RaisingObserver:")
        ]
        new = (
            sample.replace(
                "test_safe_failure_uses_terminal_attempt_two", "test_no_retry_terminal_attempt"
            )
            .replace("max_retries=1", "max_retries=0")
            .replace("attempt_index == 2", "attempt_index == 1")
        )
        assert "max_retries=0" in new and "attempt_index == 1" in new
        files[f] += ("\n\n" + new).encode()
        selectors[f].append("test_no_retry_terminal_attempt")
    if case == "L02":
        f = next(iter(files))
        files[f] += b"""

@pytest.mark.parametrize("mode", tuple(RetrievalMode))
@pytest.mark.parametrize("order", tuple(CandidateOrdering))
@pytest.mark.parametrize("flag", [False, True])
def test_empty_preserves_input(mode,order,flag):
    pool=CandidatePool(candidates=[], retrieval_mode=mode,ordering=order,degraded=flag)
    assert pool.candidates == ()
    assert (pool.retrieval_mode, pool.ordering, pool.degraded) == (mode,order,flag)
"""
        selectors[f].append("test_empty_preserves_input")
    return dict(q, selectors=selectors), files
