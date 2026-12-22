"""Self-contained Git bundles with bounded, pre-extraction validation.

Cairn writes only complete v2 SHA-1 packs with no deltas. This small subset
lets us bound each inflated object and scan every historical blob before Git
writes any object into the isolated repository.
"""

import hashlib
import json
import struct
import zlib
from dataclasses import dataclass, field

from .changes import Proposal, ReceiptCore
from .errors import CairnError, require
from .git import check_oid, git
from .models import MemoryRecord, Source, WorkspaceBinding
from .pages import parse_page
from .safety import MAX_FILE, atomic_write, canonical, digest, private_dir, scan, sha
from .store import REF, Store, check_name, is_binding_path, is_wiki_path

MAX_OBJECTS = 24000
MAX_INFLATED = 128 * 1024 * 1024
MAX_BUNDLE = MAX_INFLATED + 4 * 1024 * 1024
TYPES = {1: b"commit", 2: b"tree", 3: b"blob"}
BAD = "ARCHIVE_CORRUPT"


def _preamble(cutoff: str) -> bytes:
    return f"# v2 git bundle\n{check_oid(cutoff)} {REF}\n\n".encode("ascii")


def create_bundle(store: Store, cutoff: str) -> bytes:
    # Enumerate only objects reachable from the pin, never all branches.
    source = git(store.path, "rev-list", "--objects", "--no-object-names", check_oid(cutoff))
    require(0 < len(source.splitlines()) <= MAX_OBJECTS, BAD)
    sizes = git(store.path, "cat-file", "--batch-check=%(objectsize)", data=source)
    values = [int(n) for n in sizes.splitlines()]
    require(max(values) <= MAX_FILE and sum(values) <= MAX_INFLATED, BAD)
    pack = git(
        store.path,
        "pack-objects",
        "--stdout",
        "--revs",
        "--window=0",
        "--no-reuse-delta",
        "--no-reuse-object",
        "--threads=1",
        data=(cutoff + "\n").encode(),
        timeout=120,
    )
    return _preamble(cutoff) + pack


def _inflate(pack: memoryview, offset: int, size: int) -> tuple[int, bytes]:
    stream = zlib.decompressobj()
    content = bytearray()
    while not stream.eof:
        block = pack[offset : offset + 65536]
        require(block, BAD)
        content.extend(stream.decompress(block, size + 1 - len(content)))
        require(len(content) <= size and not stream.unconsumed_tail, BAD)
        offset += len(block) - len(stream.unused_data)
    require(len(content) == size, BAD)
    return offset, bytes(content)


@dataclass
class History:
    objects: dict[str, str]
    refs: dict[str, Source] = field(default_factory=dict)
    commits: set[str] = field(default_factory=set)

    def collect(self, project_id: str, path: str, data: bytes) -> None:
        refs: tuple[Source, ...] = ()
        if is_wiki_path(path):
            try:
                state = parse_page(path, data, project_id)
            except CairnError:
                raise CairnError(BAD) from None
            pages = [state.latest]
            if state.published:
                pages.append(state.published)
            self.commits.update(page.code_commit for page in pages)
            refs = tuple(
                source
                for page in pages
                for reference in page.references
                for source in reference.sources
            )
        elif path.endswith(".md"):
            record = MemoryRecord.parse(data)
            self.commits.add(record.code_commit)
            refs = record.sources
        elif path.startswith("proposals/"):
            prop = Proposal.model_validate_json(data)
            require(prop.project_id == project_id, BAD)
            self.commits.update((prop.record.code_commit, prop.code_snapshot.head_commit))
            refs = prop.record.sources
        elif path.startswith("receipts/"):
            receipt = ReceiptCore.model_validate_json(data)
            require(receipt.project_id == project_id, BAD)
            self.commits.add(receipt.code_snapshot.head_commit)
            refs = receipt.test_evidence
        elif is_binding_path(path):
            self.commits.add(WorkspaceBinding.model_validate_json(data).base_code_commit)
        for ref in refs:
            require(ref.repo == project_id, BAD)
            self.commits.add(ref.code_commit)
            self.refs[digest(ref)] = ref


def _validate_paths(
    objects: dict[str, tuple[bytes, bytes]], project_id: str, history: History
) -> None:
    """Validate every historical path including names removed before the cutoff."""
    visited: set[tuple[str, str]] = set()
    checked: set[tuple[str, str]] = set()
    walked = 0

    def tree(oid: str, prefix: str) -> None:
        nonlocal walked
        require(prefix.count("/") <= 5, BAD)
        if (oid, prefix) in visited:
            return
        visited.add((oid, prefix))
        kind, raw = objects[oid]
        require(kind == b"tree" and raw, BAD)
        pos = 0
        required = {"project.json", "policy.json"} if not prefix else set()
        while pos < len(raw):
            walked += 1
            require(walked <= 1_000_000, BAD)
            end = raw.index(b"\0", pos)
            mode, name = raw[pos:end].split(b" ", 1)
            require(
                name and b"/" not in name and len(name) <= 160 and end + 21 <= len(raw), BAD
            )
            child = raw[end + 1 : end + 21].hex()
            path = prefix + name.decode("ascii")
            if mode == b"40000":
                tree(child, path + "/")
            else:
                require(mode == b"100644" and objects[child][0] == b"blob", BAD)
                check_name(path)
                required.discard(path)
                if (path, child) not in checked:
                    history.collect(project_id, path, objects[child][1])
                    checked.add((path, child))
                if path == "policy.json":
                    require(objects[child][1] == canonical({"version": 1}), BAD)
                if path == "project.json":
                    require(json.loads(objects[child][1])["project_id"] == project_id, BAD)
            pos = end + 21
        require(not required, BAD)

    for kind, content in objects.values():
        if kind == b"commit":
            root = content.partition(b"\n")[0]
            require(root.startswith(b"tree "), BAD)
            tree(check_oid(root[5:].decode("ascii")), "")


def inspect_bundle(data: bytes, cutoff: str, project_id: str) -> History:
    header = _preamble(cutoff)
    require(data.startswith(header) and len(data) <= MAX_BUNDLE, BAD)
    pack = memoryview(data)[len(header) : -20]
    require(
        len(pack) >= 12 and hashlib.sha1(pack, usedforsecurity=False).digest() == data[-20:],
        BAD,
    )
    magic, version, count = struct.unpack(">4sII", pack[:12])
    require(magic == b"PACK" and version == 2 and 0 < count <= MAX_OBJECTS, BAD)
    objects: dict[str, tuple[bytes, bytes]] = {}
    inventory = {}
    offset = 12
    inflated = 0
    for _ in range(count):
        require(offset < len(pack), BAD)
        byte = pack[offset]
        offset += 1
        kind = TYPES[(byte >> 4) & 7]
        size = byte & 15
        shift = 4
        while byte & 128:
            require(shift <= 25 and offset < len(pack), BAD)
            byte = pack[offset]
            offset += 1
            size |= (byte & 127) << shift
            shift += 7
        inflated += size
        require(size <= MAX_FILE and inflated <= MAX_INFLATED, BAD)
        offset, content = _inflate(pack, offset, size)
        if kind != b"tree":
            scan(content)
        raw = kind + b" " + str(size).encode() + b"\0" + content
        oid = hashlib.sha1(raw, usedforsecurity=False).hexdigest()
        require(oid not in objects, BAD)
        objects[oid] = (kind, content)
        inventory[oid] = sha(raw)
    require(offset == len(pack) and objects[cutoff][0] == b"commit", BAD)
    history = History(inventory)
    _validate_paths(objects, project_id, history)
    return history


def unpack(store: Store, data: bytes, cutoff: str, inventory: History) -> None:
    """Called only after inspect_bundle on the same in-memory bytes."""
    root = private_dir(store.directory)
    require(not store.path.exists(), BAD)
    git(root, "init", "-q", "--bare", "-b", "main", "--object-format=sha1", "source", error=BAD)
    bundle = root / "checked.bundle"
    atomic_write(bundle, data, create=True)
    try:
        git(store.path, "bundle", "verify", str(bundle), error=BAD)
        output = git(store.path, "bundle", "unbundle", str(bundle), error=BAD, timeout=120)
        require(output == f"{cutoff} {REF}\n".encode(), BAD)
    finally:
        bundle.unlink(missing_ok=True)
    git(store.path, "update-ref", REF, check_oid(cutoff), "0" * 40, error=BAD)
    git(store.path, "fsck", "--strict", "--no-dangling", error=BAD, timeout=120)
    ids = git(store.path, "rev-list", "--objects", "--no-object-names", cutoff, error=BAD)
    require(set(ids.decode("ascii").splitlines()) == set(inventory.objects), BAD)
