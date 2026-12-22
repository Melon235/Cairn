import pytest
from atlasrag.services.sync.planner import SyncPlanner
from stage5.helpers import PIPELINE, database, document, entry, scan


def test_surviving_copy_is_not_a_candidate_but_breaks_a_pair(tmp_path):
    left, remain, right = [
        entry(tmp_path, k + ".txt", "one") for k in ("left", "middle", "right")
    ]
    prior = database(document(left), document(remain))
    after = scan(remain, right)
    planner = SyncPlanner()
    receipt = planner.preview_moves(after, prior, pipeline_fingerprint=PIPELINE)
    assert receipt == {
        "plan": planner.plan(after, prior, pipeline_fingerprint=PIPELINE),
        "moves": (),
        "ambiguous": ((("left.txt",), ("right.txt",)),),
    }


def test_content_match_does_not_convert_source_types(tmp_path):
    a = entry(tmp_path, "a.txt", "one")
    b = entry(tmp_path, "b.md", "one")
    result = SyncPlanner().preview_moves(
        scan(b), database(document(a)), pipeline_fingerprint=PIPELINE
    )
    assert not result["moves"] and not result["ambiguous"]
    assert len(result["plan"].actions) == 2


def test_sorted_unique_moves_with_multiple_formats(tmp_path):
    old = database(*(document(entry(tmp_path, i + ".txt", i)) for i in "ba"))
    new = scan(*(entry(tmp_path, "zz" + i + ".txt", i) for i in "ab"))
    result = SyncPlanner().preview_moves(new, old, pipeline_fingerprint="f" * 64)
    assert result["moves"] == (("a.txt", "zza.txt"), ("b.txt", "zzb.txt"))
    assert result["ambiguous"] == ()


def test_invoke_plan_once_and_return_the_same_object(tmp_path, monkeypatch):
    planner = SyncPlanner()
    called = []
    origin = planner.plan

    def traced(*args, **kwargs):
        called.append(origin(*args, **kwargs))
        return called[-1]

    monkeypatch.setattr(planner, "plan", traced)
    result = planner.preview_moves(scan(), database(), pipeline_fingerprint=PIPELINE)
    assert len(called) == 1 and result["plan"] is called[0]
    with pytest.raises(ValueError):
        planner.preview_moves(scan(), database(), pipeline_fingerprint="invalid")


def test_same_hash_retained_and_multiple_disappearing_and_new_paths(tmp_path):
    files = {k: entry(tmp_path, k + ".txt", "shared") for k in "abcde"}
    prior = database(*(document(files[k]) for k in "bac"))
    after = scan(*(files[k] for k in "edc"))
    planner = SyncPlanner()
    report = planner.preview_moves(after, prior, pipeline_fingerprint=PIPELINE)
    assert report["plan"] == planner.plan(after, prior, pipeline_fingerprint=PIPELINE)
    assert report["moves"] == ()
    assert report["ambiguous"] == ((("a.txt", "b.txt"), ("d.txt", "e.txt")),)
