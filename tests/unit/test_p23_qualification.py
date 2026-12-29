import copy
import io
import tarfile
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidSignature

from cloud.codex.p21.core import Stop, digest, raw, save
from cloud.codex.p23 import assessment, common, custody, distribution, orders, sources


def test_roster_and_suite_pins():
    assert sources.roster() == [
        "toolz",
        "cachetools",
        "more-itertools",
        "tinydb",
        "boltons",
        "tomlkit",
    ]
    assert set(sources.roster()) == sources.TESTS.keys()
    assert len(set(sources.roster())) == 6
    assert "urlutils" not in sources.BOLTONS
    assert sum(map(len, orders.DRAFTS)) == 18
    assert set("".join(orders.DRAFTS)) == set("OHC")


@pytest.mark.parametrize("name", ["root/../x", "other/x", "/root/x", "root/x/../y"])
def test_no_archive_escapes(name):
    blob = io.BytesIO()
    with tarfile.open(fileobj=blob, mode="w:gz") as tar:
        tar.addfile(tarfile.TarInfo(name))
    with pytest.raises(Stop):
        sources.members(blob.getvalue(), "root")


def test_signed_scope_and_anchored_open(tmp_path):
    message = dict(task="stable")
    envelope = common.attested("order", message)
    assert common.attest("order", envelope) == message
    with pytest.raises(InvalidSignature):
        common.attest("receipt", envelope)
    tamper = copy.deepcopy(envelope)
    tamper["payload"]["task"] = "moved"
    with pytest.raises(InvalidSignature):
        common.attest("order", tamper)
    (tmp_path / "public").mkdir(mode=0o700)
    save(tmp_path / "public/2-1", message)
    records = {"2-1": {"hashes": {"public": digest(message)}}}
    assert custody.read(records, "public", 2, 1, base=tmp_path) == message
    records["2-1"]["hashes"]["public"] = digest({})
    with pytest.raises(Stop, match="OPEN"):
        custody.read(records, "public", 2, 1, base=tmp_path)


@pytest.mark.parametrize(
    "p,s", [(0, 1), (True, 1), (2, False), (6, 2), (5, 4), (3, 5), (4, -1)]
)
def test_no_unregistered_position(p, s):
    with pytest.raises(Stop):
        custody.label(p, s)


def sample():
    cases = {}
    for k in ("public", "test", "boundary", "hidden"):
        cases[k] = dict(
            request=dict(id=k, op="record", data=[k]),
            reference=[0, 1, True],
            previous=[0, 0, True],
            fault=[0, int(k != "boundary"), True],
        )
    return {"judge": dict(cases=cases)}, orders.specimen(cases["test"])


@pytest.mark.parametrize("mode", ["reference", "previous", "fault"])
def test_anonymous_grade_by_behavior(mode):
    card, specimen = sample()
    observed = {k: r[mode] for k, r in card["judge"]["cases"].items()}
    assert assessment.mark(card, specimen, observed) == mode
    observed["hidden"] = [2, "other", False]
    with pytest.raises(Stop, match="UNCLASSIFIED"):
        assessment.mark(card, specimen, observed)


def test_unrelated_error_or_empty_test_cannot_qualify():
    card, specimen = sample()
    observed = {k: r["reference"] for k, r in card["judge"]["cases"].items()}
    with pytest.raises(Stop):
        assessment.mark(card, "{}", observed)
    card["judge"]["cases"]["test"]["previous"] = [0, 1, True]
    with pytest.raises(Stop, match="WEAK_TEST"):
        assessment.mark(card, specimen, observed)


def test_transaction_guard_counts_physical_writes(tmp_path):
    trial = assessment.Trial(tmp_path, "demo")
    test = dict(op="record", data=[1], id="one")
    (tmp_path / "db").write_bytes(raw({"one": [test, 5]}))
    (tmp_path / "db").chmod(0o600)

    def send(*unused):
        return [0, 5, True]

    trial.invoke(send, "first", test)
    with pytest.raises(Stop, match="DUPLICATE_EVENT"):
        trial.invoke(send, "first", test)
    with pytest.raises(Stop, match="DOUBLE_WRITE"):
        trial.invoke(send, "again", test)
    (tmp_path / "db").write_bytes(b"{}")
    with pytest.raises(Stop, match="DATA"):
        trial.invoke(lambda *args: [0, 5, False], "lost", test)


def test_builder_limits_runtime_and_mounts():
    # Use actual fixed /tmp directories only. pytest temp roots can be elsewhere.
    import tempfile

    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        path = Path(tmp)
        args = distribution.command(path, ["demo", "1.0.0"], path, path)
        assert {"--unshare-all", "--disable-userns", "--die-with-parent", "--clearenv"} <= set(
            args
        )
        assert str(common.HERE / "guest.py") in map(str, args)
        assert not set(args) & {"/judge", "/inputs", "/vault", "/source", "/tests", "/ipc"}
        assert args.count("--bind") == 1
