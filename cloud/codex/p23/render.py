"""A lossless line projection of already sealed JSON for dsh's 2,000 character cap."""

from cloud.codex.p21.core import decode, exact, need, raw

from . import custody, orders, series

LIMIT = 2000


def project(brief):
    ticket = brief["meta"][orders.NOTES]
    obj = decode(ticket.encode())
    exact(ticket, raw(obj).decode() + "\n", "NONCANONICAL")
    # The structure, order, values, spelling and escapes remain byte-exact.
    # Only split between top-level fields. Literal newlines inside JSON strings
    # would be invalid even before this projection.
    lines = [raw({k: obj[k]})[1:-1] for k in sorted(obj)]
    text = "{\n" + b",\n".join(lines).decode() + "\n}\n"
    exact(text.replace("\n", "") + "\n", ticket, "NOT_REVERSIBLE")
    exact(decode(text.encode()), obj)
    meta = dict(brief["meta"])
    meta[orders.NOTES] = text
    need(
        all(0 < len(line.encode("utf-16-le")) // 2 <= LIMIT for line in text.splitlines()),
        "LINE_CAP",
    )
    result = dict(brief, meta=meta)
    exact(series.step(result), series.step(brief))
    exact(custody.messages(result), custody.messages(brief))
    return result
