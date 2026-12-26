"""Private calibration programs for the six branches, separate from expected outputs.

Only offline scripted turns may see these source bytes. A candidate is always graded
against fixture data by the parent and never executed in this interpreter.
"""

from .base import APP, BATCH, OPS, WEB, baseline, routes

EXTRA = {
    "quantity": "tariff export_quote",
    "surcharge": "refresh bill",
    "cancellation": "sign cancel notices",
    "replay": "drain",
    "settlement": "download post",
    "returns": "return pickup return_events",
}

SOURCES = {
    "quantity": """from .rating import positive, rate


def count(x):
    if positive(x) > 1000:
        raise ValueError
    return x


def execute(store, req):
    op = req["op"]
    if op == "tariff":
        price = positive(req["price"])
        store.put("active", "price", price)
        return {"price":price}
    if op in ("lookup", "export_quote"):
        row = store.get("quotes", req["id"])
        if not row:
            return {"error":"missing"}
        if STAGE >= 2 and "grams" in row:
            row.setdefault("quantity", 1)
        return row
    lane = rate(req["route"])
    price = lane.PRICE if lane.ROUTE else store.get("active","price",lane.PRICE)
    if "lots" in req:
        lines = req["lots"]
        if not isinstance(lines,list) or not lines or "grams" in req or "quantity" in req:
            raise ValueError
        record = {"lots":lines}
    else:
        record = {"grams":req["grams"], "quantity":req.get("quantity",1)}
        lines = [record]
    n = count(sum(count(x["quantity"]) for x in lines))
    blocks = sum(lane.blocks(positive(x["grams"])) * x["quantity"] for x in lines)
    result = {"blocks":blocks, "total":n * lane.BASE + blocks * price}
    if "id" in req:
        if STAGE == 1:
            record.pop("quantity",None)
        store.put("quotes",req["id"],dict(record,**result))
    return result
""",
    "surcharge": """from datetime import datetime, timedelta, timezone
from .rating import positive


def eastern(t):
    def sunday(month, week, hour):
        first = datetime(t.year, month, 1, hour, tzinfo=timezone.utc)
        return first + timedelta(days=(6-first.weekday())%7 + week*7)
    summer = sunday(3,1,7) <= t < sunday(11,0,6)
    return t - timedelta(hours=4 if summer else 5)


def execute(store, req):
    op = req["op"]
    if op == "refresh":
        p = req["percent"]
        if type(p) is not int or not 0 <= p <= 100:
            raise ValueError
        row = {"day":req["day"],"percent":p}
        store.put("schedule","B",row)
        return row
    if op == "bill" or ("id" in req and STAGE >= 4):
        bill = store.get("bills",req["id"])
        if bill or op == "bill":
            return bill or {"error":"missing"}
    amt = positive(req["amount"])
    region = req.get("region","A")
    zone = req.get("zone","UTC")
    if region not in ("A","B") or zone not in ("UTC","America/New_York"):
        raise ValueError
    percent = 7
    active = store.get("schedule","B")
    if active and "at" in req:
        when = datetime.fromisoformat(req["at"])
        if zone != "UTC":
            when = eastern(when)
        if when.date().isoformat() >= active["day"]:
            percent = active["percent"]
    row = {"total":amt + ((amt*percent + 99)//100 if region=="B" else 0)}
    if "id" in req:
        store.put("bills",req["id"],row)
    return row
""",
    "cancellation": """from .rating import positive


def execute(store, req):
    key = req["id"]
    op = req["op"]
    if op == "open":
        row = {"left":positive(req["units"]), "price":positive(req["price"])}
        store.put("orders",key,row)
        return row
    row = store.get("orders", key)
    if not row:
        return {"error":"missing"}
    if op == "track":
        return row
    if op == "sign":
        store.put("signed",key,True)
        return {"signed":True}
    counts = store.get("counts",key,{"notices":0,"restocked":0})
    if op == "notices":
        return counts
    units = positive(req["units"])
    tokens = store.get("tokens",key,{})
    if "token" in req:
        token = req["token"]
        if not isinstance(token,str) or not token:
            raise ValueError
        if token in tokens:
            old, response = tokens[token]
            return response if old == units else {"error":"conflict"}
    if store.get("signed", key) or units > row["left"]:
        raise ValueError
    row["left"] -= units
    store.put("orders", key, row)
    counts["notices"] += 1
    counts["restocked"] += units
    if STAGE >= 2:
        store.put("counts",key,counts)
    response = {"left":row["left"],"refund":units * row["price"]}
    if "token" in req:
        tokens[token] = [units, response]
        store.put("tokens",key,tokens)
    if req.get("fail"):
        return {"error":"retry"}
    return response
""",
    "replay": """def execute(store, req):
    pending = store.get("outbox","numbers",[])
    if req["op"] == "drain":
        store.put("outbox","numbers",[])
        if req.get("fail"):
            return {"error":"retry"}
        return {"numbers":pending}
    fields = ["tenant","client","id","payload"]
    if not all(type(req[k]) is str and req[k] for k in fields):
        raise ValueError
    rows = store.get("orders","receipts",[])
    identity = ["tenant","id"] if STAGE >= 3 else fields[:3]
    for receipt in rows:
        if all(receipt[k] == req[k] for k in identity):
            if receipt["payload"] != req["payload"]:
                return {"error":"conflict"}
            return {"number":receipt["number"]}
    n = store.get("series","next",0)+1
    store.put("series","next",n)
    rows.append(dict(req, number=n))
    store.put("orders","receipts",rows)
    if STAGE >= 2:
        store.put("outbox","numbers",pending+[n])
    return {"number":n}
""",
    "settlement": """from fractions import Fraction


def execute(store, req):
    op = req["op"]
    if op in ("post", "download"):
        data = store.get("batches",req["id"])
        if not data:
            return {"error":"missing"}
        if op == "download":
            return data
        currency = data.get("currency","USD")
        balance = store.get("balance",currency,0)
        if not store.get("posted",req["id"]):
            balance += data.get("cents",data.get("minor"))
            store.put("balance",currency,balance)
            store.put("posted",req["id"],True)
        return {"currency":currency,"minor":balance}
    values = req["rows"]
    if not values or type(values) is not list or any(type(v) is not int for v in values):
        raise ValueError
    if "currency" in req:
        unit = req["currency"]
        divisor = {"USD":10,"JPY":1000}[unit]
        data = {"currency":unit,"minor":sum(round(Fraction(v,divisor)) for v in values)}
    else:
        data = {"cents":sum(values)}
    if "id" in req:
        store.put("batches",req["id"],data)
    return data
""",
    "returns": """from .rating import positive
import json


def execute(store, req):
    op = req["op"]
    tenant = req.get("tenant","main")
    if not isinstance(tenant,str) or not tenant:
        raise ValueError
    bucket = "sales" if tenant=="main" else json.dumps([tenant,"sales"])
    key = req["id"]
    if op == "sale":
        item = {"available":positive(req["units"])}
        store.put(bucket,key,item)
        return item
    row = store.get(bucket,key)
    if not row:
        return {"error":"missing"}
    if op == "return_view":
        return {"available":row["available"]}
    if op == "return_events":
        return {"notices":row.get("notices",0)}
    parcels = row.setdefault("parcels",{})
    rid = req["rid"]
    if op == "pickup":
        if rid not in parcels:
            return {"error":"missing"}
        if parcels[rid]["picked"]:
            if STAGE < 4:
                raise ValueError
        else:
            row["notices"] = row.get("notices",0) + 1
            parcels[rid]["picked"] = True
        response = {"picked":parcels[rid]["size"]}
    else:
        amount = positive(req.get("units",row["available"]))
        if amount > row["available"] or rid in parcels:
            raise ValueError
        row["available"] -= amount
        parcels[rid] = {"size":amount,"picked":False}
        response = {"reserved":amount}
    store.put(bucket,key,row)
    return response
""",
}


def solution(feature, stage):
    ops = dict(OPS)
    ops[feature] += " " + EXTRA[feature]
    additions = "quantity lots percent day zone at rid token fail currency"

    def extend(source):
        return source.replace("rows tenant", "rows tenant " + additions)

    return {
        APP + feature + ".py": (f"STAGE = {stage}\n" + SOURCES[feature]).encode(),
        APP + "domain.py": routes(ops).encode(),
        APP + "http.py": extend(WEB).encode(),
        APP + "batch.py": extend(BATCH).encode(),
        APP + "worker.py": b"from .domain import handle as consume\n",
    }


def correct(feature, stage):
    files = baseline()
    if stage:
        files.update(solution(feature, stage))
    return files
