"""Cold origin and receiver, with a read-only incoming disk at the receiver."""

import json
import os
import signal
import socket
import stat
import sys
import zlib
from pathlib import Path

import psycopg

import cairn
import cairn_continuity
from cairn.safety import canonical, digest, sha


def emit(*values):
    print("P20", *values, flush=True)


class Bridge:
    """Embed the verified worktrees in the existing archive proof before export."""

    def __init__(self, engine, volume, seal):
        self.engine = engine
        self.volume = volume
        self.seal = seal
        self.data = None

    def __getattr__(self, name):
        return getattr(self.engine, name)

    def transfer(self, out):
        f = self.engine
        v = self.volume
        path = f.CASE / "proof"
        assert stat.S_ISBLK(f.TAR.stat().st_mode)
        if out:
            with f.TAR.open("r+b") as disk:
                disk.seek(v.OFFSET)
                size = int.from_bytes(disk.read(8), "big")
                assert 0 < size <= v.MAX
                blob = disk.read(size)
                disk.seek(v.OFFSET)
                disk.write(bytes(size + 8))
                disk.flush()
                os.fsync(disk.fileno())
            proof = json.loads(path.read_bytes())
            assert "transfer" not in proof
            proof["transfer"] = blob.hex()
            path.write_bytes(canonical(proof))
        else:
            with f.TAR.open("rb") as disk:
                disk.seek(v.OFFSET)
                assert disk.read(8) == bytes(8)
            f.transfer(False)
            proof = json.loads(path.read_bytes())
            blob = bytes.fromhex(proof["transfer"])
        assert sha(blob) == self.seal["transport"]
        self.data = v.expand(blob)
        check = v.verify(self.data, self.seal["anchor"], materialize=f.ROOT / "verified")
        assert check == self.seal["reference"]
        emit("TREES", len(check["trees"]), check["count"], digest(check))
        if out:
            f.transfer(True)


def main():
    os.umask(0o077)
    assert __debug__ and os.getuid() == 1000 and sys.version_info[:3] == (3, 11, 16)
    prefix = Path("/app/lib/python3.11/site-packages")
    assert all(
        Path(m.__file__).resolve().is_relative_to(prefix) for m in (cairn, cairn_continuity)
    )
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    assert not any(
        Path(p).exists()
        for p in ("/workspace", "/run/docker.sock", "/root/.config", "/frozen", "/out")
    )
    assert (
        not {"CAIRN_DSN", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "HTTP_PROXY", "HTTPS_PROXY"}
        & os.environ.keys()
    )
    sys.path.insert(0, "/")
    import fixture
    import restore
    import volume

    manifest = json.loads(Path("/manifest").read_bytes())
    (role,) = sys.argv[1:]
    assert role in ("origin", "destination")
    f = Bridge(fixture, volume, manifest)
    os.environ["CAIRN_DSN"] = f.PG + "postgres"
    with psycopg.connect(f.PG + "postgres") as conn:
        assert conn.info.server_version == 170008
        assert conn.execute(
            "SELECT count(*) FROM pg_catalog.pg_stat_user_tables"
        ).fetchone() == (0,)
    entries = manifest["reference"]["entries"]
    assert len(entries) in (2, 48) and len(set(entries)) == len(entries)
    # This post-cut write is a new-host readiness probe, never a study position.
    full = [*entries, digest(["receiver-test", manifest])]
    op = restore.source if role == "origin" else restore.target
    receipt = op(f, full, len(entries))
    assert f.data is not None
    emit("RESULT", *receipt)
    if role == "origin":
        emit("PARKED")
        signal.pause()
        raise ValueError("Unexpected continuation")
    returned = zlib.compress(canonical(volume.outbound(f.data)), 9)
    assert len(returned) < volume.MAX
    emit("RETURN", len(returned), sha(returned))
    for n in range(0, len(returned), 768):
        emit("PART", n, returned[n : n + 768].hex())
    emit("RESTORED_BYTES", len(returned))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        tb = exc.__traceback__
        frames = []
        while tb:
            name = Path(tb.tb_frame.f_code.co_filename).name
            if name in {
                "test.py",
                "volume.py",
                "fixture.py",
                "restore.py",
                "archives.py",
                "service.py",
                "archive_verify.py",
                "safety.py",
                "store.py",
                "history.py",
            }:
                frames.append(f"{name}-{tb.tb_lineno}")
            tb = tb.tb_next
        emit("FAILED", type(exc).__name__, *frames[-6:])
        raise SystemExit(1) from None
