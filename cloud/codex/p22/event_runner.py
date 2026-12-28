"""Supplemental counts only, in the disposable test guest. Keep the original verdict."""

import json
import runpy
import unittest
from collections import Counter
from pathlib import Path


def main():
    spec = json.loads(Path("/spec").read_bytes())
    counts = [Counter() for _ in spec["labels"]]
    active = dict(zip(spec["labels"], counts, strict=True))
    original = unittest.TextTestRunner._makeResult

    def instrument(runner):
        result = original(runner)

        def attach(method):
            previous = getattr(result, method)

            def record(test, *args, **kwargs):
                if test.id() in active:
                    kind = method
                    if method == "addSubTest":
                        kind = "subError" if args[1] is not None else "subSuccess"
                    active[test.id()][kind] += 1
                return previous(test, *args, **kwargs)

            setattr(result, method, record)

        for name in (
            "startTest",
            "stopTest",
            "addSuccess",
            "addFailure",
            "addError",
            "addSkip",
            "addSubTest",
            "addExpectedFailure",
            "addUnexpectedSuccess",
        ):
            attach(name)
        return result

    unittest.TextTestRunner._makeResult = instrument
    try:
        # Run the unmodified upstream observer, including its installation, digest
        # and test checks. Add counters only after it has produced an observation.
        runpy.run_path("/original.py", run_name="__main__")
    finally:
        unittest.TextTestRunner._makeResult = original
    target = Path("/tmp/observation")
    verdict = json.loads(target.read_bytes())
    target.write_bytes(json.dumps(dict(verdict=verdict, counts=counts)).encode())


if __name__ == "__main__":
    main()
