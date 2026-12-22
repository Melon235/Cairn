"""Amplify ordinary file read races inside each test child process only."""

from pathlib import Path
from threading import BrokenBarrierError


def delay_reads(path, read_barrier):
    # Wait for the peer after reading a snapshot, never holding files open past their
    # regular lifetime. Serialized readers time out and proceed normally.
    previous = Path.open

    def slow_open(self, *a, **kw):
        stream = previous(self, *a, **kw)
        if self == path and stream.readable():
            original = stream.read

            def slow_read(*args, **kwargs):
                data = original(*args, **kwargs)
                try:
                    read_barrier.wait(timeout=1)
                except BrokenBarrierError:
                    pass
                return data

            stream.read = slow_read
        return stream

    Path.open = slow_open
