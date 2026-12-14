"""No general-purpose extractor. Read and publish only a closed directory format."""

import os
import stat
from pathlib import Path

from .archive_models import FileEntry
from .errors import require
from .history import BAD, MAX_BUNDLE
from .safety import MAX_FILE, atomic_write, digest, private_dir, relative, safe_path, sha
from .store import check_name
from .views import Files

MAX_TOTAL = 224 * 1024 * 1024
MAX_FILES = 8192
LIMITS = {
    "source.bundle": MAX_BUNDLE,
    "manifest.json": 12 * 1024 * 1024,
    "verification.json": MAX_FILE,
    "checksums.sha256": 4 * 1024 * 1024,
    "evidence/sources.json": 12 * 1024 * 1024,
}


def inventory(files: Files) -> tuple[FileEntry, ...]:
    return tuple(
        FileEntry(path=name, sha256=sha(data), bytes=len(data))
        for name, data in sorted(files.items())
    )


def checksum_file(files: Files) -> bytes:
    return "".join(f"{entry.sha256}  {entry.path}\n" for entry in inventory(files)).encode()


def container_digest(files: Files) -> str:
    return digest([entry.model_dump() for entry in inventory(files)])


def _limit(name: str) -> int:
    relative(name)
    if name in LIMITS:
        return LIMITS[name]
    require(name.startswith("snapshot/"), BAD)
    check_name(name.removeprefix("snapshot/"))
    return MAX_FILE


def _sync_dir(path: Path) -> None:
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish_directory(stage: Path, target: Path, *, allow_empty: bool = False) -> None:
    safe_path(stage)
    safe_path(target)
    if target.exists():
        require(allow_empty and target.is_dir() and not any(target.iterdir()), "SCOPE_DENIED")
    stage.rename(target)
    _sync_dir(target.parent)


def write_files(root: Path, files: Files) -> None:
    require(len(files) <= MAX_FILES and sum(map(len, files.values())) <= MAX_TOTAL, BAD)
    directories = {private_dir(root)}
    for name, data in files.items():
        require(len(data) <= _limit(name), BAD)
        path = safe_path(root / name)
        directory = root
        for component in Path(name).parts[:-1]:
            directory = directory / component
            if directory not in directories:
                directories.add(private_dir(directory))
        atomic_write(path, data, create=True)
    for directory in sorted(directories, key=lambda p: -len(p.parts)):
        _sync_dir(directory)


def _permissions(info: os.stat_result) -> None:
    require(info.st_uid == os.getuid() and not info.st_mode & 0o077, BAD)


def read_files(root: Path) -> Files:
    """Bound total input and reject links, special files and hidden extra payloads."""
    result: Files = {}
    total = 0
    walked = 0

    def visit(path: Path, depth: int) -> None:
        nonlocal total, walked
        require(depth <= 8, BAD)
        _permissions(safe_path(path).stat())
        start = len(result)
        with os.scandir(path) as entries:
            for entry in entries:
                walked += 1
                require(walked <= MAX_FILES * 2, BAD)
                current = safe_path(path / entry.name)
                name = current.relative_to(root).as_posix()
                if entry.is_dir(follow_symlinks=False):
                    require(
                        name == "evidence"
                        or name == "snapshot"
                        or name.startswith("snapshot/"),
                        BAD,
                    )
                    visit(current, depth + 1)
                    continue
                require(entry.is_file(follow_symlinks=False) and len(result) < MAX_FILES, BAD)
                bound = min(_limit(name), MAX_TOTAL - total)
                fd = os.open(current, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as handle:
                    info = os.fstat(fd)
                    _permissions(info)
                    require(
                        stat.S_ISREG(info.st_mode)
                        and info.st_nlink == 1
                        and info.st_size <= bound,
                        BAD,
                    )
                    data = handle.read(info.st_size + 1)
                    require(len(data) == info.st_size, BAD)
                result[name] = data
                total += len(data)
        require(len(result) > start, BAD)

    visit(safe_path(root), 0)
    return result
