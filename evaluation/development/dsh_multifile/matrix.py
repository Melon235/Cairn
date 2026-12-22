"""Compare source ranks in matched pools and at dsh's visible boundary. No judge input."""

import argparse
import os
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from cairn import atlas_worker
from cairn.atlas_session import WorkerSession
from cairn.binding import load
from cairn.context import item
from cairn.dsh_display import Budget
from cairn.dsh_recall import Recall, _assemble, recall
from cairn.dsh_search import LocalHistory, focus
from cairn.evidence import Evidence, TrustedRetrievalScope
from cairn.index_view import index_view
from cairn.safety import canonical, digest
from cairn.service import MemoryService

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dsh_retrieval"))
from diagnose import inputs, registry  # noqa: E402


class Sampler(WorkerSession):
    controls = None

    def request(self, command, root, env, data, fds):
        assert not fds and Path(command[-1]).resolve() == Path(atlas_worker.__file__).resolve()
        self.controls = None
        tool = Path(__file__).with_name("branch_worker.py").resolve()
        raw = super().request([*command[:-1], str(tool), command[-1]], root, env, data, fds)
        self.controls = raw.pop("paired_controls")
        return raw


def projection(root, scope, groups, request, reference, parents, scored, *, recover=True):
    """Replay only rank and real score inputs to the local blender.

    A control is never passed to the production verifier or labeled as an index
    result. Check both endpoints against complete, separately verified deliveries.
    """

    class Order:
        def retrieve(self, query, selected):
            assert selected is scope
            return Evidence(
                reasons=(),
                documents=tuple(
                    dict(
                        memory_id=groups[group].memory_id,
                        record_version=groups[group].record_version,
                        ordering="RERANKER" if scored else "RRF",
                        scores={"rerank_score": score},
                    )
                    for group, score in parents
                ),
            )

    local = LocalHistory(
        root=root, atlas=Order() if parents is not None else None, recover=recover
    )
    query = focus(request.task)
    matched = local.retrieve(query, scope)
    # Imported implementation facts have no rules, sections, lessons or edges.
    records = {r.memory_id: r for r in scope.records}
    pack = SimpleNamespace(
        lessons=[],
        concepts=[],
        decisions=[],
        wiki_context=[],
        related_implementations_and_tests=[],
        coverage=SimpleNamespace(relation_omitted=0),
        implementation_facts=[item(records[d["memory_id"]]) for d in matched.documents],
    )
    memory = {k: reference[k] for k in ("head", "snapshot", "project", "revision")}
    memory.update(rules=[], wiki=[], evidence=[], ranking=local.ranking, partial=False)
    if parents is not None:
        memory.update(indexed=scope.revision, degraded=[])
    budget = Budget(request.max_bytes, True)
    _assemble(pack, local, memory, root, budget, request.model_copy(update={"task": query}))
    assert budget.fits(memory)
    return budget.view(memory), {
        "offered": [records[d["memory_id"]].title for d in matched.documents],
        "flow": local.flow,
        "bridges": sorted(records[mid].title for mid in local.bridges),
    }


def visible(display):
    return list(
        dict.fromkeys(
            row["title"]
            for row in display["evidence"]
            if row["kind"] == "IMPLEMENTATION_FACT" and row["text"].strip()
        )
    )


def compare(service, session, view, scope, case):
    assert digest(case["task"]) == case["task_hash"]
    groups = registry(view)
    request = Recall(task=case["task"], details=True)
    root = service.bound.repo
    result = recall(
        service, request, root, host_json=True, retrieval="atlas-required", session=session
    )
    assert result["memory"]["revision"] == scope.revision
    assert result["memory"]["snapshot"] == scope.code_fingerprint
    assert result["retrieval"]["ordering"] == "RERANKER" and not result["retrieval"]["reasons"]
    pools, parents = session.controls["pools"], session.controls["parents"]
    assert len(pools["dense"]) == result["retrieval"]["dense_hits"]
    assert len(pools["bm25"]) == result["retrieval"]["bm25_hits"]
    assert set(pools["rrf"]) <= set(pools["bm25"]) | set(pools["dense"])
    arms = {}
    # Only the order is exposed in rrf_order. The score-based positive and
    # co-change paths can then be distinguished from changes of rank alone.
    variants = {
        "lexical": None,
        **parents,
        "rrf_order": [(group, None) for group, _ in parents["rrf_bge"]],
        "before_reserve_local": None,
        "before_reserve_bge": parents["rrf_bge"],
    }
    for name, selected in variants.items():
        scored = name.endswith("_bge")
        if selected:
            assert len(selected) <= 5
            assert all(s is None or (scored and 0 <= s <= 1) for _, s in selected)
            assert (selected[0][1] is not None) == scored
        shown, steps = projection(
            root,
            scope,
            groups,
            request,
            result["memory"],
            selected,
            scored,
            recover=not name.startswith("before_reserve"),
        )
        if name == "rrf_bge":
            assert shown == result["display"]
            assert steps["flow"] == result["retrieval"]["parent_flow"]
        arms[name] = {
            "parents": [groups[g].title for g, _ in selected or []],
            "locator": [e["title"] for e in shown["evidence"] if e.get("locator_only")],
            "shared": [e["title"] for e in shown["evidence"] if e.get("shared_with")],
            "binding": [
                e["title"]
                for e in shown["evidence"]
                if "[import " in e["text"] or "[__all__" in e["text"]
            ],
            "bytes": len(canonical(shown)),
            **steps,
            "visible": visible(shown),
            "view_sha256": digest(shown),
        }
    return {
        "id": case["id"],
        "task_hash": case["task_hash"],
        "revision": scope.revision,
        "head": result["memory"]["head"],
        "arms": arms,
        "branch_ms": session.controls["branch_ms"],
        "warm": result["retrieval"]["timings"]["reused_worker"],
        "pools": {k: [groups[g].title for g in values] for k, values in pools.items()},
    }


def main():
    if not __debug__:
        raise RuntimeError("Enable verification")
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    header, queries = inputs(args.inputs)
    service = MemoryService(load(Path(os.environ["CAIRN_CONFIG"])))
    assert Path.cwd() == service.bound.repo
    state = service.read()
    assert state.code.head_commit == header["base"] and not state.code.dirty
    view = index_view(service.bound, state)
    groups = registry(view)
    scope = TrustedRetrievalScope(
        state.revision, view.fingerprint, tuple(groups.values()), state.code.fingerprint
    )
    with (
        closing(Sampler(gpu_idle_seconds=30)) as session,
        args.output.open("xb") as out,
    ):
        for case in queries:
            row = compare(service, session, view, scope, case)
            out.write(canonical(row) + b"\n")
            out.flush()
            print("matched", case["id"], flush=True)
    end = service.read()
    assert end.revision == state.revision and end.code.fingerprint == state.code.fingerprint


if __name__ == "__main__":
    main()
