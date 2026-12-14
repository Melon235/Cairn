"""Executable checks for the first change."""

import tempfile
import unittest
from pathlib import Path

from ledger import import_batch


class Ledger(unittest.TestCase):
    def test_duplicate_id_is_stable_across_connections(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "ledger.sqlite"
            row = import_batch(db, "January", b"data")
            self.assertEqual(row, import_batch(db, "January", b"data"))
            self.assertNotEqual(row, import_batch(db, "February", b"data"))

    def test_changed_payload_cannot_overwrite_the_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "ledger.sqlite"
            row = import_batch(db, "January", b"before")
            with self.assertRaises(ValueError):
                import_batch(db, "January", b"after")
            self.assertEqual(row, import_batch(db, "January", b"before"))


if __name__ == "__main__":
    unittest.main()
