import itertools

import pytest

from cloud.codex.p21.core import Stop
from cloud.codex.p23 import plan


@pytest.mark.parametrize(
    "name,n,prefix", [("practice", 8, "NGBVVBGN"), ("study", 64, "NGBVGVNBVBGNBNVG")]
)
def test_plan(name, n, prefix):
    rows = plan.schedule(name)
    assert len(rows) == n
    assert "".join(r["arm"] for r in rows).startswith(prefix)
    assert len(plan.validate(name, rows)) == 64
    assert len({(r["project"], r["step"], r["arm"]) for r in rows}) == n
    for _, group in itertools.groupby(rows, lambda r: (r["project"], r["step"])):
        g = list(group)
        assert len({r["scope"] for r in g}) == 1
        by_arm = {r["arm"]: plan.policy(r) for r in g}
        assert by_arm["B"]["context"] == by_arm["G"]["context"] == 3672
        assert by_arm["N"]["context"] == by_arm["V"]["context"] == 0
        assert by_arm["B"]["checks"] == by_arm["V"]["checks"] == 2
        assert by_arm["N"]["checks"] == by_arm["G"]["checks"] == 0


@pytest.mark.parametrize("change", ["omit", "swap", "repeat", "replace", "bool", "cross"])
@pytest.mark.parametrize("name", plan.BATCHES)
def test_reject(name, change):
    rows = plan.schedule(name)
    if change == "omit":
        rows.pop()
    elif change == "swap":
        rows[:2] = rows[:2][::-1]
    elif change == "repeat":
        rows.append(rows[0])
    else:
        key, value = dict(replace=("scope", "?"), bool=("number", True), cross=("project", 9))[
            change
        ]
        rows[0][key] = value
    with pytest.raises(Stop):
        plan.validate(name, rows)


def test_disjoint():
    assert not set(plan.PROJECTS) & set(plan.PRACTICE)
    assert set(plan.assignment("a" * 64)) == set(plan.PROJECTS)
    assert len(set(plan.DESIGN.values())) == 3
    with pytest.raises(Stop):
        plan.assignment("invalid")
    with pytest.raises(Stop):
        plan.schedule("live")
