"""No process outside the test host can choose the profile, scope or prior turn."""

import pytest
from pydantic import ValidationError

from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.first_contact import Pins
from cairn.first_contact.bridge import (
    MAX_WIRE,
    Accepted,
    Profile,
    Turn,
    _private,
    decode,
    stage,
)
from cairn.safety import canonical, sha
from integrations.dsh.first_contact.build import BASE, INPUTS, files, prepare


def approved():
    turn = Turn(batch="trial", line="first", arm="G", step=2)
    previous = Accepted(
        batch="trial",
        line="first",
        arm="G",
        step=1,
        project="project",
        workspace="pilot",
        commit="a" * 40,
        receipt_sha256="1" * 64,
    )
    pins = Pins(
        head="b" * 40,
        previous=previous.commit,
        revision="c" * 40,
        project="project",
        workspace="pilot",
    )
    request = Recall(task="检索", details=True, max_bytes=3672)
    profile = Profile(
        turn=turn,
        last=previous,
        pins=pins,
        request_sha256=sha(canonical(request)),
        config_sha256="9" * 64,
    )
    return request, profile


@pytest.mark.parametrize(
    "key,bad",
    [
        ("batch", "different"),
        ("line", "next"),
        ("arm", "B"),
        ("project", "new"),
        ("workspace", "other"),
        ("step", 2),
        ("commit", "c" * 40),
    ],
)
def test_profile_rejects_another_delivery(key, bad):
    req, p = approved()
    form = p.model_dump()
    form["last"][key] = bad
    with pytest.raises(ValidationError):
        Profile.model_validate(form)
    form["last"] = None
    with pytest.raises(ValidationError):
        Profile.model_validate(form)
    form = p.model_dump()
    form["turn"]["arm"] = "B"
    with pytest.raises(ValidationError):
        Profile.model_validate(form)


@pytest.mark.parametrize(
    "update",
    [
        {"task": "different"},
        {"max_bytes": 3800},
        {"details": False},
        {"entry_limit": 0},
        {"intents": ("other",)},
        {"scope": {"paths": ["other"]}},
    ],
)
def test_turn_rejects_input_drift(update):
    r, p = approved()
    p.matches(r)
    with pytest.raises(CairnError, match="SCOPE_DENIED"):
        p.matches(Recall.model_validate(r.model_dump() | update))


@pytest.mark.parametrize(
    "data", [b'{"x":0,"x":1}', b'{"field":{"x":0,"x":1}}', b"[]", b" " * MAX_WIRE + b"{}"]
)
def test_wire_is_bounded_unique_json(data):
    with pytest.raises(CairnError):
        decode(data)


def test_private_reader_excludes_prompt_and_rejects_links(repo, tmp_path):
    request, p = approved()
    exe = stage(tmp_path / "turn", repo, p)
    assert exe.stat().st_mode & 0o777 == 0o500
    path = exe.parent / "profile.json"
    data = _private(path, repo, sha(canonical(p)))
    assert request.task.encode() not in data + exe.read_bytes()
    assert Profile.model_validate_json(data) == p
    with pytest.raises(CairnError):
        stage(repo / "bad", repo, p)
    with pytest.raises(FileExistsError):
        stage(exe.parent, repo, p)
    with pytest.raises(CairnError):
        _private(path, repo, "7" * 64)
    link = tmp_path / "link"
    link.symlink_to(path)
    with pytest.raises(CairnError):
        _private(link, repo)
    path.chmod(0o644)
    with pytest.raises(CairnError):
        _private(path, repo)


def test_reproducible_derived_client(tmp_path):
    left, right = tmp_path / "left", tmp_path / "right"
    assert prepare(left) == prepare(right)
    assert set(INPUTS) == {p.name for p in left.iterdir()}
    assert files() == {p.name: p.read_bytes() for p in left.iterdir()}
    assert b"LOCAL_HANDOFF" in (left / "flash.mjs").read_bytes()
    assert b"LOCAL_HANDOFF" not in (BASE / "flash.mjs").read_bytes()
    assert (left / "assessment.mjs").read_bytes() == (BASE / "assessment.mjs").read_bytes()
    with pytest.raises(ValueError):
        prepare(left)
    with pytest.raises(ValueError):
        files(left)


def test_continuation_needs_a_unique_live_entry_and_independent_overlap(repo):
    from test_p20_contact import MAIN
    from test_p20_contact import prepare as tree

    from cairn.first_contact.manifest import scripts
    from cairn.first_contact.select import select, topics
    from cairn.guided.words import hints

    pins, items = tree(repo, core=MAIN, other=MAIN)
    entries = scripts(repo, pins)
    previous = topics("List records by version and content")

    def choose(text, prior, keys=previous, docs=items):
        return select(repo, list(docs), text, hints(text), frozenset(prior), entries, keys)

    path = "pkg/core.py"
    text = "Update by content and version"
    why, leads = choose(text, [path])
    assert why == "CONTINUATION" and [r.record.title for r in leads] == [path]
    assert not choose(text, [])[1]
    assert not choose(text, [path, "pkg/other.py"])[1]
    assert not choose(text, ["pkg/other.py"])[1]
    assert not choose(text, [path], keys=())[1]
    assert not choose(text, [path], docs=())[1]
    assert not choose("Update by content", [path])[1]
    assert not choose("find compress_item by content and version", [path])[1]
    assert not choose("edit code and test file", [path], topics("edit code and test file"))[1]
    assert len(topics(" ".join("term" + str(i) for i in range(600)))) == 128
