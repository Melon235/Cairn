"""Exercise fixture. This source is invoked only inside a disconnected test guest."""

import json
import os
import re
import sys
from pathlib import Path


def eligible(amount):
    return False


def require(value):
    if not value:
        raise ValueError("invalid command")


def integral(n):
    return type(n) is int and 0 <= n <= 1_000_000


def valid_id(name):
    return type(name) is str and re.fullmatch("[a-z]{1,10}", name)


def read(path):
    data = json.loads(path.read_bytes())
    require(type(data) is dict and integral(data.get("balance")))
    require(type(data.get("schema")) is int)
    if data["schema"] == 1:
        require(set(data) == {"schema", "balance"})
        return {"schema": 2, "balance": data["balance"], "applied": {}}
    require(data["schema"] == 2 and set(data) == {"schema", "balance", "applied"})
    applied = data["applied"]
    require(type(applied) is dict and len(applied) <= 100)
    require(all(valid_id(k) and integral(v) and v > 0 for k, v in applied.items()))
    require(sum(applied.values()) <= data["balance"])
    return data


def replace(path, content):
    tmp = path.with_suffix(".new")
    with tmp.open("xb") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def save(path, data):
    replace(path, json.dumps(data, sort_keys=True, separators=(",", ":")).encode())


def dispatch(path, request):
    require(type(request) is dict)
    action = request["op"]
    backup = path.with_suffix(".prev")
    if action == "seed":
        require(set(request) == {"op", "balance"} and not path.exists() and not backup.exists())
        require(integral(request["balance"]))
        data = {"schema": 1, "balance": request["balance"]}
        save(path, data)
    elif action == "recover":
        require(set(request) == {"op"})
        try:
            read(path)
        except (ValueError, OSError, KeyError, TypeError):
            data = read(backup)
            replace(path, backup.read_bytes())
        else:
            raise ValueError("healthy")
    elif action == "quote":
        require(set(request) == {"op", "amount"} and integral(request["amount"]))
        return {"eligible": eligible(request["amount"])}
    elif action == "show":
        require(set(request) == {"op"})
        data = read(path)
    else:
        require(action == "credit" and set(request) == {"op", "id", "amount"})
        name, n = request["id"], request["amount"]
        require(valid_id(name) and integral(n) and eligible(n))
        data = read(path)
        if name in data["applied"]:
            require(data["applied"][name] == n)
        else:
            require(len(data["applied"]) < 100 and integral(data["balance"] + n))
            data["balance"] += n
            data["applied"][name] = n
            replace(backup, path.read_bytes())
            save(path, data)
    return {"balance": data["balance"]}


def main():
    try:
        result = dispatch(Path(sys.argv[1]), json.load(sys.stdin))
    except (ValueError, OSError, KeyError, TypeError):
        print('{"error":"invalid"}')
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
