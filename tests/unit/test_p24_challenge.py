"""All nuisance variants remain outside the original schedule and score."""

from copy import deepcopy

import pytest

from cairn_navigation.repro import imported_call
from cloud.codex.p21.core import Stop
from cloud.codex.p24 import challenge, paired, plan


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_misplaced_example_can_be_detected_without_executing_it(lang):
    prose = "Parser treats a quoted comma as a delimiter.\nKeep internal commas."
    title = "最小复现" if lang == "zh" else "Steps to reproduce"
    label = (
        "同一个终端里另一项无关检查"
        if lang == "zh"
        else "Unrelated diagnostic from the same terminal"
    )

    def code(heading, module):
        return f"\n\n{heading}\n```python\nfrom pkg.{module} import outer\nouter()\n```"

    good = prose + code(title, "read")
    noise = good + code(label, "write")
    q = challenge.variations([prose, good, noise], lang)
    assert list(q.values())[:3] == [prose, good, noise]
    assert imported_call(q["mislabeled"]) == "pkg.write.outer"
    assert imported_call(q["noise"]) == "pkg.read.outer"
    for k in ("plain", "irrelevant", "both", "reverse"):
        assert imported_call(q[k]) is None
    assert q["stop"].endswith(noise)
    for wrong in [good, noise[:20], noise + "```", noise.replace(label, "replacement")]:
        with pytest.raises(Stop):
            challenge.variations([prose, good, wrong], lang)


def fixture():
    sample = []
    probes = []
    keys = {}
    for p, i, s, v in plan.long_schedule():
        lead = dict(rank=1, files=1, decoy=0, size=80)
        record = dict(
            project=str(p), case=i, scope=s, style=v, route="REPORT", opened=1, messages=3
        )
        record.update({r: dict(lead) for r in plan.READERS})
        if i == 1 and v != "plain":
            record["previous"]["rank"] = 0
        sample.append(record)
        keys[f"{p}-{i}-{s}"] = dict(language="zh" if i <= 2 else "en")
        if v == "plain":
            item = dict(
                route="REPORT", rank=1, files=1, supported=False, decoy=False, same=True
            )
            row = dict(project=str(p), case=i, scope=s, swap_same=True)
            row.update({v: dict(item) for v in paired.VARIANTS})
            row["stop"].update(same=False, rank=0, route="ABSENT", files=0)
            row["mislabeled"].update(same=False, rank=0, decoy=True, supported=True)
            probes.append(row)
    return sample, probes, keys


def test_cluster_repeated_conditions_and_link_to_installed_results():
    source, challenge_rows, keys = fixture()
    observed = deepcopy(source)
    stats = paired.principal(source, keys)
    assert stats["whole"]["together"]["pairs"]["previous"] == dict(wins=4, losses=0, ties=12)
    assert stats["limited"]["languages"]["en"]["groups"]["issues"] == 8
    summary = paired.challenges(challenge_rows, source)
    assert summary["whole"]["mislabeled"]["lost"] == 16
    assert summary["limited"]["stop"]["empty"] == 16
    assert paired.risks(summary) == dict(distracted=32, unstable=0, swapped=0, stop_open=0)
    assert source == observed


@pytest.mark.parametrize(
    "name", ["rotate", "rank", "empty", "identity", "extra", "leak", "drift", "short"]
)
def test_bad_projection_or_mismatched_evidence(name):
    real, rows, _ = fixture()
    if name == "rotate":
        rows = rows[1:] + rows[:1]
    elif name == "rank":
        real[0]["candidate"]["rank"] = 0
    elif name == "empty":
        rows[0]["noise"]["files"] = 0
    elif name == "identity":
        real[0]["case"] = 4
    elif name == "extra":
        rows[0]["chosen"] = False
    elif name == "leak":
        rows[0]["irrelevant"]["file"] = "secret path"
    elif name == "drift":
        rows[0]["plain"]["supported"] = True
    elif name == "short":
        real.pop()
    with pytest.raises(Stop):
        paired.challenges(rows, real)
