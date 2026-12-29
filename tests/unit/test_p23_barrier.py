import copy

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p21.core import Stop, file, load, sha
from cloud.codex.p23 import anchor, common, ready


@pytest.mark.parametrize("status", [False, 0, 1, None, "true"])
def test_before_positive_health_no_intent_exists(tmp_path, status):
    tmp_path.chmod(0o700)
    with pytest.raises(Stop, match="NOT_READY"):
        ready.barrier(tmp_path, status)
    assert not list(tmp_path.iterdir())
    claim = ready.barrier(tmp_path, True)
    with pytest.raises(FileExistsError):
        ready.barrier(tmp_path, True)
    assert load(tmp_path / "once", private=True) == claim and claim["reserve"] > 0


def test_health_injection_binds_exact_program_and_unpublished_postgres():
    p = common.HERE / "readiness.json"
    assert sha(file(p)) == anchor.READINESS
    signed = load(p)
    assert common.attest("readiness", signed) == {
        "image": ready.IMAGE,
        "blocked": 2,
        "created": 2,
        "aborted": 1,
        "ready": 1,
        "openings": 1,
        "rejected": 1,
        "cleaned": 2,
        "published_ports": 0,
        "provider": 0,
        "script": common.fingerprint(["ready.py", "ready.sh"]),
    }
    changed = copy.deepcopy(signed)
    changed["payload"]["created"] = 3
    with pytest.raises(InvalidSignature):
        common.attest("readiness", changed)
