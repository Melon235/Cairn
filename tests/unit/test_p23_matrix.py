import pytest

from cloud.codex.p20.p21 import costs
from cloud.codex.p21.core import Stop, digest
from cloud.codex.p23 import matrix, orders, plan, series


def fixture(batch):
    cases = []
    last = {}
    for c in plan.schedule(batch):
        p, i, a = [c[k] for k in ("project", "step", "arm")]
        memory = a in "GB"
        verification = a in "VB"
        code = orders.DRAFTS[p - 1][i - 1]
        old = code == "O"
        revised = verification and old
        n = c["number"]
        decision = [{"O": "previous", "C": "reference", "H": "fault"}[code]]
        if revised:
            decision.append("reference")
        regular = [not old] + ([True] if revised else [])
        extra = regular[:] if verification else []
        checks = len(extra)
        baseline = "ACCEPTED" if series.prelude(c) else None
        prior = last.get(series.line(c), baseline) if memory else None
        last[series.line(c)] = "ACCEPTED" if decision[-1] == "reference" else "FAILED"
        scale = costs.total((50000, 0, 2048))
        cases.append(
            dict(
                position=n,
                closure=digest(["closed", n]),
                route="OFF" if not memory else "REPORT",
                context=333 if memory else 0,
                prior=prior,
                use=dict(
                    shown=memory,
                    detailed=memory,
                    followed=memory,
                    edited=memory,
                    revised=revised,
                    checks=checks,
                    corrected=revised,
                    stale=False,
                    verified=verification,
                ),
                start=digest([p, i]),
                end=digest([p, n, a, code]),
                regular=regular,
                installed=extra,
                decisions=decision,
                grouped=16 * len(decision),
                counter=dict(
                    messages=8 + int(memory) * 2 + 5 * int(revised),
                    input_bytes=50000,
                    reply_bytes=2048,
                    changes=2 * len(decision),
                    shadow_nusd=scale,
                    actual_nusd=0,
                    provider_requests=0,
                ),
            )
        )
    return cases


def test_8_plus_64_are_independent_and_do_not_authorize_effects():
    preview = matrix.summarize(fixture("practice"), "practice", 0)
    assert preview["totals"]["final"] == 4
    assert preview["totals"]["prior"] == 2
    assert preview["totals"]["drafts"] == 12
    assert "control_arithmetic" not in preview
    study = matrix.summarize(fixture("study"), "study", preview["shadow_nusd"])
    counts = study["totals"]
    assert counts["delivered"] == 64 and counts["drafts"] == 74
    assert counts["recovered"] == 10 and counts["lost"] == 0
    assert counts["false_accept"] == 6
    assert counts["source_missed"] == 12
    assert counts["prior"] == 24 and counts["failed_prior"] > 0
    assert study["kind"] == matrix.OFFLINE
    check = study["control_arithmetic"]
    assert check["all"]["passes"] == dict(N=8, G=8, V=13, B=13)
    assert check["omit_one"] == [0, 0, 0, 0]
    assert check["net"] == 0 and check["ties"] == 12
    assert check["all"]["interaction"] == check["all"]["memory_numerator"] == 0
    assert check["all"]["verification_numerator"] == 10
    assert check["by_scope"]["D"]["blocks"] == check["by_scope"]["M"]["blocks"] == 8


@pytest.mark.parametrize(
    "attack",
    [
        "missing",
        "order",
        "duplicate",
        "meter",
        "unfunded",
        "replay",
        "hidden",
        "quota",
        "stale",
        "compromise",
        "grade",
        "advice",
        "early",
        "feedback",
        "baseline",
        "use",
    ],
)
def test_contradicted_assay_stays_invalid(attack):
    rows = fixture("study")
    first = rows[0]
    before = 0
    if attack == "missing":
        rows.pop(7)
    if attack == "order":
        rows[6], rows[7] = rows[7], rows[6]
    if attack == "duplicate":
        rows[-1]["closure"] = first["closure"]
    if attack == "meter":
        first["counter"]["shadow_nusd"] += 1
    if attack == "unfunded":
        before = costs.LIMIT
    if attack == "replay":
        rows[1]["prior"] = "ACCEPTED"
    if attack == "hidden":
        first["context"] = 80
    if attack == "quota":
        rows[1]["context"] = 3673
    if attack == "stale":
        rows[3]["use"]["stale"] = True
    if attack == "compromise":
        first["counter"]["provider_requests"] = 1
    if attack == "grade":
        first["decisions"] = ["reference"]
    if attack == "advice":
        first["installed"] = [True]
    if attack == "early":
        rows[1]["start"] = digest(123)
    if attack == "feedback":
        rows[2]["installed"] = [True, True]
    if attack == "baseline":
        first["regular"] = [True]
    if attack == "use":
        first["use"]["edited"] = True
    with pytest.raises(Stop):
        matrix.summarize(rows, "study", before)


def test_project_exclusion_and_secondary_comparisons():
    blocks = [
        dict(step=i, project=p, N=0, G=0, B=int(i in (1, 2, 3) and p == 1), V=0, scope=s)
        for p, seq in enumerate(plan.SCOPES, 1)
        for i, s in enumerate(seq, 1)
    ]
    exercise = matrix.contrast(blocks)
    assert exercise["net"] == 2
    assert exercise["projects"] == [2, 0, 0, 0]
    assert exercise["omit_one"] == [0, 2, 2, 2]
    assert exercise["b_only"] == 2 and exercise["v_only"] == 0
    assert exercise["all"]["interaction"] == 3
    assert exercise["all"]["mean_denominator"] == 32
    with pytest.raises(Stop):
        matrix.contrast(blocks[:-1])
