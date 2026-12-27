"""Cold product recovery across two kernel boots. The lab trust root dies on exit."""

import re
import secrets
import shutil
from pathlib import Path

from cryptography.exceptions import InvalidSignature

from cloud.codex.p15 import claim

from .artifacts import content, files
from .guardian import Vault
from .image import skeleton
from .lab import rejects
from .package import install, postgres, product
from .state import DOMAIN
from .virtual import Guest, create, require

HERE = Path(__file__).resolve().parent
PREFIX = [["SETUP"], ["DATABASE"]]
STEPS = {
    "origin": "origin INDEX APPROVE ARCHIVE CUTOFF",
    "destination": "destination CONTROL RESTORE REBIND RECEIPTS RELOCATE",
}


def checked_read(machine, seconds):
    message = machine.read(seconds)
    if message[0] == "FAILED":
        lines = [item for item in message[1:] if re.fullmatch("test[.]py-[0-9]{1,5}", item)]
        raise ValueError("Guest check failed " + " ".join(lines))
    return message


def collect(machine):
    try:
        for status in [*PREFIX, *(["STEP", name] for name in STEPS[machine.role].split())]:
            require(checked_read(machine, 300) == status, "Recovery stopped at " + status[-1])
            print("RESTORE_STEP", machine.role, status[-1], flush=True)
        marker, result, receipts = checked_read(machine, 240)
        require(
            marker == "RESULT" and re.fullmatch("[a-f0-9]{64}", result) and receipts == "2",
            "Missing receipts",
        )
        require(machine.read(90) == ["COMPLETE"], "Unclean shutdown")
        machine.stop(natural=True)
        return result, int(receipts)
    finally:
        machine.crash()


class Transfer:
    """Single-use synthetic export authorization for this pair of guest boots."""

    def __init__(self, vault, origin, result, source, ram, disk):
        self.public = vault.signer
        body = dict(
            source=source,
            ram=content(ram),
            export=content(disk),
            origin=origin,
            result=result,
            nonce=secrets.token_hex(32),
        )
        self.record = vault.issue("snapshot", **body)
        self.body = body
        self.used = False

    def verify(self, build, ram, disk):
        expected = dict(
            self.body,
            domain=DOMAIN,
            purpose="snapshot",
            source=build,
            ram=content(ram),
            export=content(disk),
        )
        claim.verify(self.record, self.public, expected)

    def consent(self, vault, boot):
        require(boot != self.body["origin"] and not self.used, "Not a fresh receiver")
        return vault.issue(
            "transfer", nonce=self.body["nonce"], target=boot, export=self.body["export"]
        )

    def apply(self, approval, boot, build, ram, disk):
        self.verify(build, ram, disk)
        require(boot != self.body["origin"] and not self.used, "Already released")
        claim.verify(
            approval,
            self.public,
            dict(
                domain=DOMAIN,
                purpose="transfer",
                nonce=self.body["nonce"],
                target=boot,
                export=self.body["export"],
            ),
        )
        self.used = True


def build_guest(root, tmp, n):
    # /tmp is an empty tmpfs belonging only to this disconnected lab. uv sees
    # identical absolute paths in each build, never a previous environment.
    path = Path("/tmp/build-cairn")
    path.mkdir(mode=0o700)
    libs, wheel = install(path)
    image = skeleton(root)
    product(image, libs)
    postgres(image)
    image.put("init", (HERE / "memory.sh").read_bytes(), execute=True)
    image.put("test.py", (HERE / "guest.py").read_bytes())
    ram = tmp / f"image-{n}"
    image.write(ram)
    del image
    environment = files(path / "venv")
    pins = (content(wheel), environment["sha256"], content(ram))
    folder = path.with_name("finished-" + str(n))
    require(not folder.exists(), "Build reuse")
    path.rename(folder)
    print("BUILD", n, "ENV_ENTRIES", environment["entries"], flush=True)
    return ram, pins


def repeat(root, tmp):
    first, pins = build_guest(root, tmp, 1)
    for i in (2, 3):
        other, current = build_guest(root, tmp, i)
        require(current[0] == pins[0], "Different wheels")
        require(current[1] == pins[1], "Different installed environments")
        require(
            current[2] == pins[2] and not first.samefile(other),
            "Different or aliased guest images",
        )
    print("INSTALLED", pins[0], "ENV", pins[1], "IMAGE", pins[2], flush=True)
    return first, other


def exercise(root, tmp, identity):
    version = identity()
    vault = Vault(tmp / "ephemeral")
    ram, destination = repeat(root, tmp)
    require(identity() == version, "Build input changed")
    output = create(tmp / "source.raw", 64)
    origin = Guest(root, ram, output, "origin")
    result = collect(origin)
    require(identity() == version, "Source changed during export")
    transfer = Transfer(vault, origin.boot, result, version, ram, output)
    print("OFFLINE_ARCHIVE", result[1], flush=True)
    incoming = tmp / "copy.raw"
    shutil.copyfile(output, incoming)
    damaged = tmp / "corrupt.raw"
    shutil.copyfile(output, damaged)
    with damaged.open("r+b") as f:
        value = f.read(1)[0]
        f.seek(0)
        f.write(bytes([value ^ 1]))
    with rejects("", InvalidSignature):
        transfer.verify(version, ram, damaged)
    with rejects("", InvalidSignature):
        transfer.verify("0" * 64, ram, incoming)
    with rejects("Not a fresh receiver"):
        transfer.consent(vault, origin.boot)
    transfer.verify(identity(), destination, incoming)
    target = Guest(root, destination, incoming, "destination")
    try:
        require(origin.boot != target.boot, "Repeated Linux boot")
        wrong = transfer.consent(vault, "unrelated")
        with rejects("", InvalidSignature):
            transfer.apply(wrong, target.boot, identity(), destination, incoming)
        valid = transfer.consent(vault, target.boot)
        transfer.apply(valid, target.boot, identity(), destination, incoming)
        with rejects("Already released"):
            transfer.apply(valid, target.boot, identity(), destination, incoming)
        target.send("APPLY", target.boot)
        restored = collect(target)
    finally:
        target.crash()
    require(restored == result, "Memory or receipts changed")
    transfer.verify(identity(), ram, output)
    transfer.verify(identity(), destination, incoming)
    print(
        "RECOVERED 2 BOOTS 2 RECEIPTS 1 EXCLUSION 5 REFUSALS 4 WORKSPACE_GUARDS 1 REINDEX",
        flush=True,
    )
