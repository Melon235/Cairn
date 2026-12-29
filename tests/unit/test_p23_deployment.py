import pytest

from cloud.codex.p21.core import Stop, digest, load
from cloud.codex.p23 import common, deployment


def read(name):
    return load(common.HERE / f"{name}.json")


def test_detached_receipts_use_all_five_exercises():
    rows = read("drills")
    report = deployment.controls(rows)
    assert report["root"] == digest(rows)
    assert report["totals"] == {
        "frames": 1013,
        "arrivals": 168,
        "reconstructed": 168,
        "boots": 18,
        "denied": 86,
        "duplicates": 0,
    }
    rows["cuts"]["stats"]["duplicates"] += 1
    with pytest.raises(Stop):
        deployment.controls(rows)


def test_compressed_coverage_is_not_a_second_host():
    receipt = read("probe")
    second = read("rebuild")
    assert deployment.check_pair(receipt, second) == digest([receipt, second])
    with pytest.raises(Stop):
        deployment.check_pair(receipt, receipt)
    # Even a fresh lab signature cannot make the same boot independent.
    second["payload"]["recovery"]["boots"][1] = receipt["payload"]["recovery"]["boots"][0]
    with pytest.raises(Stop):
        deployment.check_pair(receipt, common.attested("recovery", second["payload"]))


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("count", 47),
        ("trees", 15),
        ("code", "0" * 64),
        ("physical", True),
        ("provider", 1),
        ("builds", [3, 1]),
    ],
)
def test_rejected_even_if_resigned_by_simulator(field, bad):
    receipt = read("probe")
    trial = read("rebuild")["payload"]
    trial[field] = bad
    with pytest.raises(Stop):
        deployment.check_pair(receipt, common.attested("recovery", trial))


def test_readiness_receipt_rejects_dropped_cleanup_and_port_publication():
    receipt = read("readiness")
    payload = deployment.readiness(receipt)
    assert payload["cleaned"] == payload["created"] == 2
    for extra in (dict(cleaned=1), dict(published_ports=1), dict(openings=2), dict(blocked=0)):
        with pytest.raises(Stop):
            deployment.readiness(common.attested("readiness", payload | extra))
