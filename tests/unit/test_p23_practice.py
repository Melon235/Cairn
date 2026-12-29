import copy

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p21.core import Stop, exact
from cloud.codex.p23 import common, trial


def test_published_rehearsal_does_not_allow_a_new_claim_or_a_different_budget():
    published = trial.pinned("practice")
    item = published["payload"]
    data = trial.verified(published, "practice", trial.identity(), 0)
    assert data["metrics"]["totals"]["drafts"] == data["repeated"] == 12
    assert data["metrics"]["totals"]["local_messages"] == 92
    assert data["metrics"]["totals"]["recovered"] == 4
    assert data["metrics"]["totals"]["first"] == 0
    assert data["metrics"]["totals"]["final"] == 4
    assert data["metrics"]["provider_requests"] == data["metrics"]["retries"] == 0
    assert data["metrics"]["shadow_nusd"] > 0 and data["metrics"]["spend_nusd"] == 0
    for code, earlier in ((item["code"], 1), ("0" * 64, 0)):
        with pytest.raises(Stop):
            trial.verified(published, "practice", code, earlier)
    expired = copy.deepcopy(published)
    expired["payload"]["complete"] = False
    with pytest.raises(InvalidSignature):
        trial.verified(expired, "practice", item["code"], 0)
    exact(published, trial.pinned("practice"))


@pytest.mark.parametrize(
    "change",
    ["duplicate", "gap", "hidden_charge", "bad_count", "summary", "restored", "missing_case"],
)
def test_even_a_local_signature_cannot_validate_inconsistent_records(change):
    item = trial.pinned("practice")["payload"]
    rows = item["records"]
    if change == "duplicate":
        rows[0]["closure"] = rows[-1]["closure"]
    elif change == "gap":
        rows.pop()
    elif change == "hidden_charge":
        rows[2]["counter"]["actual_nusd"] = 1
    elif change == "bad_count":
        rows[-1]["counter"]["messages"] += 1
    elif change == "summary":
        item["metrics"]["totals"]["first"] += 1
    elif change == "restored":
        item["restored"] = "a" * 64
    else:
        item["repeated"] -= 1
    foreign = common.attested("summary", item)
    with pytest.raises(Stop):
        trial.verified(foreign, "practice", item["code"], 0)
