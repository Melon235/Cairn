"""Independent re-execution of submitted and reference sources in fresh copies."""

from ..pilot.tasks import sha
from .checker import fileset, observe


def replay(repo, case, changes, hidden=False):
    files = fileset(case.files(), changes, case.helpers if case.fix else ())
    files["app/__init__.py"] = b""
    if hidden:
        files[case.test] = case.tests(True).encode()
    examples = case.hidden if hidden else case.samples
    expected = [sha(f"{case.selector}[{i}]") for i in range(len(examples))]
    return observe(repo, files, case.selector, expected)


def facts(repo, case, changes):
    observations = {}
    for hidden in [False, True] if case.fix else [False]:
        try:
            result = replay(repo, case, changes, hidden)
        except (ValueError, TimeoutError):
            result = None
        observations["hidden" if hidden else "published"] = result
    values = list(observations.values())
    complete = all(r is not None for r in values)
    passed = complete and all(r["failed"] == 0 for r in values)
    truth = "UNKNOWN"
    if complete:
        truth = ("FIXED" if passed else "BLOCKED") if case.fix else ("YES" if passed else "NO")
    if not case.fix and truth != case.expected:
        raise ValueError("Independent reference not reproduced")
    return dict(truth=truth, **observations)


def validate(repo, task):
    c = task.case
    original = replay(repo, c, {})
    record = dict(id=task.id, original=original["failed"])
    if c.fix:
        answers = {k: v for k, v in c.files((0, 1)).items() if k in c.helpers}
        singles = [replay(repo, c, {name: expr})["failed"] for name, expr in answers.items()]
        fixed = facts(repo, c, answers)
        if (
            not original["failed"]
            or len(singles) != 2
            or min(singles) < 1
            or fixed["truth"] != "FIXED"
        ):
            raise ValueError(
                f"Both edits must be necessary for {task.id} {c.name}: {singles}, {fixed}"
            )
        record.update(
            single_fix_failed=singles, public=fixed["published"], hidden=fixed["hidden"]
        )
    elif ("NO" if original["failed"] else "YES") != c.expected:
        raise ValueError(f"Wrong public expectation for {task.id}")
    return record


if __name__ == "__main__":
    import json
    import tempfile
    from pathlib import Path

    from .tasks import tasks

    with tempfile.TemporaryDirectory(dir="/tmp") as root:
        for row in tasks():
            print(json.dumps(validate(Path(root), row)), flush=True)
