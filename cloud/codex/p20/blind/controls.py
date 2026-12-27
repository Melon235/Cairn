"""An authored control package, distinct from the public issues and their answers."""

import tempfile
from pathlib import Path

from cloud.codex.p20.selection import require

from .acquire import BASE, WHEELS, check_wheels, checksum
from .oracle import evaluate
from .results import WHEEL_SHA

FIX = """diff --git a/django/core.py b/django/core.py
--- a/django/core.py
+++ b/django/core.py
@@ -1 +1 @@
-VALUE = 0
+VALUE = 1
"""
CHECK = """diff --git a/tests/probe.py b/tests/probe.py
--- a/tests/probe.py
+++ b/tests/probe.py
@@ -2,2 +2,7 @@
 class Probe(unittest.TestCase):
     def test_control(self): self.assertTrue(True)
+    def test_defect(self): self.assertEqual(VALUE,1)
+    def test_skipped(self): self.skipTest("fixture")
+    def test_nested(self):
+        for n in (1,2,3):
+            with self.subTest(n=n): self.assertTrue(VALUE or n==1)
"""
FILES = {
    "setup.py": "from setuptools import setup\nsetup(name='Django',version='4.0.0',packages=['django'])\n",
    "django/__init__.py": "",
    "django/core.py": "VALUE = 0\n",
    "tests/probe.py": "import unittest; from django.core import VALUE\nclass Probe(unittest.TestCase):\n    def test_control(self): self.assertTrue(True)\n",
    "tests/runtests.py": """import sys
import unittest

suite = unittest.defaultTestLoader.loadTestsFromNames(sys.argv[4:])
result = unittest.TextTestRunner().run(suite)
sys.exit(not result.wasSuccessful())
""",
}


def smoke():
    require(checksum(WHEELS) == WHEEL_SHA, "Wrong lock")
    check_wheels(BASE)
    require(
        {p.name for p in BASE.iterdir()} == {"wheels", "reader-wheel"}, "Unexpected material"
    )
    sample = dict(
        target="django/core.py",
        solution=FIX,
        checks=CHECK,
        failed=["test_defect (probe.Probe)", "test_nested (probe.Probe)"],
        controls=["test_control (probe.Probe)", "test_skipped (probe.Probe)"],
    )
    for fixed in (False, True):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, text in FILES.items():
                dest = root / "source" / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(text)
            result = evaluate(root, sample, fixed)
            require(result["phase"] == "RAN", "Worker stopped")
            require(
                result["events"] == ["PASS" if fixed else "FAIL"] * 2 + ["PASS", "SKIP"]
                and not result["extra"]
                and result["exit"] == int(not fixed),
                "Unexpected smoke outcome",
            )
            print("CONTROL", fixed, *result["events"], flush=True)
    print("CLEAN")
