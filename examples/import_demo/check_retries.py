"""Executable checks for the second change."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from ledger import import_batch
from retries import retry_once


class Retries(unittest.TestCase):
    def test_timeout_after_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "retry.sqlite"
            ids = []

            def send(key, payload):
                row = import_batch(db, key, payload)
                ids.append((key, row))
                if len(ids) == 1:
                    raise TimeoutError("Response was lost after commit")
                return row

            result = retry_once(send, "January", b"bytes")
            self.assertEqual(ids, [("January", result), ("January", result)])
            with closing(sqlite3.connect(db)) as connection:
                rows = connection.execute("SELECT batch_id,payload FROM imports").fetchall()
            self.assertEqual(rows, [("January", b"bytes")])

    def test_timeout_retry_is_bounded(self):
        attempts = []

        def unavailable(key, payload):
            attempts.append(key)
            raise TimeoutError

        with self.assertRaises(TimeoutError):
            retry_once(unavailable, "January", b"data")
        self.assertEqual(attempts, ["January", "January"])


if __name__ == "__main__":
    unittest.main()
