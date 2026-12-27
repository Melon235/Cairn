"""An unprivileged, disconnected QEMU machine with one private raw block disk."""

import os
import re
import secrets
import select
import subprocess
import time

TOKEN = r"(?:0|[1-9][0-9]{0,5})\.[0-9a-f]{64}"
ZERO = "0." + "0" * 64


def require(ok, why):
    if not ok:
        raise ValueError(why)


def create(path, megabytes=1):
    require(megabytes in {1, 64}, "Wrong disk capacity")
    with path.open("xb") as f:
        f.truncate(megabytes * 1024 * 1024)
        os.fchmod(f.fileno(), 0o600)
        os.fsync(f.fileno())
    return path


def launch(root, ramdisk, disk, role):
    require(
        role in {"owner", "standby", "witness", "origin", "destination"}, "Unrecognized VM role"
    )
    small = role not in {"origin", "destination"}
    readonly = role == "destination"
    for path in (root, ramdisk, disk):
        require(
            path.resolve() == path
            and path.stat().st_uid == os.getuid()
            and not path.stat().st_mode & 0o077,
            "Non-private input",
        )
    require(
        disk.is_file() and disk.stat().st_nlink == 1 and ramdisk.is_file(), "Unexpected disk"
    )
    cmd = [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--unshare-user",
        "--disable-userns",
        "--new-session",
        "--die-with-parent",
        "--cap-drop",
        "ALL",
    ]
    for directory in ("usr", "lib", "boot"):
        require((root / directory).resolve() == root / directory, "Unverified component")
        cmd.extend(["--ro-bind", root / directory, "/" + directory])
    cmd.extend(
        [
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
            "--chdir",
            "/tmp",
            "--ro-bind",
            ramdisk,
            "/initial",
            "--ro-bind" if readonly else "--bind",
            disk,
            "/disk",
            "--remount-ro",
            "/",
            "--clearenv",
            "--setenv",
            "HOME",
            "/tmp",
            "--setenv",
            "LANG",
            "C",
            "--",
            "/usr/bin/qemu-system-x86_64",
            "-machine",
            "pc,accel=tcg",
            "-cpu",
            "max",
            "-m",
            "192" if small else "1536",
            "-smp",
            "1",
            "-nodefaults",
            "-no-reboot",
            "-serial",
            "stdio",
            "-monitor",
            "none",
            "-display",
            "none",
            "-nic",
            "none",
            "-kernel",
            "/boot/vmlinuz-virt",
            "-initrd",
            "/initial",
            "-append",
            "console=ttyS0 panic=1 quiet random.trust_cpu=on p20=" + role,
            "-drive",
            "file=/disk,format=raw,if=virtio,cache=writethrough"
            + (",readonly=on" if readonly else ""),
        ]
    )
    return subprocess.Popen(
        cmd,
        env={},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
        close_fds=True,
    )


class Guest:
    def __init__(self, root, init, disk, role):
        self.role = role
        self.disk = disk
        self.process = launch(root, init, disk, role)
        self.buffer = b""
        self.pending = None
        try:
            kind, version, self.boot = self.read(220)
            require(
                kind == "READY"
                and version == "6.18.71-0-virt"
                and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", self.boot),
                "Unexpected kernel",
            )
        except BaseException:
            self.crash()
            raise

    def read(self, seconds=60):
        end = time.monotonic() + seconds
        total = 0
        while True:
            if b"\n" in self.buffer:
                raw, _, self.buffer = self.buffer.partition(b"\n")
                if not raw.startswith(b"P20 "):
                    continue
                result = raw[4:].strip().decode("ascii").split(" ")
                require(all(re.fullmatch("[A-Za-z0-9._-]+", s) for s in result), "Bad frame")
                return result
            left = end - time.monotonic()
            channel = self.process.stdout
            require(left > 0 and select.select([channel], [], [], left)[0], "Guest deadline")
            chunk = os.read(channel.fileno(), 4096)
            total += len(chunk)
            require(chunk and total < 65536, "Guest stopped")
            self.buffer += chunk

    def send(self, *fields):
        raw = (" ".join(map(str, fields)) + "\n").encode("ascii")
        require(re.fullmatch(rb"[A-Za-z0-9._ -]{1,479}\n", raw), "Bad request")
        require(self.process.stdin.write(raw) == len(raw), "Short write")

    def stop(self, *, natural=False):
        try:
            if not natural:
                self.send("END")
                require(self.read(90) == ["COMPLETE"], "Incomplete shutdown")
            self.process.communicate(timeout=45)
            require(self.process.returncode == 0, "Guest exit")
        finally:
            self.crash()

    def crash(self):
        if self.process.poll() is None:
            self.process.kill()
        if not self.process.stdout.closed:
            self.process.communicate(timeout=30)
        else:
            self.process.wait(timeout=30)

    def ask(self, slot, action):
        require(self.role in {"owner", "standby"} and self.pending is None, "Writer busy")
        require(type(slot) is int and 1 <= slot <= 128, "Unregistered case")
        nonce = secrets.token_hex(16)
        self.send("CALL", slot, nonce, action)
        op, challenge, k, boot, command, old = self.read()
        require(
            [op, challenge, k, boot, command] == ["CALL", nonce, str(slot), self.boot, action]
            and re.fullmatch(TOKEN, old),
            "Invalid writer message",
        )
        self.pending = (slot, action, nonce, old)
        return self.pending

    def finish(self, new=None):
        _, _, nonce, old = self.pending
        if new is None:
            answer = "DENY"
            new = old
        else:
            answer = "ACK"
        require(re.fullmatch(TOKEN, new), "Bad receipt")
        self.send(answer, nonce, new)
        require(self.read() == [answer, nonce, new], "Receipt not stored")
        self.pending = None

    def witness(self, slot, old=None, new=None):
        require(self.role == "witness" and 1 <= slot <= 128, "Invalid witness")
        nonce = secrets.token_hex(16)
        if old is None and new is None:
            self.send("READ", slot, nonce)
        else:
            require(re.fullmatch(TOKEN, old) and re.fullmatch(TOKEN, new), "Invalid compare")
            self.send("SEAL", slot, nonce, old, new)
        result, challenge, token = self.read()
        require(challenge == nonce and re.fullmatch(TOKEN, token), "Stale witness reply")
        if old is None:
            require(result == "TIP", "Request mismatch")
        else:
            require(result == "SEALED" and token == new, "Stale witness compare")
        return token
