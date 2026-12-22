"""Only stable codes and bounded, public messages cross process boundaries."""

from uuid import uuid4

_MESSAGES = {
    "PROJECT_NOT_BOUND": "Register the repository and workspace first.",
    "SCOPE_DENIED": "The requested operation is outside this binding.",
    "VERSION_UNRESOLVED": "A version could not be verified.",
    "REBASE_REQUIRED": "Review and explicitly rebase this workspace.",
    "REVISION_CONFLICT": "Read the current revision before retrying.",
    "IDEMPOTENCY_KEY_REUSED": "This request identity has different content.",
    "SOURCE_UNVERIFIED": "A referenced source or its digest does not match.",
    "PROPOSAL_REQUIRED": "This operation requires a reviewed proposal.",
    "MEMORY_NOT_READY": "The authoritative view is unavailable. Check the service.",
    "SECRET_DETECTED": "Remove sensitive content before submitting.",
    "INVALID_REQUEST": "Check the request against its schema.",
    "NOT_FOUND": "No visible object matches this request.",
    "LIFECYCLE_CONFLICT": "Replacement history is inconsistent or exceeds the safety limit.",
    "WIKI_UNAVAILABLE": "Navigation exceeds the local rendering limit.",
    "WIKI_STALE": "Review the Wiki page against its current record and source dependencies.",
    "CURSOR_EXPIRED": "Restart this query against the current snapshot.",
    "NOT_IMPLEMENTED": "This capability is unavailable.",
    "ATLASRAG_MAINTENANCE": "The evidence index is in maintenance.",
    "INDEX_UNAVAILABLE": "Check the local evidence adapter and its dedicated stores.",
    "MANDATORY_CONTEXT_OVERFLOW": "Read all mandatory pages before proceeding.",
    "ARCHIVE_CORRUPT": "Integrity check failed. Use a verified archive.",
    "ARCHIVE_STORAGE_FULL": "Free storage space, then retry the pinned job.",
}


class CairnError(Exception):
    def __init__(self, code: str, *, retryable: bool = False) -> None:
        self.code = code
        self.retryable = retryable
        self.trace_id = uuid4().hex
        super().__init__(code)

    def public(self) -> dict[str, object]:
        return {
            "error_code": self.code,
            "safe_message": _MESSAGES.get(self.code, "Operation could not be completed."),
            "trace_id": self.trace_id,
            "retryable": self.retryable,
        }


def require(condition: object, code: str = "SCOPE_DENIED") -> None:
    if not condition:
        raise CairnError(code)
