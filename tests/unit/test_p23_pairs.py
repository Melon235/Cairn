from cloud.codex.p23 import mechanism, pairs, probes


def test_only_unobserved_controls_are_eligible():
    assert pairs.HAVE == ("continue", "correct", "revoke", "switch", "missing")
    assert pairs.remaining(True) == ("exact", "basename")
    assert pairs.HAVE + pairs.remaining(True) == pairs.remaining(False) == probes.HISTORY
    assert (
        5
        + sum(
            len(pairs.remaining(i == 0)) for i, _ in enumerate(mechanism.allocation("adjacent"))
        )
        == 112
    )


def test_revised_adapter_keeps_primary_precommitment():
    assert mechanism.version() == pairs.ORIGINAL
    assert pairs.version() != pairs.ORIGINAL
