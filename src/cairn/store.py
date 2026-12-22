"""Single published Git ref and immutable trees. No mutable source checkout."""

import fcntl
import io
import re
import tempfile
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

from .errors import CairnError, require
from .git import check_oid, commit, git, require_commit
from .safety import MAX_FILE, private_dir, safe_path, scan

REF = "refs/heads/main"
_ID = r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}"
_BINDING = rf"channels/workspaces/{_ID}/binding\.json"
_WIKI = rf"channels/workspaces/{_ID}/wiki/{_ID}\.json"
_ALLOWED = re.compile(
    rf"(?:project|policy)\.json|(?:proposals|receipts|evidence)/{_ID}\.json|"
    rf"channels/(?:main|workspaces/{_ID})/(?:records/{_ID}\.md|tombstones/{_ID}\.json)|"
    rf"{_BINDING}|{_WIKI}"
)
Failpoint = Callable[[str], None]


def no_fault(point: str) -> None:
    pass


def check_name(name: str) -> None:
    require(_ALLOWED.fullmatch(name))


def is_binding_path(name: str) -> bool:
    # "binding" is also a valid page ID. A suffix alone is ambiguous.
    return re.fullmatch(_BINDING, name) is not None


def is_wiki_path(name: str) -> bool:
    return re.fullmatch(_WIKI, name) is not None


def blobs(repo: Path, revision: str) -> dict[str, bytes]:
    raw = git(repo, "ls-tree", "-rz", check_oid(revision))
    entries: list[tuple[str, bytes]] = []
    for line in raw.split(b"\0"):
        if not line:
            continue
        meta, name = line.split(b"\t", 1)
        check_name(name.decode())
        require(meta.startswith(b"100644 blob "))
        entries.append((name.decode(), meta.split()[2]))
    batch = b"".join(oid + b"\n" for _, oid in entries)
    stream = io.BytesIO(git(repo, "cat-file", "--batch", data=batch))
    result = {}
    for path, expected in entries:
        oid, kind, size = stream.readline().split()
        require(oid == expected and kind == b"blob" and int(size) <= MAX_FILE)
        result[path] = stream.read(int(size))
        require(stream.read(1) == b"\n", "MEMORY_NOT_READY")
    return result


class Store:
    def __init__(self, directory: Path) -> None:
        self.directory = safe_path(directory)
        self.path = safe_path(directory / "source")

    def _check_source(self) -> None:
        for entry in ("HEAD", "objects", "refs/heads/main", "config"):
            safe_path(self.path / entry)
        require(git(self.path, "rev-parse", "--is-bare-repository").strip() == b"true")
        require(
            git(self.path, "rev-parse", "--absolute-git-dir").rstrip(b"\n").decode()
            == str(self.path)
        )

    @contextmanager
    def lock(self) -> Iterator[None]:
        private_dir(self.directory)
        with safe_path(self.directory / "project.lock").open("a+b") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def head(self) -> str:
        self._check_source()
        return commit(self.path, REF)

    def uninitialized(self) -> bool:
        if not self.path.exists():
            return True
        self._check_source()
        return (
            not git(self.path, "for-each-ref")
            and git(self.path, "symbolic-ref", "HEAD").strip() == REF.encode()
        )

    def _published(self, revision: str) -> None:
        tip = self.head()
        if check_oid(revision) != tip:
            require_commit(self.path, revision)
            git(
                self.path,
                "merge-base",
                "--is-ancestor",
                revision,
                tip,
                error="VERSION_UNRESOLVED",
            )

    def read(self, revision: str) -> dict[str, bytes]:
        self._published(revision)
        return blobs(self.path, revision)

    def introduced(self, revision: str, name: str) -> str:
        check_name(name)
        self._published(revision)
        oid = git(
            self.path,
            "log",
            "-1",
            "--diff-filter=A",
            "--format=%H",
            check_oid(revision),
            "--",
            name,
        )
        return check_oid(oid.decode().strip())

    def publish(
        self,
        expected: str | None,
        changes: Mapping[str, bytes | None],
        fault: Failpoint = no_fault,
    ) -> str:
        require(changes, "INVALID_REQUEST")
        for name, data in changes.items():
            check_name(name)
            if data is not None:
                scan(data)
        if expected is None:
            private_dir(self.directory)
            if not self.path.exists():
                git(
                    self.directory,
                    "init",
                    "-q",
                    "--bare",
                    "-b",
                    "main",
                    "--object-format=sha1",
                    "source",
                )
            self._check_source()
            require(not git(self.path, "for-each-ref", REF), "REVISION_CONFLICT")
        else:
            require(self.head() == check_oid(expected), "REVISION_CONFLICT")
        stage = private_dir(self.directory / "staging")
        with tempfile.TemporaryDirectory(dir=stage) as temp:
            index = Path(temp) / "index"
            if expected:
                git(self.path, "read-tree", expected, index=index)
            rows = bytearray()
            for name, data in sorted(changes.items()):
                if data is None:
                    mode, oid = "0", "0" * 40
                else:
                    mode = "100644"
                    oid = (
                        git(self.path, "hash-object", "-w", "--stdin", data=data)
                        .decode()
                        .strip()
                    )
                rows.extend(f"{mode} {oid}\t{name}\0".encode())
            git(self.path, "update-index", "-z", "--index-info", data=bytes(rows), index=index)
            tree = git(self.path, "write-tree", index=index).decode().strip()
            parents = ("-p", expected) if expected else ()
            new = (
                git(self.path, "commit-tree", tree, *parents, "-m", "Publish memory")
                .decode()
                .strip()
            )
            fault("before_ref")
            try:
                git(self.path, "update-ref", REF, check_oid(new), expected or "0" * 40)
            except CairnError:
                if self.head() != expected:
                    raise CairnError("REVISION_CONFLICT") from None
                raise
            fault("after_ref")
            return new
