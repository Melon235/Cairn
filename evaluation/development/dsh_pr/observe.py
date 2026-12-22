"""Collect test IDs and outcomes without retaining tracebacks or submitted stdout."""

import json
import runpy
import sys
import unittest

sys.path[:0] = ["/work/tests", "/work", "/opt/deps"]
from django.test.runner import DiscoverRunner  # noqa: E402

events = {}


class Observe(unittest.TextTestResult):
    def addSuccess(self, test):
        events[test.id()] = "pass"
        super().addSuccess(test)

    def addFailure(self, test, err):
        events[test.id()] = "fail:" + err[0].__name__
        super().addFailure(test, err)

    def addError(self, test, err):
        events[test.id()] = "error:" + err[0].__name__
        super().addError(test, err)

    def addSkip(self, test, reason):
        events[test.id()] = "skip"
        super().addSkip(test, reason)

    def addSubTest(self, test, subtest, err):
        if err:
            passed = isinstance(err[1], test.failureException)
            events[test.id()] = ("fail:" if passed else "error:") + err[0].__name__
        super().addSubTest(test, subtest, err)

    def addExpectedFailure(self, test, err):
        events[test.id()] = "expected"
        super().addExpectedFailure(test, err)

    def addUnexpectedSuccess(self, test):
        events[test.id()] = "unexpected"
        super().addUnexpectedSuccess(test)


DiscoverRunner.get_resultclass = lambda _self: Observe
try:
    runpy.run_path("/work/tests/runtests.py", run_name="__main__")
finally:
    print("@@observed@@" + json.dumps(events, sort_keys=True))
