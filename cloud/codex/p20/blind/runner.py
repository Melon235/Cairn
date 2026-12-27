"""Run Django's own test command on an installation, recording exact unittest outcomes."""

import hashlib
import json
import runpy
import sys
import unittest
from collections import defaultdict
from pathlib import Path


def observe(names):
    events = defaultdict(list)
    children = defaultdict(list)
    original = unittest.TextTestRunner._makeResult
    starts = []

    def wrap(runner):
        result = original(runner)

        def attach(method, event):
            handler = getattr(result, method)

            def record(test, *args, **kwargs):
                identity = test.id()
                value = event
                if method == "startTest":
                    starts.append(identity)
                else:
                    if method == "addError" and issubclass(args[0][0], ImportError):
                        value = "DEPENDENCY"
                    events[identity].append(value)
                return handler(test, *args, **kwargs)

            setattr(result, method, record)

        for method, code in (
            ("startTest", None),
            ("addSuccess", "PASS"),
            ("addFailure", "FAIL"),
            ("addError", "ERROR"),
            ("addSkip", "SKIP"),
            ("addExpectedFailure", "UNEXPECTED"),
            ("addUnexpectedSuccess", "UNEXPECTED"),
        ):
            attach(method, code)
        # A failed unittest subTest normally produces no outcome for its parent.
        # Count the selected method once. Do not turn an absent method into a failure.
        previous = result.addSubTest

        def subtest(parent, child, err):
            if err is not None:
                kind = "FAIL" if issubclass(err[0], parent.failureException) else "ERROR"
                if issubclass(err[0], ImportError):
                    kind = "DEPENDENCY"
                children[parent.id()].append(kind)
            return previous(parent, child, err)

        result.addSubTest = subtest
        return result

    unittest.TextTestRunner._makeResult = wrap
    directory = Path("/tmp/tests")
    script = str(directory / "runtests.py")
    old_path, old_args = sys.path[:], sys.argv
    sys.path.insert(0, str(directory))
    sys.argv = [script, "--parallel=1", "--verbosity=0", "--noinput", *names]
    status = 0
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as exc:
        status = int(exc.code or 0)
    finally:
        unittest.TextTestRunner._makeResult = original
        sys.path[:], sys.argv = old_path, old_args

    def outcome(name):
        if name not in starts or (name not in events and name not in children):
            return "MISSING"
        if starts.count(name) != 1 or (name in children and name in events):
            return "DUPLICATE"
        if name in children:
            return next(
                code for code in ("DEPENDENCY", "ERROR", "FAIL") if code in children[name]
            )
        if len(events[name]) != 1:
            return "DUPLICATE"
        return events[name][0]

    extra = len((set(starts) | set(events) | set(children)) - set(names))
    return dict(events=[outcome(n) for n in names], extra=extra, exit=status)


def main():
    import django

    spec = json.loads(Path("/spec").read_bytes())
    root = Path(django.__file__).resolve().parents[1]
    assert root == (Path(sys.prefix) / "lib/python3.11/site-packages").resolve()
    target = (root / spec["target"]).resolve()
    assert target.is_relative_to(root / "django")
    assert hashlib.sha256(target.read_bytes()).hexdigest() == spec["sha"]
    verdict = observe(spec["labels"])
    assert Path(django.__file__).resolve().is_relative_to(root)
    with Path("/tmp/observation").open("xb") as dest:
        dest.write(json.dumps(verdict).encode())


if __name__ == "__main__":
    main()
