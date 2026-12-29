import pytest

from cloud.codex.p23.rankcheck import reason


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("h", "visible"),  # new heading candidate
        ("v", "visible"),
        ("w", "visible"),
        ("x", "below_three"),
        ("y", "removed_by_merge"),
        ("z", "below_threshold"),
        ("absent", "not_ranked"),
    ],
)
def test_stage_explanation_does_not_confuse_selection_with_truncation(target, expected):
    row = dict(ranked=list("vwxyz"), eligible=list("vwxy"), combined=list("hvwx"))
    assert reason(row, target) == expected
