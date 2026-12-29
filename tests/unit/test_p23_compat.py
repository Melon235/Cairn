import copy

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p21.core import Stop, file, load, sha
from cloud.codex.p23 import anchor, common, compat


def test_upstream_on_rebuilt_initial_packages():
    p = common.HERE / "baseline.json"
    assert sha(file(p)) == anchor.BASELINE
    note = load(p)
    totals = compat.verified(note, "base")
    assert totals == dict(submissions=6, packages=6, passed=1121, skipped=1)
    with pytest.raises(Stop):
        compat.verified(note, "practice")


@pytest.mark.parametrize("field", ["version", "submissions", "skipped", "replacement"])
def test_wrong_wheel_or_test_count_rejected_even_when_resigned(field):
    item = load(common.HERE / "baseline.json")
    suspect = copy.deepcopy(item)
    body = suspect["payload"]
    if field == "version":
        body["code"] = "0" * 64
    if field == "skipped":
        body["groups"]["more-itertools"]["skipped"] = 0
    if field == "replacement":
        del body["groups"]["boltons"]
    if field == "submissions":
        body["groups"]["cachetools"]["submissions"] += 1
    with pytest.raises(InvalidSignature):
        compat.verified(suspect, "base")
    with pytest.raises(Stop):
        compat.verified(common.attested("compatibility", body), "base")
