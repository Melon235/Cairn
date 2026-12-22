"""Regression tests for recounting offline evidence. No host or network calls."""

import json

import pytest

from evaluation.development.flash import audit


def test_recount_requires_all_distinct_deadline_trials():
    timing = audit.read("timings.json")
    assert audit.timing(timing)["pairs"] == 100
    timing["deadlines"][0] = timing["deadlines"][1]
    with pytest.raises(AssertionError):
        audit.timing(timing)


def test_current_batch_is_checked_against_the_frozen_gate():
    current = audit.read("calibration.json")
    decisions = [r for r in current if r["observed"] == "VERIFIED"]
    for row in decisions[:3]:
        row["observed"] = "UNKNOWN"
        row["evidence"] = []
    assert audit.calibration(current)["transport_fixed"] == 27
    decisions[3]["observed"] = "UNKNOWN"
    with pytest.raises(AssertionError):
        audit.calibration(current)
    decisions[3]["observed"] = "CONTRADICTED"
    with pytest.raises(AssertionError):
        audit.calibration(current)


def test_rehearsals_need_every_arm_in_order():
    rows = audit.read("loopback.json")
    assert audit.loopback(rows) == {"scripted_sessions": 72, "scripted_requests": 240}
    with pytest.raises(ValueError):
        audit.loopback(rows[:-1])
    for altered in [
        [rows[1], rows[0], *rows[2:]],
        [rows[0], rows[0], *rows[2:]],
        [{**rows[0], "sent": rows[0]["sent"] + 1}, *rows[1:]],
        [{**rows[0], "entry": False}, *rows[1:]],
    ]:
        with pytest.raises(AssertionError):
            audit.loopback(altered)


def test_recount_does_not_replace_missing_events_with_the_archive(tmp_path):
    """Render archived events in synthetic TAP/pytest wrappers for a parser round-trip."""
    host = tmp_path / "host"
    facts = tmp_path / "facts"
    tap = "# pass {}\n# fail 0\n# skipped 0\n# cancelled 0\n# todo 0"
    lines = [tap.format(156), tap.format(3)]
    for n in (412, 166, 5, 3, 54, 33, 2, 1, 6, 36):
        lines.append(f"{n} passed in 1s")
    lines.append(json.dumps(dict(TN=415, TP=5, legacy=12, current=94)))
    cases = [
        dict(rev=r["rev"], **{k: v for k, v in r.items() if k != "rev"})
        for r in audit.read("acceptance.json")
    ]
    lines.append(json.dumps(cases, indent=2))
    for gate, rows in audit.read("checks.json").items():
        lines.extend("# " + json.dumps(dict(gate=gate, **row)) for row in rows)
    for name in ("delivery", "calibration", "loopback"):
        lines.extend(".." + json.dumps(r) for r in audit.read(name + ".json"))
    timing = audit.read("timings.json")
    lines.extend(json.dumps(r) for r in timing["deadlines"] + timing["first_step"])
    report = audit.verify()
    lines.append(
        json.dumps(
            dict(
                pairs=100,
                warmups=10,
                median=report["timing"]["median_ms"],
                p95=report["timing"]["p95_ms"],
            )
        )
    )
    lines.append(json.dumps(audit.read("ablation.json")))
    log = "\n".join(lines)
    facts.write_text("155 passed in 1s\n")
    host.write_text(log)
    result = audit.recount(host, facts)
    assert all(result[key] == expected for key, expected in report.items())
    for broken in [
        log.replace("# fail 0", "# fail 1", 1),
        log.replace("36 passed in", "36 passed, 1 skipped in", 1),
        log.replace('"script":', '"unrecognized":', 1),
        "\n".join(lines[:-1]),
        log + "\n" + lines[-1],
    ]:
        host.write_text(broken)
        with pytest.raises((AssertionError, ValueError)):
            audit.recount(host, facts)
