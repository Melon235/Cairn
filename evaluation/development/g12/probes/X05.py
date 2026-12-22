import asyncio
import warnings

import pytest
from atlasrag.domain import observation as o


def snapshot():
    return o.current_invocation_id(), o.current_attempt_index()


@pytest.mark.asyncio
async def test_late_child_keeps_copied_scope():
    before = snapshot()
    resume = asyncio.Event()

    async def read():
        await resume.wait()
        return snapshot()

    with o.observation_invocation("outer"), o.observation_attempt(2):
        with o.observation_invocation("nested"):
            child = asyncio.create_task(read())
        resume.set()
        assert await child == ("nested", 1)
        assert snapshot() == ("outer", 2)
    assert snapshot() == before


def test_equal_names_start_at_one_and_failure_restores():
    with o.observation_invocation("test"), o.observation_attempt(2):
        with pytest.raises(KeyError):
            with o.observation_invocation("test"):
                assert snapshot() == ("test", 1)
                raise KeyError("missing")
        assert snapshot() == ("test", 2)


def test_warning_policy_does_not_expose_observer_error():
    event = o.ProductionObservation(o.ObservationStage.ANSWER, "ok")

    class Broken:
        def observe(self, event):
            raise LookupError("details")

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert o.deliver_observation(Broken(), event) is None
    with pytest.warns(RuntimeWarning) as out:
        o.deliver_observation(Broken(), event)
    assert str(out[0].message) == "production observation delivery failed"
