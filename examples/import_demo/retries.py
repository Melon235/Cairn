"""F2. Retry once if the caller lost the response to a committed import."""

from collections.abc import Callable


def retry_once(send: Callable[[str, bytes], int], batch_id: str, payload: bytes) -> int:
    try:
        return send(batch_id, payload)
    except TimeoutError:
        return send(batch_id, payload)
