"""Count observable actions from a trusted host's ordered, externally sealed trace.

No event grants a permission. Even the strongest chain cannot prove model reasoning.
The final installed grade is separate from optional checks during development.
"""

from typing import Annotated, Literal

from pydantic import Field, StrictBool

from cairn.errors import require
from cairn.models import Digest, Model
from cairn.safety import canonical, sha


class Run(Model):
    """Use a unique session commitment. Bind it to task, scope, tree and policy."""

    session: Digest
    material: Digest
    arm: Literal["N", "G", "V", "B"]
    snapshot: Digest

    @property
    def memory(self) -> bool:
        return self.arm in ("G", "B")

    @property
    def verification(self) -> bool:
        return self.arm in ("V", "B")


class Exposure(Model):
    """A ref observed in a specific request, resolved against the host evidence table."""

    kind: Literal["shown"] = "shown"
    request: Digest
    evidence: Digest
    snapshot: Digest
    path: Digest
    source: Digest


class Detail(Model):
    kind: Literal["detail"] = "detail"
    evidence: Digest
    snapshot: Digest
    response: Digest


class Read(Model):
    kind: Literal["read"] = "read"
    path: Digest
    source: Digest
    snapshot: Digest
    response: Digest


class Edit(Model):
    kind: Literal["edit"] = "edit"
    path: Digest
    before: Digest
    after: Digest
    artifact: Digest
    response: Digest


class Check(Model):
    """External verifier ran against these exact delivery bytes."""

    kind: Literal["check"] = "check"
    artifact: Digest
    passed: StrictBool
    response: Digest


Event = Annotated[Exposure | Detail | Read | Edit | Check, Field(discriminator="kind")]


class Frame(Model):
    ordinal: int = Field(strict=True, ge=1, le=64)
    previous: Digest
    event: Event


class Trace(Model):
    run: Run
    frames: tuple[Frame, ...] = Field(default=(), max_length=64)

    def seal(self) -> str:
        return sha(canonical(self.frames[-1] if self.frames else self.run))

    def append(self, event: Event) -> "Trace":
        step = Frame(ordinal=len(self.frames) + 1, previous=self.seal(), event=event)
        return Trace(run=self.run, frames=(*self.frames, step))


class Grade(Model):
    trace: Digest
    artifact: Digest
    passed: StrictBool


class Observation(Model):
    shown: bool
    detailed: bool
    followed: bool
    edited: bool
    checks: int
    revised: bool
    corrected: bool
    stale: bool
    verified: bool
    accepted: bool | None


def assess(
    trace: Trace, expected: str, delivery: str | None, *, grade: Grade | None = None
) -> Observation:
    """Verify the externally bound chain. Credit detail → open → change only in order.

    One lead per observation, with specific versions. A different read or write may
    be legitimate but does not establish use of that lead. A later write invalidates
    a check. An isolated final grade never retroactively becomes assistance.
    """
    trace = Trace.model_validate_json(canonical(trace))
    require(expected == trace.seal(), "SOURCE_UNVERIFIED")
    run = trace.run
    prior = sha(canonical(run))
    unique: set[str] = set()
    lead: Exposure | None = None
    detail = followed = edited = revised = False
    last_edit = last_check = 0
    latest: Check | None = None
    checks = 0
    current: str | None = None
    files: dict[str, str] = {}
    seen: dict[str, str] = {}
    for i, entry in enumerate(trace.frames, 1):
        require(entry.ordinal == i and entry.previous == prior, "SOURCE_UNVERIFIED")
        prior = sha(canonical(entry))
        event = entry.event
        token = event.request if isinstance(event, Exposure) else event.response
        require(token not in unique, "SOURCE_UNVERIFIED")
        unique.add(token)
        if isinstance(event, (Exposure, Detail, Read)):
            require(event.snapshot == (current or run.snapshot), "VERSION_UNRESOLVED")
        if isinstance(event, Exposure):
            require(run.memory and not lead and not current, "SCOPE_DENIED")
            lead = event
        elif isinstance(event, Detail):
            require(
                run.memory
                and lead is not None
                and lead.evidence == event.evidence
                and not detail
                and not current,
                "SOURCE_UNVERIFIED",
            )
            detail = True
        elif isinstance(event, Read):
            require(files.get(event.path, event.source) == event.source, "VERSION_UNRESOLVED")
            if lead and lead.path == event.path and not current:
                require(lead.source == event.source, "VERSION_UNRESOLVED")
                if detail:
                    followed = True
            files[event.path] = event.source
            seen[event.path] = event.source
        elif isinstance(event, Edit):
            require(
                files.get(event.path, event.before) == event.before
                and event.after != event.before
                and current != event.artifact,
                "VERSION_UNRESOLVED",
            )
            if latest and last_check > last_edit and not latest.passed:
                revised = True
            last_edit = i
            if (
                followed
                and lead
                and event.path == lead.path
                and seen.get(event.path) == event.before == lead.source
            ):
                edited = True
            current = event.artifact
            files[event.path] = event.after
            seen.pop(event.path, None)
        else:
            require(run.verification and current == event.artifact, "SCOPE_DENIED")
            require(last_edit > last_check, "SOURCE_UNVERIFIED")
            last_check = i
            latest = event
            checks += 1
    require(delivery == current, "SOURCE_UNVERIFIED")
    accepted = None
    if grade is not None:
        grade = Grade.model_validate_json(canonical(grade))
        require(grade.trace == expected and grade.artifact == current, "SOURCE_UNVERIFIED")
        accepted = grade.passed
    stale = bool(latest and last_check < last_edit)
    verified = bool(latest and latest.passed and not stale)
    return Observation(
        shown=bool(lead),
        detailed=detail,
        followed=followed,
        edited=edited,
        checks=checks,
        revised=revised,
        corrected=revised and verified,
        stale=stale,
        verified=verified,
        accepted=accepted,
    )
