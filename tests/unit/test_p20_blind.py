"""Negative controls for a sealed, file-level retrieval benchmark and its upstream oracle."""

import json
from copy import deepcopy

import pytest

from cloud.codex.p20.blind import judge, oracle, packet, results, run
from cloud.codex.p20.selection import candidates, digest, select


def issue():
    return [
        "django__example",
        "diff --git a/django/core/x.py b/django/core/x.py\n",
        "diff --git a/tests/t.py b/tests/t.py\n",
        '["test_x (a.b.C)"]',
        '["test_x (a.b.D)","test_f (a.f.C)","test_z (a.b.Z)"]',
        "4.2",
        "a" * 40,
        "Which module parses parameters?",
    ]


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        (1, "diff --git a/django/core/x.py b/django/core/x.py\nnew file mode 100644\n"),
        (2, "diff --git a/tests/t.py b/django/x.py\n"),
        (3, "[]"),
        (4, "[]"),
        (3, '["unrecognized"]'),
        (7, "authentication regression"),
        (7, "中" * 8001),
    ],
)
def test_excluded(field, replacement):
    row = issue()
    (found,) = candidates([row])
    assert len(found["controls"]) == 2 and found["target"] == "django/core/x.py"
    row[field] = replacement
    assert not list(candidates([row]))


def test_wrong_identity():
    with pytest.raises(ValueError, match="selection"):
        select([issue()] * 24)


@pytest.mark.parametrize(
    "name", ["/etc/a", "../a", "x/../a", "a//b", ".git/a", "./x", "a\\b", "a\nb"]
)
def test_unsafe_path(name):
    with pytest.raises(ValueError):
        packet.relative(name)


def sample():
    tree = {"django/core/y.py": b"pass\n", "django/core/x.py": b"x=1\n"}
    prompt = dict(ordinal=1, task="Find x", group="core", tree=packet.inventory(tree))
    candidates = [[digest(x.encode()), 100] for x in tree]
    data = dict(
        input=digest(packet.encode(prompt)),
        arrivals=2,
        route="MATCH",
        status="OK",
        guided=dict(view="d" * 64, size=240, candidates=candidates),
        handoff=dict(view="c" * 64, size=150, candidates=candidates[1:]),
    )
    return tree, prompt, data


def test_input_boundary(tmp_path):
    root = tmp_path / "case"
    tree, record, _ = sample()
    packet.dump(root, record, tree)
    assert packet.check(root) == (record, tree)
    (root / "code" / "tests").mkdir()
    (root / "code" / "tests" / "extra.py").write_text("")
    with pytest.raises(ValueError, match="scope"):
        packet.check(root)


def test_packet_substitution(tmp_path):
    tree, record, _ = sample()
    root = tmp_path / "case"
    packet.dump(root, record, tree)
    p = root / "code" / next(iter(tree))
    p.chmod(0o600)
    p.write_bytes(b"y=2\n")
    with pytest.raises(ValueError, match="historical"):
        packet.check(root)


def test_no_replace(tmp_path):
    p = tmp_path / "stored"
    packet.save(p, b"a")
    with pytest.raises(FileExistsError):
        packet.save(p, b"b")
    assert results.sealed(p) == b"a"
    p.chmod(0o600)
    with pytest.raises(ValueError, match="Unsealed"):
        results.sealed(p)


def test_missing_receipt(tmp_path):
    for n in range(1, 25):
        packet.save(tmp_path / f"{n:02}.json", b"a")
    with pytest.raises(ValueError):
        results.inventory(tmp_path)
    packet.save(tmp_path / "complete", b"f" * 64)
    assert results.inventory(tmp_path) == "f" * 64
    (tmp_path / "03.json").unlink()
    with pytest.raises(ValueError):
        results.inventory(tmp_path)


@pytest.mark.parametrize(
    "field", ["ordinal", "reader", "harness", "previous", "data", "duplicate"]
)
def test_chain(field):
    tree, record, data = sample()
    row = dict(ordinal=1, reader=run.READER, harness="a" * 64, previous="b" * 64, data=data)
    raw = packet.encode(row)
    args = (1, row["harness"], row["previous"], record, tree)
    assert results.chain(raw, *args) == (data, digest(raw))
    changed = deepcopy(row)
    if field == "data":
        changed[field]["input"] = "0" * 64
    elif field == "duplicate":
        raw = b'{"ordinal":1,' + raw[1:]
    else:
        changed[field] = 0
    if field != "duplicate":
        raw = packet.encode(changed)
    with pytest.raises(ValueError):
        results.chain(raw, *args)


@pytest.mark.parametrize(
    "attack", ["extra", "wrong", "oversize", "duplicate", "missing", "address", "count"]
)
def test_projection(attack):
    tree, record, data = sample()
    view = data["handoff"]
    if attack == "extra":
        data["target"] = "ignored"
    elif attack == "wrong":
        view["candidates"][0][0] = "a" * 64
    elif attack == "oversize":
        view["size"] = 3673
    elif attack == "duplicate":
        view["size"] = 900
        view["candidates"] *= 2
    elif attack == "missing":
        del data["guided"]
    elif attack == "address":
        data["route"] = "CONTINUATION"
    else:
        data["arrivals"] = 1
    with pytest.raises(ValueError):
        run.review(data, record, tree)


def test_full_denominator():
    tree, _, data = sample()
    (case,) = candidates([issue()])

    def line():
        return results.score(results.Observation(1, case, data, len(tree), "b" * 64))

    rows = [line()]
    assert rows[0]["guided_rank"] == 2 and rows[0]["handoff_rank"] == 1
    assert rows[0]["guided_other"] == 100 and rows[0]["handoff_other"] == 0
    data["status"] = "CLIENT"
    rows.append(line())
    assert rows[1]["handoff_rank"] == 0
    data["status"] = "OK"
    data["guided"]["candidates"].pop()
    data["handoff"]["candidates"].clear()
    rows.append(line())
    assert results.counts(rows, "guided") == {
        "first": 0,
        "five": 1,
        "any": 1,
        "miss": 1,
        "empty": 0,
        "failed": 1,
        "other": 200,
        "bytes": 480,
    }
    assert results.counts(rows, "handoff")["empty"] == 1


def test_no_replacement_labels():
    (case,) = candidates([issue()])
    assert oracle.label("test_a (a.X.test_a)") == oracle.label("test_a (a.X)") == "a.X.test_a"
    case["controls"][0] = case["failed"][0]
    with pytest.raises(ValueError, match="Repeated"):
        oracle.labels(case)


def pair():
    (case,) = candidates([issue()])
    data = {
        k: dict(
            tests="b" * 64,
            wheel=w * 64,
            phase="RAN",
            events=[e, "PASS", "PASS"],
            extra=0,
            exit=int(e != "PASS"),
        )
        for k, w, e in [("old", "c", "FAIL"), ("fixed", "d", "PASS")]
    }
    return case, data


@pytest.mark.parametrize(
    ("side", "i", "event", "outcome"),
    [
        ("old", 0, "FAIL", "VERIFIED"),
        ("old", 0, "ERROR", "VERIFIED"),
        ("old", 0, "PASS", "NO_REPRODUCTION"),
        ("fixed", 0, "FAIL", "FIX_FAILED"),
        ("old", 1, "FAIL", "CONTROL"),
        ("fixed", 2, "ERROR", "CONTROL"),
        ("old", 1, "SKIP", "INCOMPLETE"),
        ("old", 0, "MISSING", "INCOMPLETE"),
        ("old", 0, "DUPLICATE", "INCOMPLETE"),
        ("fixed", 2, "UNEXPECTED", "INCOMPLETE"),
        ("old", 0, "DEPENDENCY", "INCOMPLETE"),
    ],
)
def test_control(side, i, event, outcome):
    case, results = pair()
    results[side]["events"][i] = event
    assert judge.verify(results, case) == outcome


@pytest.mark.parametrize("key", ["wheel", "tests", "events", "extra", "exit", "unknown"])
def test_judge_rejects_bad_evidence(key):
    case, results = pair()
    results["old"][key] = {
        "wheel": results["fixed"]["wheel"],
        "tests": "c" * 64,
        "events": ["FAIL"],
        "extra": True,
        "exit": -1,
        "unknown": "private",
    }[key]
    with pytest.raises(ValueError):
        judge.verify(results, case)


def test_failed_install():
    case, sides = pair()
    sides["old"] = {"phase": "BUILD"}
    assert judge.verify(sides, case) == "INFRA"
    assert (
        b"django"
        not in json.dumps(
            judge.summary(results.Observation(1, case, {}, 1, "0" * 64), sides)
        ).encode()
    )


def test_public_dual_install_rejection(tmp_path):
    from cloud.codex.p20 import blind_report as report

    data = []
    for i in range(1, 25):
        case, expected = pair()
        if i <= 5:
            case["failed"].append("test_more (a.b.C)")
            expected["old"]["events"].insert(0, "ERROR")
            expected["fixed"]["events"].insert(0, "PASS")
        data.append(judge.summary(results.Observation(i, case, {}, 1, "0" * 64), expected))
    p = tmp_path / "checks.csv"
    p.write_bytes(results.export(data))
    assert len(report.checks(p)) == 24
    for key, value in [
        ("outcome", "INFRA"),
        ("old_control_pass", 1),
        ("fixed_fail", 1),
        ("old_extra", 1),
        ("old_pass", 1),
        ("old_error", 0),
        ("defects", 1),
    ]:
        changed = deepcopy(data)
        changed[0][key] = value
        p.write_bytes(results.export(changed))
        with pytest.raises(ValueError):
            report.checks(p)


def test_public_visibility_rejection(tmp_path):
    from cloud.codex.p20 import blind_report as report

    rows = []
    versions = ["4.0"] * 6 + ["4.1"] * 5 + ["4.2"] * 4 + ["5.0"] * 9
    for i, v in enumerate(versions):
        (case,) = candidates([issue()])
        case.update(
            group=report.MODULES[i // 4],
            version=v,
            text="Check demo.py" if i < 10 else "Check demo",
        )
        row = results.score(
            results.Observation(
                i + 1, case, sample()[2], 43 if i == 23 else 41, digest(str(i).encode())
            )
        )
        rows.append(row)
    out = tmp_path / "rank.csv"
    out.write_bytes(results.export(rows))
    assert len(report.ranks(out)) == 24
    for key, value in [
        ("files", 25),
        ("n", 2),
        ("arrivals", 1),
        ("route", "ABSENT"),
        ("seal", rows[-1]["seal"]),
        ("handoff_bytes", 3673),
        ("handoff_count", 0),
        ("guided_other", 0),
        ("guided_rank", 20),
        ("module", "forms"),
    ]:
        changed = deepcopy(rows)
        changed[0][key] = value
        out.write_bytes(results.export(changed))
        with pytest.raises(ValueError):
            report.ranks(out)


@pytest.mark.parametrize(
    ("failure", "kind"),
    [
        (None, "PASS"),
        (AssertionError, "FAIL"),
        (RuntimeError, "ERROR"),
        (ImportError, "DEPENDENCY"),
    ],
)
def test_parent_observation(monkeypatch, failure, kind):
    import io
    import sys
    import unittest

    from cloud.codex.p20.blind import runner

    class Example(unittest.TestCase):
        def test_label(self):
            for i in range(3):
                with self.subTest(i=i):
                    if i and failure:
                        raise failure

    case = Example("test_label")

    def pretend(*args, **kwargs):
        out = unittest.TextTestRunner(stream=io.StringIO()).run(unittest.TestSuite([case]))
        raise SystemExit(int(not out.wasSuccessful()))

    before = (sys.argv, sys.path[:], unittest.TextTestRunner._makeResult)
    monkeypatch.setattr(runner.runpy, "run_path", pretend)
    value = runner.observe([case.id(), "other.test_never"])
    assert value == dict(events=[kind, "MISSING"], extra=0, exit=int(bool(failure)))
    assert before == (sys.argv, sys.path, unittest.TextTestRunner._makeResult)


def test_saved_and_fresh_order_match():
    case, sides = pair()
    observation = results.Observation(1, case, {}, 1, "0" * 64)
    loaded = json.loads(packet.encode(sides))
    assert list(loaded) != list(sides)
    assert results.export([judge.summary(observation, sides)]) == results.export(
        [judge.summary(observation, loaded)]
    )


def test_published_evidence_keeps_incomplete_reproduction(tmp_path):
    from cloud.codex.p20 import blind_report

    runs = blind_report.checks(blind_report.ROOT / "checks.csv")
    partial = [r for r in runs if r["outcome"] == "NO_REPRODUCTION"]
    assert [r["n"] for r in partial] == ["21"]
    assert partial[0]["old_pass"] == "1" and partial[0]["old_fail"] == "1"
    observations = blind_report.ranks(blind_report.ROOT / "rank.csv")
    assert blind_report.summary(observations)["handoff"]["first"] == 14
    forged = deepcopy(runs)
    forged[20]["outcome"] = "VERIFIED"
    path = tmp_path / "checks.csv"
    path.write_bytes(results.export(forged))
    with pytest.raises(ValueError, match="paired"):
        blind_report.checks(path)
