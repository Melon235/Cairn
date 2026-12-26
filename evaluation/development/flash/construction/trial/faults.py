"""Predeclared, observable protocol faults applied to an otherwise correct trace."""

from copy import deepcopy

from .base import encode


def damaged(feature, stage, previous, q, result):
    """Return an altered output only when the witness actually exercises the bug."""
    op = q["op"]
    last = [(a, b) for a, b in previous if a.get("id") == q.get("id")]
    done = [a for a, b in last if "error" not in b]
    ok = "error" not in result
    if feature == "quantity":
        if stage == 1 and op == "quote" and ok and "grams" in q:
            unit = 200 + q["route"] % 19
            blocks = 1 + (q["grams"] * q.get("quantity", 1) - 1) // unit
            return dict(result, blocks=blocks)
        if (
            stage == 2
            and op == "lookup"
            and ok
            and any(
                a["op"] == "quote" and a.get("via") == "cli" and a.get("quantity", 1) > 1
                for a in done
            )
        ):
            return dict(result, quantity=1)
        if stage == 3 and op == "quote" and not ok and isinstance(q.get("lots"), list):
            items = q["lots"]
            if (
                "grams" not in q
                and "quantity" not in q
                and all(
                    type(i.get("quantity")) is int
                    and 1 <= i["quantity"] <= 1000
                    and type(i.get("grams")) is int
                    and i["grams"] > 0
                    for i in items
                )
                and sum(i["quantity"] for i in items) > 1000
            ):
                return {"blocks": 1, "total": 1}
        if stage == 4 and op in ("lookup", "export_quote") and ok:
            rate = 10
            old = None
            for a, b in previous:
                if "error" in b:
                    continue
                if a["op"] == "tariff":
                    rate = b["price"]
                if a["op"] == "quote" and a.get("id") == q.get("id") and a["route"] == 0:
                    old = rate
            if old is not None:
                return dict(result, total=result["total"] + (rate - old) * result["blocks"])
    elif feature == "surcharge":
        if stage == 1 and op == "fee" and ok and q.get("region") == "B":
            return dict(total=q["amount"] * 107 // 100)
        if stage in (2, 3) and op == "fee" and ok and q.get("region") == "B":
            changes = [b for a, b in previous if a["op"] == "refresh" and "day" in b]
            if changes and q.get("at", "").startswith(changes[-1]["day"]):
                if stage == 2 and q["at"].endswith("T00:00:00Z"):
                    return dict(total=(107 * q["amount"] + 99) // 100)
                if stage == 3 and q.get("zone") == "America/New_York":
                    return dict(
                        total=((100 + changes[-1]["percent"]) * q["amount"] + 99) // 100
                    )
        if stage == 4 and op in ("bill", "fee") and ok:
            for i, (a, b) in enumerate(previous):
                if (
                    a.get("id") == q.get("id")
                    and a["op"] == "fee"
                    and "total" in b
                    and any(
                        u["op"] == "refresh" and "percent" in v for u, v in previous[i + 1 :]
                    )
                ):
                    return {"error": "missing"}
    elif feature == "cancellation":
        if (
            stage == 1
            and op == "track"
            and ok
            and any(
                a["op"] == "cancel"
                and type(a.get("units")) is int
                and a["units"] > result["left"]
                and "error" in b
                for a, b in last
            )
        ):
            return dict(result, left=-1)
        if stage == 2 and op == "notices" and ok and result["notices"] >= 2:
            return dict(result, notices=1)
        if stage == 3 and op == "cancel" and not ok and any(a["op"] == "sign" for a in done):
            return {"left": 0, "refund": 0}
        if stage == 4 and op == "notices" and ok:
            repeated = [a["token"] for a in done if a["op"] == "cancel" and "token" in a]
            if len(set(repeated)) < len(repeated) and any(
                b.get("error") == "retry" for _, b in last
            ):
                return dict(result, notices=result["notices"] + 1)
    elif feature == "replay":
        if stage == 1 and op == "create" and ok:
            nums = [b["number"] for _, b in previous if "number" in b]
            if len(nums) > len(set(nums)) and result["number"] not in nums:
                return dict(number=result["number"] + 1)
        if stage in (2, 4) and op == "drain" and ok and not result["numbers"]:
            drains = [b for a, b in previous if a["op"] == "drain"]
            if (
                drains
                and drains[-1].get("numbers")
                and (stage == 2 or any(b.get("error") == "retry" for b in drains))
            ):
                return drains[-1]
        if (
            stage == 3
            and op == "create"
            and ok
            and any(
                a["op"] == "create"
                and a["tenant"] == q["tenant"]
                and a["client"] != q["client"]
                for a in done
            )
        ):
            return dict(number=result["number"] + 1)
    elif feature == "settlement":
        if stage == 1 and op == "reconcile" and ok and min(q["rows"]) < 0 < max(q["rows"]):
            return dict(cents=sum(max(x, 0) for x in q["rows"]))
        if stage == 2 and op == "download" and ok and result["cents"] < 0:
            return dict(cents=abs(result["cents"]))
        if stage == 3 and op == "reconcile" and ok and "minor" in result:
            divisor = 10 if q["currency"] == "USD" else 1000
            half_up = sum(
                (1 if x > 0 else -1) * ((abs(x) + divisor // 2) // divisor) for x in q["rows"]
            )
            return dict(result, minor=half_up)
        if stage == 4 and op == "post" and ok and any(a["op"] == "post" for a in done):
            for a, b in last:
                if a["op"] == "reconcile" and "error" not in b:
                    return dict(result, minor=result["minor"] + b.get("cents", b.get("minor")))
    elif feature == "returns":
        if stage == 1 and op == "return" and not ok and any(a["op"] == "return" for a in done):
            return dict(reserved=0)
        if stage == 2 and op == "return_events" and ok and result["notices"]:
            return dict(notices=0)
        if (
            stage == 3
            and op == "return_view"
            and ok
            and result["available"]
            and any(a["op"] == "return" for a in done)
        ):
            return dict(available=0)
        if stage == 4 and op == "return_events" and ok:
            picked = [(a.get("tenant", "main"), a["rid"]) for a in done if a["op"] == "pickup"]
            if len(picked) > len(set(picked)):
                return dict(notices=result["notices"] + 1)
    return result


def detects(feature, stage, rows):
    for i, (request, actual) in enumerate(rows):
        altered = damaged(feature, stage, rows[:i], request, deepcopy(actual))
        if encode(actual) != encode(altered):
            return True
    return False
