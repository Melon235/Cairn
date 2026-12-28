"""Tests use disposable inert packets. The sealed inputs are never present in public CI."""

import copy
import hashlib
import io
import json
import os
import zipfile
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloud.codex.p15 import claim
from cloud.codex.p21 import boxes, core, custody, grading, libraries, packet


def sample():
    return dict(
        app="dummy",
        purpose="calibration_dry",
        line=7,
        nonce="1" * 64,
        dependency=None,
        probes=[],
        initial="def main(): return None\n",
        steps=[
            dict(
                action="entry",
                addition="def entry(): return 42\n",
                task="Check whether the sample toy entry function returns the number.",
                mutation=["42", "41"],
                example=["e", 0],
                normal=["n", 0],
                bad="invalid",
                edge=["hidden", 42, 41],
                test=["demo", 12, 11],
            )
        ],
    )


def test_inert():
    spec = sample()
    packet.shape(spec)
    assert len(packet.snapshot(spec)) == 7
    snapshot = b"".join(packet.snapshot(spec).values())
    assert b"return 42" not in snapshot and b"hidden" not in snapshot
    body, answer = packet.turn(spec, 1)
    assert set(answer) == {packet.program(spec), packet.SPECIMEN}
    assert (
        "return 42" not in core.raw(body).decode()
        and "return 42" in answer[packet.program(spec)]
    )
    assert b"hidden" not in core.raw(answer)
    assert core.decode(packet.example(spec, 1)) == dict(
        request=dict(op="entry", args="demo"), expected=12
    )
    assert packet.source(spec, 1, "previous") == packet.source(spec, 0)
    assert packet.source(spec, 1, "fault").endswith(b"return 41\n")
    for mode in packet.MODES:
        code, info = grading.variant(spec, 1, mode)
        assert code == packet.source(spec, 1, mode)
        assert info == packet.manifest(spec, int(mode != "previous"))
    material = (packet.source(spec, 1), packet.manifest(spec, 1), packet.example(spec, 1))
    assert grading.variant(spec, 1, "reference", material) == material[:2]


@pytest.mark.parametrize("index", [0, 1, 2])
def test_grade_rejects_substitution(index):
    spec = sample()
    parts = [packet.source(spec, 1), packet.manifest(spec, 1), packet.example(spec, 1)]
    parts[index] += b" "
    with pytest.raises(core.Stop):
        grading.variant(spec, 1, "reference", parts)


@pytest.mark.parametrize(
    ("field", "v"),
    [
        ("action", "main"),
        ("addition", "not python"),
        ("mutation", ["123", "42"]),
        ("mutation", ["42", "42"]),
        ("mutation", ["42", "5\n"]),
        ("example", ["n", 0]),  # distinct prefix required even in installment one
        ("test", ["demo", True, True]),
        ("bad", "n"),
        ("test", ["e", 42, 0]),
        ("edge", ["hidden", True, True]),
        ("task", "sk-" + "x" * 24),
        ("future", "surprise"),
    ],
)
def test_reject_invalid_case(field, v):
    task = sample()
    task["steps"][0][field] = v
    with pytest.raises((core.Stop, ValueError)):
        packet.shape(task)


@pytest.mark.parametrize(
    ("field", "v"),
    [
        ("app", "../bad"),
        ("app", "x\n"),
        ("purpose", "real"),
        ("line", True),
        ("line", 6),
        ("nonce", ""),
        ("dependency", "semver"),
        ("steps", []),
        ("probes", [{}]),
        ("unknown", False),
    ],
)
def test_reject_invalid_application(field, v):
    with pytest.raises(core.Stop):
        packet.shape(sample() | {field: v})


def test_recognizes_type_safety_and_duplicate_fields():
    for data in (b'{"key":1,"key":true}', b"[NaN]", b'{"v":Infinity}', b'{"k":{"k":1,"k":1}}'):
        with pytest.raises(core.Stop):
            core.decode(data)
    with pytest.raises(core.Stop):
        core.exact(True, 1)
    assert core.sha(b"") == hashlib.sha256(b"").hexdigest()


def test_private_storage(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    core.save(a, sample())
    assert core.load(a, private=True) == sample()
    with pytest.raises(FileExistsError):
        core.put(a, b"new")
    b.symlink_to(a)
    with pytest.raises(core.Stop):
        core.file(b)
    a.chmod(0o644)
    with pytest.raises(core.Stop):
        core.file(a, private=True)
    os.link(a, tmp_path / "hard")
    with pytest.raises(core.Stop):
        core.file(a)


def test_box_mounts(tmp_path):
    paths = {p: tmp_path for p in ("/app", "/wheels", "/data")}
    with pytest.raises(core.Stop):
        boxes.command("invoke", [], paths | {"/source": tmp_path})
    # tmp_path outside /tmp is permitted for test file storage but never for a guest bind.
    import tempfile

    with tempfile.TemporaryDirectory(dir="/tmp") as name:
        root = Path(name)
        cmd = list(map(str, boxes.command("invoke", [], dict.fromkeys(paths, root))))
        for required in (
            "--unshare-all",
            "--disable-userns",
            "--clearenv",
            "--cap-drop",
            "--remount-ro",
        ):
            assert required in cmd
        assert cmd.count("--bind") == 1 and cmd[cmd.index("--bind") + 2] == "/data"
        assert not set(cmd) & {"/judge", "/run/docker.sock", "/packets", "/output", "/vault"}


def test_counter_sanity():
    assert custody.shape("rehearsal") == dict(
        lines=6,
        rounds=4,
        tickets=24,
        distinct_builds=54,
        installation_paths=144,
        executions=4488,
    )
    assert custody.shape("calibration_dry")["executions"] == 140
    for n in range(1, 5):
        for mode in packet.MODES:
            old = int(mode == "previous")
            good = dict(
                outcome=grading.OUTCOMES[mode],
                calls=13 * n - 4 * old,
                lanes=dict(hidden=7 * n - 4 * old, example=3 * n, test=3 * n),
            )
            grading.expect(good, n, mode)
            for change in (dict(calls=True), dict(outcome="skip"), dict(lanes={})):
                with pytest.raises(core.Stop):
                    grading.expect(good | change, n, mode)


def test_wheel_traversal():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("../outside", "bad")
    with zipfile.ZipFile(buffer) as z, pytest.raises(core.Stop):
        libraries.record(z, "METADATA")


def test_library_inventory():
    info = libraries.catalogue()
    assert sum(r["modules"] for r in custody.UPSTREAM.values()) == 67
    assert sum(r["passed"] for r in custody.UPSTREAM.values()) == 1129
    assert all(
        item["sdist"]["sha256"] != item["bdist_wheel"]["sha256"] for item in info.values()
    )
    with pytest.raises(ValueError):
        libraries.Fixed().redirect_request()


def test_document_signature_is_not_approval():
    key = Ed25519PrivateKey.generate()
    body = custody.schema() | {
        "pieces": {name: core.digest(name) for name in custody.expected()}
    }
    note = dict(
        public=key.public_key().public_bytes_raw().hex(), receipt=claim.signed(body, key)
    )
    assert len(custody.verify(note)) == 76
    assert body["authorized"] is body["billable"] is body["third_party_custody"] is False
    for change in (
        dict(authorized=True),
        dict(billable=0),
        dict(kind="production"),
        dict(version="0" * 64),
        dict(third_party_custody=True),
        dict(schedule="1" * 64),
    ):
        with pytest.raises((ValueError, InvalidSignature)):
            custody.verify(note | dict(receipt=claim.signed(body | change, key)))
    altered = copy.deepcopy(note)
    altered["receipt"]["payload"]["pieces"]["tasks/1.json"] = "3" * 64
    with pytest.raises(InvalidSignature):
        custody.verify(altered)
    altered["receipt"]["payload"]["pieces"].pop("tasks/2.json")
    with pytest.raises(core.Stop):
        custody.verify(altered)


def test_public_integrity():
    note = core.load(core.HERE / "seal.json")
    assert custody.verify(note) == custody.public()
    assert set(note["receipt"]["payload"]["pieces"]) == custody.expected()
    for value in (
        "initial",
        "action",
        "mutation",
        "text",
        "nonce",
        "bad",
        "normal",
        "edge",
        "test",
        "addition",
    ):
        assert json.dumps(value) not in core.file(core.HERE / "seal.json").decode()


def test_transcript_detects_misleading_status():
    transcript = grading.Transcript()
    with pytest.raises(core.Stop):
        transcript.inspect(lambda *a: (0, dict(ok=[False, 0]), True), "example", 0, 0)
    with pytest.raises(core.Stop):
        transcript.inspect(lambda *a: (0, dict(ok=[0, 0]), False), "example", 0, 0)
    with pytest.raises(core.Stop):
        transcript.finish("fault")


@pytest.mark.parametrize("mode", packet.MODES)
def test_closure_rebuilt_from_labels(mode):
    case = sample()
    spec = case["steps"][0]
    log = grading.Transcript()
    expected = custody.expected_trace(case, 1, mode, False)
    state = {}

    def operation(lane, request):
        op, value = request.values()
        size = state.get(lane, 0)
        if op == "inspect":
            return 0, {"ok": [int(size > 0), size]}, True
        if mode == "previous":
            return 64, {"error": "missing"}, True
        if value == spec["bad"]:
            return 2, {"error": "invalid"}, True
        (field,) = [a for a in ("normal", "example", "edge", "test") if spec[a][0] == value]
        mutated = mode == "fault" and field in {"edge", "test"}
        state[lane] = size + 1
        return 0, {"ok": spec[field][2 if mutated else 1]}, False

    log.step(operation, case, 1, int(mode != "previous"), mode, 0)
    result = log.finish(mode)
    grading.expect(result, 1, mode)
    assert result["trace"] == expected == custody.expected_trace(case, 1, mode, True)
    if mode == "fault":
        spec["edge"][2] += 1
        assert expected != custody.expected_trace(case, 1, mode, True)


def test_salted_views_and_purpose():
    value = sample()
    original = next(e for role, n, e in custody.views(value, {}) if role == "proof")
    assert original["stamp"] != custody.blinded(value, "reader", {})["stamp"]
    assert (
        original["stamp"] != custody.blinded(value | {"nonce": "2" * 64}, "proof", {})["stamp"]
    )
    assert all(folder in {"tasks", "proof"} for folder, _, _ in custody.views(value, {}))
    assert len(custody.expected()) == len(set(custody.expected())) == 76
    assert not any(
        k in custody.expected()
        for k in ("reader/7.json", "tickets/7-1.json", "scripts/8-1.json")
    )
