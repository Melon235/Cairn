"""Private bridge for the dsh plugin. No new MCP capability or memory mutation."""

import hmac
import json
import os
import signal
import stat
from pathlib import Path
from typing import Annotated, Any, BinaryIO, Literal

from pydantic import Field, TypeAdapter, ValidationError

from .binding import load
from .claim_checks import build_plan
from .claim_refresh import PriorView, difference, summarize
from .claim_review import assess, review_delivery
from .claims import (
    MAX_IPC,
    AcceptsFixture,
    ClaimCheckPlan,
    Definition,
    Inventory,
    PlanInput,
    PolicyManifest,
    Private,
    ProbeAttempt,
    SignedAttempt,
)
from .code import snapshot
from .errors import CairnError, require
from .models import Digest, Id
from .probes import execute_approved, runtime_identity
from .safety import canonical, safe_path, scan, sha
from .service import MemoryService

Nonce = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


class Header(Private):
    schema_version: Literal[1] = Field(alias="schema")
    request_id: Nonce
    turn_tag: Nonce
    epoch: int = Field(ge=0, le=1000000)
    policy_digest: Digest


class Refresh(Private):
    input: PlanInput
    refresh: Literal[True]
    prior: PriorView | None = None


class PlanEnvelope(Header):
    op: Literal["plan"]
    body: PlanInput | Refresh


class BoundRequest(Private):
    input: PlanInput
    plan_id: Digest
    pin_id: Digest


class ProbeRequest(BoundRequest):
    group_id: Id
    attempt_id: Nonce
    ordinal: int = Field(ge=1, le=2)
    remaining_ms: int = Field(ge=1, le=30000)


class SealRequest(BoundRequest):
    receipts: tuple[SignedAttempt, ...] = Field(max_length=2)


class ProbeEnvelope(Header):
    op: Literal["probe"]
    body: ProbeRequest


class SealEnvelope(Header):
    op: Literal["seal"]
    body: SealRequest


Envelope = Annotated[PlanEnvelope | ProbeEnvelope | SealEnvelope, Field(discriminator="op")]
ENVELOPE: TypeAdapter[Envelope] = TypeAdapter(Envelope)


def _distinct(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("duplicate key")
    return out


def check_json(raw: bytes) -> None:
    if len(raw) > MAX_IPC:
        raise ValueError("oversized IPC message")
    scan(raw)
    obj = json.loads(raw, object_pairs_hook=_distinct)
    if not isinstance(obj, dict) or type(obj.get("schema")) is not int:
        raise ValueError("invalid schema")


def load_policy(
    path: Path, cwd: Path, expected: str | None = None
) -> tuple[PolicyManifest, str]:
    raw = read_private_policy(path, cwd, expected)
    return PolicyManifest.model_validate_json(raw), sha(raw)


def read_private_policy(path: Path, cwd: Path, expected: str | None) -> bytes:
    require(path.is_absolute() and safe_path(path) == path and not path.is_relative_to(cwd))
    meta = path.stat()
    require(path.is_file() and meta.st_uid == os.getuid() and meta.st_mode & 0o077 == 0)
    parent = path.parent.stat()
    require(parent.st_uid == os.getuid() and parent.st_mode & 0o022 == 0)
    with path.open("rb") as f:
        raw = f.read(MAX_IPC + 1)
    require(expected is None or sha(raw) == expected, "REVISION_CONFLICT")
    check_json(raw)
    return raw


def present_plan(
    plan: ClaimCheckPlan, policy: PolicyManifest, refresh: Refresh | None = None
) -> dict[str, Any]:
    # Local host only. Store digests instead of multiplying the entire dependency graph by eight.
    specs = {s.key: s for s in policy.claim_templates}
    groups = {g.id: g for g in policy.probe_groups}
    rows = []
    for item in plan.claims:
        dep = item.dependency
        spec = specs.get(item.key)
        if isinstance(spec, Definition):
            goal = ("has " if spec.expected else "no ") + spec.kind
        elif isinstance(spec, Inventory):
            goal = f"{len(spec.expected)} approved names"
        elif isinstance(spec, AcceptsFixture):
            ids = groups[spec.probe_group].fixture_ids
            goal = f"{spec.expected} for " + (
                ",".join(ids) if sum(map(len, ids)) <= 64 else f"{len(ids)} inputs"
            )
        elif spec:
            goal = "schema " + spec.expected[:12]
        else:
            goal = "minimum tests pass"
        rows.append(
            {
                "goal": goal,
                **item.model_dump(mode="json", exclude={"dependency"}),
                "facet": dep.digest if dep and dep.resolved else None,
                "locations": [a.model_dump(mode="json") for a in dep.anchors[:3]]
                if dep
                else [],
            }
        )
    body: dict[str, Any] = dict(
        plan_id=plan.plan_id,
        pin_id=plan.pin.pin_id,
        pin=plan.pin.model_dump(mode="json"),
        items=rows,
        groups=plan.groups,
        adapters={g.id: g.adapter for g in policy.probe_groups if g.id in plan.groups},
        omissions=plan.omissions,
        conflicts=[c.model_dump(mode="json") for c in plan.conflicts],
    )
    if policy.final_answer is not None:
        contract = policy.final_answer
        entry = specs[contract.entry_key]
        if not isinstance(entry, Definition):
            raise ValueError("unbound definition")
        minimum = [i for i in plan.claims if i.minimum_keys]
        require(
            {entry.key, *contract.read_keys} <= {i.key for i in plan.claims}
            and (
                not minimum
                if contract.scope == "definition"
                else len(minimum) == 1
                and len(minimum[0].minimum_keys) == 1
                and minimum[0].group in plan.groups
            ),
            "INVALID_REQUEST",
        )
        body["final_answer"] = dict(
            **contract.model_dump(mode="json", exclude_defaults=True), entry=entry.path
        )
    # Derive hints outside the canonical plan. Probe/seal never consume them.
    basis = summarize(plan)
    body["basis"] = basis.model_dump(mode="json")
    if refresh:
        body["impact"] = difference(
            refresh.prior, basis, refresh.input.snapshot, plan
        ).model_dump(mode="json")
    if len(canonical(body)) > MAX_IPC - 512:
        # The optional table may never displace an active claim, location or omission.
        body.pop("basis")
        body.pop("impact", None)
    return body


def _key() -> bytes:
    # An anonymous pipe/socket private to the trusted host. Never send this to a worker.
    require(os.environ.get("CAIRN_HOST_FD") == "3")
    with os.fdopen(3, "rb") as channel:
        mode = os.fstat(channel.fileno()).st_mode
        require(stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode))
        key = channel.read(33)
    require(len(key) == 32)
    return key


def _proof(key: bytes, tag: str, attempt: ProbeAttempt) -> str:
    return hmac.digest(
        key, b"cairn-probe-v1\0" + tag.encode() + canonical(attempt), "sha256"
    ).hex()


class _ProbeCancelled(Exception):
    """Do not use InterruptedError here. PollSelector treats it as an empty poll."""


def _cancel(*args: Any) -> None:
    raise _ProbeCancelled


def _run(
    req: ProbeEnvelope | SealEnvelope,
    service: MemoryService,
    policy: PolicyManifest,
    plan: ClaimCheckPlan,
    request: PlanInput,
    key: bytes,
) -> dict[str, Any]:
    require(
        req.body.plan_id == plan.plan_id and req.body.pin_id == plan.pin.pin_id,
        "REVISION_CONFLICT",
    )
    if isinstance(req, ProbeEnvelope):
        p = req.body
        previous = signal.signal(signal.SIGTERM, _cancel)
        try:
            attempt = execute_approved(
                service.bound.repo,
                policy,
                request,
                plan,
                p.group_id,
                p.attempt_id,
                p.ordinal,
                p.remaining_ms,
            )
        finally:
            signal.signal(signal.SIGTERM, previous)
        receipt = SignedAttempt(attempt=attempt, proof=_proof(key, req.turn_tag, attempt))
        results, conflicts = assess(plan, policy, request, (attempt,))
        return dict(
            receipt=receipt.model_dump(mode="json"),
            artifact=attempt.artifact,
            assessments={
                i.key: results[i.key].model_dump(mode="json")
                for i in plan.claims
                if i.group == p.group_id
            },
            conflicts=[c.model_dump(mode="json") for c in conflicts],
        )
    for r in req.body.receipts:
        require(
            hmac.compare_digest(r.proof, _proof(key, req.turn_tag, r.attempt))
            and r.attempt.plan_id == plan.plan_id
            and r.attempt.pin_id == plan.pin.pin_id
            and r.attempt.runtime_digest == plan.pin.runtime_digest,
            "OBSERVATION_MISMATCH",
        )
    review = review_delivery(
        service.bound, plan, policy, request, tuple(r.attempt for r in req.body.receipts)
    )
    return review.model_dump(mode="json")


class _Turn:
    """Only framing state and a private host key survive between requests."""

    def __init__(self, key: bytes) -> None:
        self.key = key
        self.identity: tuple[str, str, str] | None = None
        self.ids: set[str] = set()
        self.epoch = -1

    def admit(self, req: Envelope, request: PlanInput) -> None:
        fixed = request.model_dump(mode="json", exclude={"snapshot"})
        identity = req.turn_tag, req.policy_digest, sha(canonical(fixed))
        if self.identity is None:
            self.identity = identity
        if identity != self.identity or req.request_id in self.ids or req.epoch < self.epoch:
            raise ValueError("bad sequence")
        self.epoch = req.epoch
        self.ids.add(req.request_id)


def serve_turn(config: Path, path: Path, source: BinaryIO, sink: BinaryIO) -> None:
    """One host pipe, no listeners. EOF or a rejected frame ends this interpreter."""
    turn = _Turn(_key())
    cwd = Path.cwd()
    for _ in range(64):
        line = source.readline(MAX_IPC + 2)
        if not line:
            return
        if not line.endswith(b"\n") or len(line) > MAX_IPC + 1:
            raise ValueError("bad frame")
        # Deliberately reload the binding. Keep no database, snapshot, policy,
        # grant, test output or result cache from a previous dispatch.
        result = dispatch(MemoryService(load(config)), cwd, path, line[:-1], turn=turn)
        sink.write(result + b"\n")
        sink.flush()
        if not json.loads(result).get("ok"):
            return


def dispatch(
    service: MemoryService, cwd: Path, path: Path, raw: bytes, *, turn: _Turn | None = None
) -> bytes:
    header: dict[str, Any] = {"schema": 1}
    try:
        check_json(raw)
        req = ENVELOPE.validate_json(raw)
        header.update(req.model_dump(mode="json", exclude={"body"}, by_alias=True))
        require(service.bound.repo == cwd)
        policy, _ = load_policy(path, cwd, req.policy_digest)
        request = req.body if isinstance(req.body, PlanInput) else req.body.input
        if turn is not None:
            turn.admit(req, request)
        if isinstance(req.body, Refresh):
            request = request.model_copy(update={"snapshot": snapshot(cwd).fingerprint})
        runtime = runtime_identity(cwd, policy)
        plan = build_plan(service, policy, request, req.policy_digest, runtime)
        if isinstance(req, PlanEnvelope):
            body = present_plan(
                plan, policy, req.body if isinstance(req.body, Refresh) else None
            )
        else:
            body = _run(req, service, policy, plan, request, turn.key if turn else _key())
            require(
                snapshot(cwd).fingerprint == request.snapshot
                and service.store.head() == request.revision
                and runtime_identity(cwd, policy) == runtime,
                "REVISION_CONFLICT",
            )
        load_policy(path, cwd, req.policy_digest)
        encoded = canonical({**header, "ok": True, "body": body})
        check_json(encoded)
        return encoded
    except CairnError as err:
        code = (
            "VIEW_DRIFT"
            if err.code in {"REVISION_CONFLICT", "REBASE_REQUIRED", "VERSION_UNRESOLVED"}
            else "OBSERVATION_MISMATCH"
            if err.code == "OBSERVATION_MISMATCH"
            else "RUN_NOT_ALLOWED"
        )
    except _ProbeCancelled:
        code = "CHECK_INCOMPLETE"
    except (ValidationError, ValueError, TypeError, OSError, RecursionError):
        code = "BAD_ENVELOPE"
    return canonical({**header, "ok": False, "error": {"code": code, "retryable": False}})
