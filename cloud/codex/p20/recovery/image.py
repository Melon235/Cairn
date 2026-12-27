"""Small deterministic Linux ramdisks. Only regular input files and explicit links."""

import gzip
import stat
from pathlib import PurePosixPath


class Archive:
    def __init__(self):
        self.members = {}
        for directory in (
            "proc",
            "sys",
            "dev",
            "tmp",
            "run",
            "root",
            "etc",
            "mnt",
            "sbin",
            "usr/bin",
            "usr/sbin",
        ):
            self.directory(directory)
        self.node("dev/console", stat.S_IFCHR | 0o600, b"", 5, 1)

    def node(self, name, mode, raw, major=0, minor=0):
        p = PurePosixPath(name)
        assert not p.is_absolute() and str(p) == name and ".." not in p.parts
        assert p.parts and all(32 <= ord(c) < 127 for c in name) and name not in self.members
        self.directory(str(p.parent))
        self.members[name] = (mode, raw, major, minor)

    def directory(self, name):
        if name == ".":
            return
        if name not in self.members:
            self.node(name, stat.S_IFDIR | (0o1777 if name == "tmp" else 0o755), b"")
        assert stat.S_ISDIR(self.members[name][0])

    def link(self, name, target):
        self.node(name, stat.S_IFLNK | 0o777, target.encode())

    def put(self, name, raw, *, execute=False):
        self.node(name, stat.S_IFREG | (0o755 if execute else 0o644), raw)

    def write(self, path):
        def pad(n):
            dest.write(b"\0" * (-dest.tell() % n))

        with path.open("xb") as dest:
            for i, (name, (mode, body, major, minor)) in enumerate(
                [*self.members.items(), ("TRAILER!!!", (0, b"", 0, 0))], 1
            ):
                fields = (
                    i,
                    mode,
                    0,
                    0,
                    2 if stat.S_ISDIR(mode) else 1,
                    1700000000,
                    len(body),
                    0,
                    0,
                    major,
                    minor,
                    len(name) + 1,
                    0,
                )
                dest.write(
                    ("070701" + "".join(f"{v:08x}" for v in fields) + name + "\0").encode(
                        "ascii"
                    )
                )
                pad(4)
                dest.write(body)
                pad(4)
            pad(512)


def skeleton(root):
    image = Archive()
    image.put("bin/busybox", (root / "bin/busybox.static").read_bytes(), execute=True)
    image.link("bin/sh", "busybox")
    module = root / "lib/modules/6.18.71-0-virt/kernel/drivers/block/virtio_blk.ko.gz"
    image.put("virtio.ko", gzip.decompress(module.read_bytes()))
    image.put(
        "etc/passwd",
        b"root:x:0:0:root:/root:/bin/sh\npostgres:x:70:70::/tmp:/bin/sh\nworker:x:1000:1000::/home/worker:/bin/sh\n",
    )
    image.put("etc/group", b"root:x:0:\npostgres:x:70:\nworker:x:1000:\n")
    image.put("etc/hosts", b"127.0.0.1 localhost\n")
    return image
