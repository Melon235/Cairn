"""Evidence accounting independent of the seven release gates."""

from evaluation.development.flash.construction.trial.diagnostics import (
    evidence,
    relative_per_release,
)

P = "app/service/domain.py"


def result(name="read", *, full=True, ok=True):
    return dict(
        type="result", name=name, ok=ok, path=P, full=full, id=name, digest="d", bytes=100
    )


def request(n, **change):
    carried = dict(id="read", digest="d", bytes=100)
    carried.update(change)
    return dict(
        type="request", n=n, delivered=[carried] if n > 1 else [], visible=[P] if n == 1 else []
    )


def response(n):
    return dict(type="settled", n=n)


def measure(*events):
    raw = dict(events=[request(1), response(1), *events])
    return evidence(raw, [P, "UPGRADE.md", "tests/step2.json"])


def test_match_request_and_read_once_before_edit():
    record = measure(result(), request(2), response(2), result("edit"), request(3), response(3))
    assert record["visible_edits"] == record["edited_paths"] == 1
    assert record["visible_read_before_edit"] == 1
    assert record["results"] == {"read": 1, "edit": 1}
    assert record["delivered"] == {"read": 1}


def test_visibility_does_not_prove_a_read_or_that_the_read_preceded_editing():
    for events in (
        (result(), request(2)),
        (result(), request(2, digest="different"), response(2)),
        (result(), request(2, bytes=80), response(2)),
        (result(), request(2, id="new"), response(2)),
        (result(full=False), request(2), response(2)),
        (result(ok=False), request(2), response(2)),
        (request(2), response(2), result()),
    ):
        record = measure(*events)
        assert record["visible_edits"] == 1 and not record["read_edits"]
    late = measure(result("write"), result(), request(2), response(2))
    assert late["read_edits"] == 1 and late["read_before_edit"] == 0


def test_compare_total_cost_over_releases_without_imputing_missing_ratios():
    a, b = dict(released=3, total_ms=600), dict(released=2, total_ms=200)
    assert relative_per_release(a, b, "total_ms") == 2
    assert relative_per_release(a, dict(b, released=0), "total_ms") is None
    assert relative_per_release(dict(a, released=0), b, "total_ms") is None
    assert relative_per_release(a, dict(b, total_ms=0), "total_ms") is None
