"""One CONNECT handshake, required CA and hostname checks, no API request."""

import http.client
import os
import ssl
from urllib.parse import urlsplit

HOST = "api.deepseek.com"
ENDPOINT = f"https://{HOST}/anthropic/v1/messages"
CA = "/etc/ssl/certs/ca-certificates.crt"


def connect():
    if "SSLKEYLOGFILE" in os.environ:
        raise PermissionError("TLS logging forbidden")
    proxy = urlsplit(os.environ["HTTPS_PROXY"])
    if not (
        proxy.scheme == "http"
        and proxy.hostname
        and proxy.port
        and not proxy.username
        and not proxy.password
        and proxy.path in {"", "/"}
        and not proxy.query
        and not proxy.fragment
    ):
        raise PermissionError("Unsupported proxy configuration")
    context = ssl.create_default_context(cafile=CA)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    conn = http.client.HTTPSConnection(proxy.hostname, proxy.port, timeout=10, context=context)
    conn.set_tunnel(HOST, port=443)
    try:
        conn.connect()
        if not (
            conn.sock.version() in ("TLSv1.2", "TLSv1.3")
            and conn.sock.server_hostname == HOST
            and conn.sock.getpeercert()
            and context.check_hostname
            and context.verify_mode == ssl.CERT_REQUIRED
        ):
            raise PermissionError("Unexpected TLS state")
    except BaseException:
        conn.close()
        raise
    return conn


if __name__ == "__main__":
    connection = connect()
    print("Verified", connection.sock.version(), HOST)
    connection.close()
