"""Stage an opt-in navigation reader. Keep detail and verification in the original trusted bridge."""

import os
import sys
from pathlib import Path

from cairn.binding import load
from cairn.dsh_recall import Recall
from cairn.errors import CairnError, require
from cairn.first_contact import bridge
from cairn.first_contact.bridge import MAX_WIRE, Profile, _private, decode
from cairn.safety import canonical, safe_path, scan, sha
from cairn.service import MemoryService
from cairn_continuity.handover import Receipt, bind

from . import search


def stage(
    folder: Path, repo: Path, profile: Profile, *, receipt: Receipt | None = None
) -> Path:
    """Create in a private host directory outside the working copy. Never reuse a profile."""
    root = repo.resolve(strict=True)
    require(folder.is_absolute() and not folder.is_relative_to(root))
    safe_path(folder)
    parent = folder.parent.stat()
    require(not parent.st_mode & 0o077 and parent.st_uid == os.getuid())
    python = sys.executable
    require(
        python.startswith("/")
        and not Path(python).resolve().is_relative_to(root)
        and not any(c.isspace() for c in python)
        and len(os.fsencode(python)) < 240
    )
    encoded = canonical(profile)
    scan(encoded)
    require(not profile.reports and Profile.model_validate(decode(encoded)) == profile)
    require((profile.turn.step == 1) == (profile.last is None))
    linked = bind(root, profile, receipt)
    document = canonical(linked)
    scan(document)
    require(len(document) <= MAX_WIRE, "MANDATORY_CONTEXT_OVERFLOW")
    folder.mkdir(mode=0o700)
    link = folder / "prior.json"
    with link.open("xb") as stream:
        stream.write(document)
    link.chmod(0o400)
    path = folder / "profile.json"
    with path.open("xb") as stream:
        stream.write(encoded)
    path.chmod(0o400)
    program = folder / "reader"
    with program.open("x", encoding="utf-8") as stream:
        stream.write(
            f"#!{python} -I\n"
            "from cairn_navigation.bridge import main\n"
            f"raise SystemExit(main({str(path)!r}, {sha(encoded)!r}, {sha(document)!r}))\n"
        )
    program.chmod(0o500)
    return program


def main(path: str, checksum: str, link_sha: str) -> int:
    argv = tuple(sys.argv[1:])
    if argv[:1] in (("dsh-read",), ("dsh-assess",)):
        return bridge.main(path, checksum)
    try:
        require(
            argv == ("dsh-recall", "--host-json", "--retrieval", "handoff"), "INVALID_REQUEST"
        )
        root = Path.cwd()
        profile = Profile.model_validate(decode(_private(Path(path), root, checksum)))
        config = Path(os.environ["CAIRN_CONFIG"])
        _private(config, root, profile.config_sha256)
        request = Recall.model_validate(decode(sys.stdin.buffer.read(MAX_WIRE + 1)))
        profile.matches(request)
        link = Path(path).with_name("prior.json")
        raw_link = _private(link, root, link_sha)
        previous = None if raw_link == b"null" else Receipt.model_validate(decode(raw_link))
        result = search(
            MemoryService(load(config)), request, root, profile=profile, receipt=previous
        )
        _private(link, root, link_sha)
        raw = canonical(result)
        scan(raw)
        require(len(raw) + 1 <= MAX_WIRE, "MANDATORY_CONTEXT_OVERFLOW")
        _private(config, root, profile.config_sha256)
        _private(Path(path), root, checksum)
    except CairnError as exc:
        error = exc
    except (TypeError, ValueError, RecursionError, OverflowError):
        error = CairnError("INVALID_REQUEST")
    except (KeyError, OSError):
        error = CairnError("MEMORY_NOT_READY")
    else:
        sys.stdout.buffer.write(raw + b"\n")
        return 0
    sys.stderr.buffer.write(canonical(error.public()) + b"\n")
    return 1
