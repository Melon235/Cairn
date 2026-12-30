import pytest

from cloud.codex.p21 import packet
from cloud.codex.p21.core import Stop, decode, digest, raw
from cloud.codex.p24 import assign, choice, material, plan

A = "app/toy/left/rule.py"
B = "app/toy/right/rule.py"
MANIFEST = """[project.scripts]
alpha = "toy.left.rule:main"
beta = "toy.right.rule:main"
"""
CARD = dict(
    instruction="Fix equality in one limit",
    before="return v > 8",
    after="return v >= 8",
    example=dict(request={"v": 8}, expected=True),
    exports={"alpha": "left_shipment_limit", "beta": "right_shipment_limit"},
)
NOTE = raw(CARD).decode()


@pytest.mark.parametrize(
    "task,opened,target,reason",
    [
        ("Continue where we left off.", None, None, "unresolved"),
        ("Continue where we left off.", A, A, "resume"),
        ("Continue where we left off.", "other", None, "unresolved"),
        ("接着上一轮的改动。", B, B, "resume"),
        ("Correction. Find right_shipment_limit", A, B, "symbol"),
        ("Find missing_entry", A, None, "missing"),
        ("Read " + B, A, B, "path"),
        ("Read rule.py", B, None, "uncertain"),
        ("Read /root/rule.py", B, None, "uncertain"),
        ("Find rule.py", None, None, "uncertain"),
        ("Read " + B + " or " + A, A, None, "uncertain"),
        ("Revoked. Stop and wait.", A, None, "withdrawn"),
        ("撤回修改，不要继续。", B, None, "withdrawn"),
        ("Fix alpha", B, A, "public"),
        ("Fix alpha and beta", B, None, "conflict"),
        ("Fix toy.right.rule", A, B, "public"),
        ("Review the right shipment case", A, B, "public_words"),
        ("Separate topic involving mango trees", A, None, "unresolved"),
    ],
)
def test_same_decision_only_from_public_evidence(task, opened, target, reason):
    assert choice.decide(task, MANIFEST, NOTE, opened) == (target, reason)


def test_no_permission_expansion_or_unrelated_patch():
    source = "def left_shipment_limit(v):\n    return v > 8\n"
    out = choice.patch(A, source, MANIFEST, NOTE)
    assert set(out) == {packet.SPECIMEN, A}
    assert out[A] == "def left_shipment_limit(v):\n    return v >= 8\n"
    assert decode(out[packet.SPECIMEN].encode()) == dict(command="alpha", **CARD["example"])
    for wrong in (source + source, source.replace("left_", "right_"), out[A]):
        with pytest.raises((Stop, ValueError)):
            choice.patch(A, wrong, MANIFEST, NOTE)
    with pytest.raises(Stop):
        choice.patch("app/toy/other/rule.py", source, MANIFEST, NOTE)


def test_real_installation_alternatives_separate_and_balanced():
    data = assign.pinned()
    assert len(data) == 4
    for details in data.values():
        packs = [details["current"], details["original"], *details["alternatives"]]
        for key in ("wheel", "answers"):
            assert len({r[key] for r in packs}) == 4
        assert sum(r["checks"] for r in packs) == 72
        assert not any(r["failures"] for r in packs)
        assert len(set(details["tasks"])) == 6
    assert len(set(d["visible"] for d in data.values())) == 4


def test_arms_only_change_available_history_and_reader(monkeypatch):
    files = {A: "old", B: "old"}
    subject = dict(
        before=files, delta={A: "new", B: "new"}, tasks=[f"case {n}" for n in plan.QUERIES]
    )
    project = {"subjects": subject, "prior": {"primary": A, "task": "update"}}
    pins = {
        str(k): dict(
            visible=digest(material.common.hashes(subject["delta"])),
            commit="1" * 40,
            tasks=[digest(s) for s in subject["tasks"]],
        )
        for k in range(1, 5)
    }
    monkeypatch.setattr(assign, "data", lambda _, p, kind: project[kind])
    groups = {}
    seen = set()
    for i, triple in enumerate(plan.edits(), 1):
        item = assign.cell("edits", i, triple)
        job = assign.issue(pins, item, digest("version"))
        run = assign.actor(job)
        assert run.session not in seen
        seen.add(run.session)
        assert run.memory == (triple[2] != "current")
        assert bool(job["prior"]) == (
            triple[1] != "first" and triple[2] in ("previous", "candidate")
        )
        assert "labels" not in job and "targets" not in job and "kind" not in job
        groups.setdefault(triple[:2], set()).add((run.snapshot, run.material, job["head"]))
        with pytest.raises(Stop):
            assign.actor(job | {"request": "replaced"})
    assert len(seen) == 96 and len(groups) == 24 and all(len(v) == 1 for v in groups.values())


@pytest.mark.parametrize(
    "invalid",
    ["/root/rule.py", "/root/rule.py.bak", "..//rule.py", r"c:\root\rule.py", "/root/rule.PY"],
)
def test_bad_path_cannot_fall_back_to_a_command(invalid):
    assert choice.decide("Read " + invalid + " for alpha", MANIFEST, NOTE, A) == (
        None,
        "uncertain",
    )


def test_baseline_can_use_all_public_words_despite_a_misleading_lead():
    for opened in (None, A, B):
        assert choice.decide("Please update right shipment limit", MANIFEST, NOTE, opened) == (
            B,
            "public_words",
        )
