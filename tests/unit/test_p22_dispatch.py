"""The host retains the original text commitment. Only the bound Recall goes on the wire."""

import json

import pytest
from test_p20_contact import MAIN, prepare

from cairn.context import TaskScope
from cairn.dsh_recall import Recall
from cairn.errors import CairnError
from cairn.first_contact.bridge import Profile, Turn
from cairn.safety import canonical, sha
from cairn_continuity.dispatch import message
from cloud.codex.p21.core import Stop, digest
from cloud.codex.p22 import lab, recheck


def arrange(repo, text):
    pins, _ = prepare(repo, core=MAIN)
    req = Recall(task=text, details=True, max_bytes=3672)
    return req, Profile(
        turn=Turn(batch="demo", line="billing", arm="G", step=1),
        pins=pins,
        config_sha256="f" * 64,
        request_sha256=sha(canonical(req)),
    )


@pytest.mark.parametrize(
    ("text", "expected", "kind"),
    [
        ("abc\n123", "abc\n123", "NONE"),
        ("中文\r\n查找 invoice_total", "中文\n查找 invoice_total", "LINES"),
        ("abc\rxyz", "abc\nxyz", "LINES"),
        ("a\u030a", "å", "NFC"),
        ("Cafe\u0301\r\n  a  b", "Café\n  a  b", "BOTH"),
        ("e\u0301\rA\r\nB\nC", "é\nA\nB\nC", "BOTH"),
        ("⑨ ① 9", "⑨ ① 9", "NONE"),
        ("回归\n\n  abc\n中文", "回归\n\n  abc\n中文", "NONE"),
    ],
)
def test_wire_is_exactly_the_bound_message(repo, text, expected, kind):
    req, profile = arrange(repo, text)
    assert recheck.changes(text) == kind
    assert message(text, digest(text), req, profile) == expected.encode() == req.task.encode()
    if text != expected:
        with pytest.raises(CairnError):
            message(expected, digest(text), req, profile)


@pytest.mark.parametrize(
    "edit", ["digest", "punctuation", "case", "scope", "size", "mode", "raw"]
)
def test_normalization_does_not_substitute_for_profile_or_raw_checks(repo, edit):
    text = "Invoice\r\nFind invoice_total"
    req, profile = arrange(repo, text)
    source = digest(text)
    if edit == "digest":
        source = "a" * 64
    elif edit == "punctuation":
        text += "."
        source = digest(text)
    elif edit == "case":
        text = text.lower()
        source = digest(text)
    elif edit == "scope":
        req = req.model_copy(update={"scope": TaskScope(paths=["pkg/core.py"])})
    elif edit == "size":
        req = req.model_copy(update={"max_bytes": 3160})
    elif edit == "mode":
        profile = profile.model_copy(update={"reports": True})
    else:
        # model_copy does not validate. Even a matching digest cannot legitimize it.
        req = req.model_copy(update={"task": text})
        profile = profile.model_copy(update={"request_sha256": digest(req.model_dump())})
    with pytest.raises(CairnError):
        message(text, source, req, profile)


@pytest.mark.parametrize(
    "text", [" hello", "hello ", "\tA", "hello\n", "\ufeff任务", "任务\u3000"]
)
def test_client_edge_trimming_must_be_resolved_before_authorization(repo, text):
    with pytest.raises(CairnError):
        message(text, digest(text), *arrange(repo, text))


def test_recheck_is_separate_and_can_never_drop_or_substitute_a_first_run_row():
    prior = json.loads((lab.HERE / "locations.json").read_bytes())
    assert digest(prior) == recheck.FIRST
    old = prior["rows"]
    new = [dict(r, status="OK") for r in old]
    changes = ["NONE"] * len(old)
    assert recheck.classify(old, new, changes) == dict(
        prior_equal=13, restored=17, original_OK_NONE=13, original_CLIENT_NONE=17
    )
    new[0]["route"] = "ABSENT"
    assert recheck.classify(old, new, changes)["prior_changed"] == 1
    for fault in (new[:-1], list(reversed(new)), [dict(r, within=0) for r in new]):
        with pytest.raises(Stop):
            recheck.classify(old, fault, changes)
