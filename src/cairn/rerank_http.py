"""Single HTTP attempt in a disposable, stdlib-only process.

Invoked via an anonymous pipe with a hard parent deadline. No credentials in
process arguments, environment, diagnostics or an intermediate file.
"""

import http.client
import json
import ssl
import sys
from contextlib import closing

HOST = "api.deepseek.com"
MAX_RESPONSE = 65536


def post(key: str, timeout: int, body: bytes) -> tuple[str, bytes]:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    with closing(http.client.HTTPSConnection(HOST, timeout=timeout, context=context)) as client:
        client.request(
            "POST",
            "/chat/completions",
            body,
            {"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        )
        response = client.getresponse()
        if response.status != 200:
            return "HTTP", b""
        return "OK", response.read(MAX_RESPONSE + 1)


def main() -> None:
    try:
        key, timeout = json.loads(sys.stdin.buffer.readline(32768))
        status, data = post(key, timeout, sys.stdin.buffer.read(24577))
    except TimeoutError:
        status, data = "TIMEOUT", b""
    except (OSError, http.client.HTTPException, ValueError, TypeError):
        status, data = "NETWORK", b""
    sys.stdout.buffer.write(status.encode("ascii") + b" " + data)


if __name__ == "__main__":
    main()
