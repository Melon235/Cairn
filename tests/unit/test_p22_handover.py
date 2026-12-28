"""A valid prior is a navigation hint. The current tree and scope are authoritative."""

import os

import pytest
from conftest import vcs
from pydantic import ValidationError
from test_p20_contact import prepare

from cairn.context import TaskScope
from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.evidence import TrustedRetrievalScope
from cairn.first_contact.bridge import Profile, Turn
from cairn.first_contact.manifest import scripts
from cairn.safety import canonical, sha
from cairn_continuity import Continuity
from cairn_continuity.bridge import stage
from cairn_continuity.handover import bind, capture, concepts, production

TASK = "Support ledger reconciliation when the monthly export is reopened."


def arrange(repo, primary="pkg/main.py", result="ACCEPTED"):
    pins, items = prepare(
        repo,
        main="def apply_discount(): return 2\n",
        cache="def refresh_cache(): return 3\n",
        test_example="def test_report(): pass\n",
    )
    initial = Turn(batch="dev", arm="G", line="one", step=1)
    receipt = capture(
        repo,
        initial,
        project=pins.project,
        workspace=pins.workspace,
        scope=TaskScope(),
        task=TASK,
        delivery="a" * 64,
        outcome=result,
        primary=primary,
    )
    accepted = receipt.accepted(sha(canonical(receipt)))
    profile = Profile(
        turn=initial.model_copy(update=dict(step=2)),
        pins=pins.model_copy(update={"previous": pins.head}),
        last=accepted,
        config_sha256="a" * 64,
        request_sha256="b" * 64,
    )
    return profile, receipt, items


def ask(repo, profile, proof, items, text):
    pins = profile.pins
    local = Continuity(repo, text, Recall(task=text, details=True), pins, scripts(repo, pins))
    local.receipt = bind(repo, profile, proof)
    result = local.retrieve(text, TrustedRetrievalScope(pins.revision, "b" * 64, items))
    choices = {r.memory_id: r.title for r in items}
    return local.decision, [choices[d["memory_id"]] for d in result.documents]


@pytest.mark.parametrize(
    "task",
    [
        "继续上次的工作",
        "继续",
        "接着上一轮的改动。",
        "接着上次做吧",
        "Resume the previous session",
        "Continue where we left off.",
        "Please resume our last task",
        "pick up from the previous session",
    ],
)
def test_unambiguous_multi_file_prior(repo, task):
    data = arrange(repo)
    assert ask(repo, *data, task) == ("PREVIOUS", ["pkg/main.py"])


def test_topics_need_specific_overlap(repo):
    data = arrange(repo)
    assert ask(repo, *data, "Finish the monthly ledger reconciliation.")[0:2] == (
        "CONTINUATION",
        ["pkg/main.py"],
    )
    assert ask(repo, *data, "Finish the monthly recommendations.")[1] == []
    assert not concepts("please continue this task again")
    assert ask(repo, *data, "new topic: monthly ledger reconciliation")[1] == []


@pytest.mark.parametrize(
    "task", ["Find refresh_cache", "开启缓存，先查找 refresh_cache。", "refresh_cache"]
)
def test_new_symbol_wins(repo, task):
    assert ask(repo, *arrange(repo), task) == ("SYMBOL", ["pkg/cache.py"])


def test_no_unconditional_previous_match(repo):
    data = arrange(repo)
    assert ask(repo, *data, "Keep working on volcano eruption alerts") == ("ABSENT", [])
    assert ask(repo, *data, "Find missing_name") == ("ABSENT", [])
    assert ask(repo, *data, "refresh the cache")[1][0] == "pkg/cache.py"


def test_missing_authoritative_fact_and_ambiguity_abstain(repo):
    profile, proof, items = arrange(repo, None)
    assert ask(repo, profile, proof, items, "继续") == ("AMBIGUOUS", [])
    assert ask(repo, profile, proof, items, "Find refresh_cache")[1] == ["pkg/cache.py"]


def test_no_extra_authority_and_no_details_from_omitted_sources(repo):
    profile, proof, items = arrange(repo)
    visible = [r for r in items if r.title != "pkg/main.py"]
    assert ask(repo, profile, proof, visible, "继续") == ("ABSENT", [])
    assert ask(repo, profile, proof, (), "继续") == ("ABSENT", [])


def test_failure_does_not_propagate_success(repo):
    data = arrange(repo, None, "FAILED")
    assert ask(repo, *data, "继续上次的工作") == ("ABSENT", [])
    assert ask(repo, *data, "monthly ledger reconciliation") == ("ABSENT", [])
    assert ask(repo, *data, "查找 apply_discount") == ("SYMBOL", ["pkg/main.py"])


@pytest.mark.parametrize(
    "field,value",
    [
        ("step", 3),
        ("arm", "B"),
        ("line", "x"),
        ("batch", "b"),
        ("project", "foreign"),
        ("workspace", "other"),
        ("commit", "7" * 40),
        ("primary", "pkg/cache.py"),
        ("topics", ()),
        ("scope_sha256", "8" * 64),
        ("delivery_sha256", "2" * 64),
        ("result", "FAILED"),
    ],
)
def test_no_record_substitution(repo, field, value):
    profile, proof, _ = arrange(repo)
    changed = proof.model_copy(update={field: value})
    with pytest.raises(CairnError):
        bind(repo, profile, changed)


def test_no_missing_or_foreign_admission(repo):
    profile, proof, _ = arrange(repo)
    with pytest.raises(CairnError):
        bind(repo, profile, None)
    for key, value in (("arm", "B"), ("step", 3), ("batch", "new"), ("line", "foreign")):
        other = profile.turn.model_copy(update={key: value})
        with pytest.raises(ValidationError):
            bind(repo, profile.model_copy(update={"turn": other}), proof)
    pins = profile.pins.model_copy(update={"scope": TaskScope(paths=["pkg/main.py"])})
    with pytest.raises(CairnError):
        bind(repo, profile.model_copy(update={"pins": pins}), proof)
    with pytest.raises(CairnError):
        proof.accepted("0" * 64)


@pytest.mark.parametrize("fault", ["changed", "dropped", "dirty", "replaced", "scope"])
def test_no_stale_pin_or_changed_approval(repo, fault):
    profile, proof, _ = arrange(repo)
    path = repo / "pkg/main.py"
    if fault == "scope":
        bad = proof.model_copy(update={"changes": proof.changes[1:]})
        with pytest.raises(CairnError):
            bind(
                repo,
                profile.model_copy(update={"last": bad.accepted(sha(canonical(bad)))}),
                bad,
            )
        return
    if fault == "replaced":
        os.link(path, repo.parent / "outside")
    elif fault == "dropped":
        path.unlink()
    else:
        path.write_text("def new_api(): pass\n")
    if fault in {"dropped", "changed"}:
        vcs(repo, "commit", "-qam", "Updated public files")
        profile = profile.model_copy(
            update={
                "pins": profile.pins.model_copy(update={"head": vcs(repo, "rev-parse", "HEAD")})
            }
        )
    with pytest.raises(CairnError):
        bind(repo, profile, proof)


def test_allow_one_intervening_unrelated_commit(repo):
    profile, proof, items = arrange(repo)
    (repo / "design.md").write_text("New public check documentation.\n")
    vcs(repo, "commit", "-qam", "New public instructions")

    def pinned():
        return profile.model_copy(
            update={
                "pins": profile.pins.model_copy(update={"head": vcs(repo, "rev-parse", "HEAD")})
            }
        )

    assert ask(repo, pinned(), proof, items, "继续") == ("PREVIOUS", ["pkg/main.py"])
    (repo / "design.md").write_text("Another commit.\n")
    vcs(repo, "commit", "-qam", "Extra")
    with pytest.raises(CairnError):
        bind(repo, pinned(), proof)


@pytest.mark.parametrize(
    "path",
    [
        "test_app.py",
        "pkg/demo_test.py",
        "a/fixtures/data.py",
        "pkg/tests/routing.py",
        "app/check/cli.py",
        "app/models.md",
        "app/examples/guide.py",
    ],
)
def test_do_not_resume_from_test_or_metadata(path):
    assert not production(path)


def test_host_owns_link(repo, tmp_path):
    profile, proof, _ = arrange(repo)
    path = stage(tmp_path / "session", repo, profile, receipt=proof)
    link = path.with_name("prior.json")
    assert link.read_bytes() == canonical(proof)
    assert sha(link.read_bytes()) in path.read_text()
    assert TASK.encode() not in link.read_bytes()
    assert link.stat().st_mode & 0o777 == 0o400
    with pytest.raises(CairnError):
        stage(tmp_path / "new", repo, profile)
