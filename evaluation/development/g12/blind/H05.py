"""Move uniqueness is a property of both complete snapshots."""

import pytest
from atlasrag.domain.ingestion.source import derive_revision_id
from atlasrag.repositories.postgres.records import FailedStage, IngestionStatus
from atlasrag.services.sync.failures import SyncPlanError
from atlasrag.services.sync.models import DatabaseDocumentSnapshot, SyncReason
from atlasrag.services.sync.planner import SyncPlanner
from stage5 import helpers as s


class _Recorded(SyncPlanner):
    def __init__(self):
        self.calls = []
        self.returned = None

    def plan(self, scan, database, *, pipeline_fingerprint):
        self.calls.append((scan, database, pipeline_fingerprint))
        self.returned = super().plan(scan, database, pipeline_fingerprint=pipeline_fingerprint)
        return self.returned


def _preview(scan, database, *, moves=(), ambiguous=()):
    planner = _Recorded()
    before = scan.model_dump(), database.model_dump()
    result = planner.preview_moves(scan, database, pipeline_fingerprint=s.PIPELINE)
    assert type(result) is dict
    assert planner.calls == [(scan, database, s.PIPELINE)]
    assert result["plan"] is planner.returned
    assert result == dict(plan=planner.returned, moves=moves, ambiguous=ambiguous)
    assert before == (scan.model_dump(), database.model_dump())
    return result["plan"]


def test_copy_only_on_one_side_still_breaks_uniqueness(tmp_path):
    # The retained paths have both changed. Each is a duplicate on just one side.
    old1 = s.entry(tmp_path, "gone/b.txt", "p")
    old2 = s.entry(tmp_path, "gone/a.txt", "q")
    same1 = s.entry(tmp_path, "keep/p.txt", "p")
    same2 = s.entry(tmp_path, "keep/r.txt", "r")
    target1 = s.entry(tmp_path, "new/z.txt", "p")
    target2 = s.entry(tmp_path, "new/y.txt", "q")
    db = s.database(*(s.document(e) for e in (old1, old2, same1, same2)))
    scan = s.scan(
        target1,
        target2,
        s.entry(tmp_path, "keep/p.txt", "s"),
        s.entry(tmp_path, "keep/r.txt", "q"),
    )
    _preview(
        scan,
        db,
        ambiguous=(
            (("gone/a.txt",), ("new/y.txt",)),
            (("gone/b.txt",), ("new/z.txt",)),
        ),
    )


def test_failed_current_and_building_are_distinct_across_pipeline_changes(tmp_path):
    old = s.entry(tmp_path, "B/report.MD", "published")
    shadow = s.entry(tmp_path, "pending/report.md", "published")
    failed = s.document(
        old,
        status=IngestionStatus.FAILED,
        failed_stage=FailedStage.PARSE,
        current_pipeline="b" * 64,
    )
    both = DatabaseDocumentSnapshot.model_validate(
        failed.model_dump()
        | {
            "building_content_hash": old.content_hash,
            "building_pipeline_fingerprint": s.PIPELINE,
            "building_revision_id": derive_revision_id(
                failed.document_id, old.content_hash, s.PIPELINE
            ),
        }
    )
    other = s.entry(tmp_path, "a/legacy.txt", "published")
    targets = (
        s.entry(tmp_path, "z/renamed.md", "published"),
        s.entry(tmp_path, "A/note.txt", "published"),
        s.entry(tmp_path, "spare.pdf", "published"),
    )
    db = s.database(both, s.document(shadow, current=False), s.document(other))
    scan = s.scan(*targets)
    for item in (old, shadow, other, *targets):
        item.source.absolute_path.unlink()
    _preview(scan, db, moves=(("B/report.MD", "z/renamed.md"), ("a/legacy.txt", "A/note.txt")))


def test_new_source_action_on_known_path_is_never_a_move_target(tmp_path):
    old = s.entry(tmp_path, "old.txt", "value")
    pending = s.entry(tmp_path, "pending.txt", "value")
    db = s.database(s.document(old), s.document(pending, current=False))
    plan = _preview(s.scan(pending), db)
    assert plan.actions[0].reason is SyncReason.NEW_SOURCE
    real = s.entry(tmp_path, "truly-new.txt", "value")
    _preview(s.scan(pending, real), db, ambiguous=((("old.txt",), ("truly-new.txt",)),))


def test_many_to_many_groups_include_only_candidates_sorted_by_path(tmp_path):
    def entries(paths, body):
        return [s.entry(tmp_path, path + ".md", body) for path in paths]

    deleted = entries(["z", "a/2", "a/10"], "copy") + entries(["b"], "second")
    unchanged = entries(["same"], "copy")
    targets = entries(["n/2", "n/10"], "copy") + entries(["y", "x"], "second")
    db = s.database(*(s.document(item) for item in deleted + unchanged))
    _preview(
        s.scan(*targets, *unchanged),
        db,
        ambiguous=(
            (("a/10.md", "a/2.md", "z.md"), ("n/10.md", "n/2.md")),
            (("b.md",), ("x.md", "y.md")),
        ),
    )


def test_planning_errors_happen_before_any_snapshot_traversal(tmp_path):
    planner = _Recorded()
    with pytest.raises(TypeError):
        planner.preview_moves(None, s.database(), pipeline_fingerprint=s.PIPELINE)
    assert len(planner.calls) == 1
    current = s.entry(tmp_path, "candidate.txt", "latest")
    stale = s.document(current, current=False, building_hash="f" * 64)
    with pytest.raises(SyncPlanError) as exc:
        planner.preview_moves(
            s.scan(current), s.database(stale), pipeline_fingerprint=s.PIPELINE
        )
    assert exc.value.code == "STALE_BUILDING_CANDIDATE"
    assert len(planner.calls) == 2
