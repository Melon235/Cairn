"""One-turn framing and freshness. No running services or external model required."""

import io
import json

import pytest

from cairn import dsh_assess
from cairn.claims import MAX_IPC, PlanInput


def frame(n=1, **fields):
    values = dict(
        schema=1,
        op="plan",
        epoch=1,
        turn_tag="a" * 32,
        request_id=f"{n:032x}",
        policy_digest="b" * 64,
        body=dict(task="Check invoice", head="1" * 40, revision="2" * 40, snapshot="3" * 64),
    )
    req = dsh_assess.ENVELOPE.validate_json(json.dumps({**values, **fields}))
    return req, req.body


@pytest.mark.parametrize(
    "override",
    [
        {"turn_tag": "0" * 32},
        {"request_id": "0" * 31 + "1"},
        {"epoch": 0},
        {"policy_digest": "c" * 64},
        {"task": "other"},
        {"revision": "5" * 40},
        {"head": "6" * 40},
    ],
)
def test_single_turn(override):
    context = dsh_assess._Turn(b"x" * 32)
    context.admit(*frame())
    req, body = frame(
        2, **{k: v for k, v in override.items() if k not in PlanInput.model_fields}
    )
    body = body.model_copy(
        update={k: v for k, v in override.items() if k in PlanInput.model_fields}
    )
    with pytest.raises(ValueError, match="sequence"):
        context.admit(req, body)
    req, body = frame(3, epoch=2)
    context.admit(req, body.model_copy(update={"snapshot": "0" * 64}))


def test_finite_frames_and_fresh_binding(monkeypatch, tmp_path):
    counter = []
    monkeypatch.setattr(dsh_assess, "_key", lambda: b"x" * 32)
    monkeypatch.setattr(dsh_assess, "load", lambda cfg: counter.append(cfg))
    monkeypatch.setattr(dsh_assess, "MemoryService", lambda bound: object())

    def run(lines):
        stream = io.BytesIO()
        dsh_assess.serve_turn(tmp_path, tmp_path, io.BytesIO(lines), stream)
        return stream.getvalue()

    for payload in [b"no newline", b"1" * (MAX_IPC + 1) + b"\n"]:
        with pytest.raises(ValueError, match="frame"):
            run(payload)
    assert not counter
    assert len(run(b'{"schema":1}\n' * 2).splitlines()) == len(counter) == 1
    counter.clear()
    monkeypatch.setattr(dsh_assess, "dispatch", lambda *a, **k: b'{"ok":true}')
    assert len(run((b"1" * MAX_IPC + b"\n") * 65).splitlines()) == len(counter) == 64
