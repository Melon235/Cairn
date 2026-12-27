"""A single installed local profile with a fixed scope. No provider routing or credentials."""

import json
import os
import stat
import sys
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import Field, model_validator

from ..binding import load
from ..code import snapshot
from ..dsh_detail import DetailRequest, read_detail
from ..dsh_recall import Recall
from ..errors import CairnError, require
from ..models import Commit, Digest, Id, Model
from ..safety import canonical, safe_path, scan, sha
from ..service import MemoryService
from . import Pins, search

MAX_WIRE = 131072


class Turn(Model):
    batch: Id
    line: Id
    arm: Literal["G", "B"]
    step: int = Field(ge=1, le=4, strict=True)


class Accepted(Turn):
    """Provenance supplied by the trusted, external receipt verifier."""

    project: Id
    workspace: Id
    commit: Commit
    receipt_sha256: Digest
    topics: tuple[Digest, ...] = Field(default=(), max_length=128)


class Profile(Model):
    version: Literal[1] = 1
    turn: Turn
    pins: Pins
    request_sha256: Digest
    config_sha256: Digest
    policy_sha256: Digest | None = None
    reports: bool = Field(default=False, strict=True)
    last: Accepted | None = None

    @model_validator(mode="after")
    def consistency(self) -> Self:
        if (self.turn.arm == "B") != (self.policy_sha256 is not None):
            raise ValueError("Inconsistent verification policy")
        if (self.last is None) != (self.pins.previous is None):
            raise ValueError("Missing delivery binding")
        if self.last:
            prior = self.last
            if (
                prior.project != self.pins.project
                or prior.workspace != self.pins.workspace
                or prior.commit != self.pins.previous
                or prior.step + 1 != self.turn.step
                or prior.batch != self.turn.batch
                or prior.line != self.turn.line
                or prior.arm != self.turn.arm
            ):
                raise ValueError("Wrong previous delivery")
        return self

    def matches(self, request: Recall) -> None:
        require(
            request.details
            and not request.intents
            and self.pins.scope == request.scope
            and request.max_bytes <= (3160 if self.turn.arm == "B" else 3672)
            and ((self.turn.arm == "B") == bool(request.minimum))
            and sha(canonical(request)) == self.request_sha256,
            "SCOPE_DENIED",
        )


def _private(path: Path, root: Path, expected: str | None = None) -> bytes:
    require(path.is_absolute() and not path.is_relative_to(root))
    info = safe_path(path).lstat()
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and info.st_uid == os.getuid()
        and not info.st_mode & 0o077
        and info.st_size <= MAX_WIRE,
        "SCOPE_DENIED",
    )
    with path.open("rb") as handle:
        raw = handle.read(MAX_WIRE + 1)
    require(len(raw) <= MAX_WIRE)
    if expected is not None:
        require(sha(raw) == expected, "SCOPE_DENIED")
    return raw


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data = dict(pairs)
    require(len(data) == len(pairs), "INVALID_REQUEST")
    return data


def decode(raw: bytes) -> dict[str, Any]:
    require(len(raw) <= MAX_WIRE, "INVALID_REQUEST")
    scan(raw)
    parsed = json.loads(raw, object_pairs_hook=_unique)
    if not isinstance(parsed, dict):
        raise CairnError("INVALID_REQUEST")
    return parsed


def stage(folder: Path, repo: Path, profile: Profile) -> Path:
    """Trusted host creates a fresh one-turn directory outside the working tree."""
    root = repo.resolve(strict=True)
    require(folder.is_absolute() and not folder.is_relative_to(root))
    safe_path(folder)
    python = sys.executable
    require(
        python.startswith("/")
        and not Path(python).resolve().is_relative_to(root)
        and not any(ch.isspace() for ch in python)
        and len(os.fsencode(python)) < 240,
        "SCOPE_DENIED",
    )
    encoded = canonical(profile)
    scan(encoded)
    require(Profile.model_validate(decode(encoded)) == profile)
    folder.mkdir(mode=0o700)
    path = folder / "profile.json"
    with path.open("xb") as handle:
        handle.write(encoded)
    path.chmod(0o400)
    body = (
        f"#!{python} -I\n"
        "from cairn.first_contact.bridge import main\n"
        f"raise SystemExit(main({str(path)!r}, {sha(encoded)!r}))\n"
    )
    program = folder / "reader"
    with program.open("x", encoding="utf-8") as handle:
        handle.write(body)
    program.chmod(0o500)
    return program


def _read(service: MemoryService, root: Path, profile: Profile, argv: tuple[str, ...]) -> bytes:
    pins = profile.pins
    require(
        service.bound.repo == root
        and service.bound.project_id == pins.project
        and service.bound.workspace_id == pins.workspace,
        "PROJECT_NOT_BOUND",
    )
    fields = decode(sys.stdin.buffer.read(MAX_WIRE + 1))
    if argv == ("dsh-read",):
        detail = DetailRequest.model_validate(fields)
        require(detail.scope == pins.scope and detail.revision == pins.revision)
        state = snapshot(root)
        require(
            state.head_commit == pins.head
            and state.fingerprint == detail.snapshot
            and not state.dirty,
            "VERSION_UNRESOLVED",
        )
        result = read_detail(service, detail, root)
        require(snapshot(root).fingerprint == detail.snapshot, "VERSION_UNRESOLVED")
        require(service.store.head() == pins.revision, "REVISION_CONFLICT")
    else:
        require(
            argv == ("dsh-recall", "--host-json", "--retrieval", "handoff"), "INVALID_REQUEST"
        )
        request = Recall.model_validate(fields)
        profile.matches(request)
        result = search(
            service,
            request,
            root,
            pins=pins,
            prior_topics=profile.last.topics if profile.last else (),
            reports=profile.reports and profile.turn.step == 1,
        )
        result["retrieval"]["display_sha256"] = sha(canonical(result["display"]))
    data = canonical(result)
    scan(data)
    require(len(data) + 1 <= MAX_WIRE, "MANDATORY_CONTEXT_OVERFLOW")
    return data


def main(path: str, checksum: str) -> int:
    try:
        root = Path.cwd()
        argv = tuple(sys.argv[1:])
        profile = Profile.model_validate(decode(_private(Path(path), root, checksum)))
        config = Path(os.environ["CAIRN_CONFIG"])
        _private(config, root, profile.config_sha256)
        if argv[:1] == ("dsh-assess",):
            require(profile.turn.arm == "B" and profile.policy_sha256 is not None)
            require(
                argv[1:]
                in (
                    ("--host-json",),
                    ("--host-json", "--validate-policy"),
                    ("--host-json", "--turn-worker"),
                ),
                "INVALID_REQUEST",
            )
            _private(Path(os.environ["CAIRN_VERIFICATION_POLICY"]), root, profile.policy_sha256)
            from ..cli import main as original

            return original()
        service = MemoryService(load(config))
        output = _read(service, root, profile, argv)
        _private(config, root, profile.config_sha256)
        _private(Path(path), root, checksum)
    except CairnError as exc:
        error = exc
    except (ValueError, TypeError, OverflowError, RecursionError):
        error = CairnError("INVALID_REQUEST")
    except (OSError, KeyError):
        error = CairnError("MEMORY_NOT_READY")
    else:
        sys.stdout.buffer.write(output + b"\n")
        return 0
    sys.stderr.buffer.write(canonical(error.public()) + b"\n")
    return 1
