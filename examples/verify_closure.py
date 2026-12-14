"""Optional host-side postcondition check. Never retry a write in this check."""

from mcp import Client

from cairn.changes import ChangeReceipt
from cairn.models import CodeSnapshot
from cairn.safety import digest


async def verify(params, request, *, code_complete: bool):
    """The host supplies its own completion verdict and submitted request.

    This receipt checker does not evaluate business code or tests.
    """
    if code_complete is not True:
        return {"code": "INCOMPLETE", "memory": "NOT_REQUESTED"}
    outcome = {"code": "COMPLETE", "memory": "MEMORY_CLOSURE_BLOCKED"}
    try:
        async with Client(params, read_timeout_seconds=15) as client:
            fetched = await client.call_tool(
                "change_get", {"idempotency_key": request.idempotency_key}
            )
            latest = await client.call_tool("project_status", {})
            if fetched.is_error or latest.is_error:
                return outcome
            receipt = ChangeReceipt.model_validate(fetched.structured_content)
            status = latest.structured_content
            code = CodeSnapshot.model_validate(status["code_snapshot"])
            if (
                receipt.project_id == request.project_id == status["project_id"]
                and receipt.workspace_id == request.workspace_id == status["workspace_id"]
                and receipt.change_id == request.change_id
                and receipt.key_digest == digest(request.idempotency_key)
                and receipt.payload_hash == digest(request)
                and receipt.code_snapshot.fingerprint
                == request.code_snapshot.fingerprint
                == code.fingerprint
            ):
                return {
                    **outcome,
                    "memory": receipt.durability,
                    "receipt_id": receipt.receipt_id,
                    "knowledge_effect": receipt.knowledge_effect,
                    "projection": receipt.projection_status,
                    "index": receipt.index_status,
                }
    except Exception:
        # The caller can display a safe blocked status even on transport failure.
        return outcome
    return outcome
