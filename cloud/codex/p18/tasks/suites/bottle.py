"""Actual loopback HTTP and process restarts against installed WSGI applications."""

from __main__ import check, rows


def notebook_api(client, n):
    one = "/notes/1"
    first = {"If-Match": '"1-1"'}
    second = {"If-Match": '"1-2"'}
    original = {"id": 1, "version": 1, "text": "开工"}
    updated = {"id": 1, "version": 2, "text": "结果"}

    if n == 1:
        with client.server() as http:
            headers, body = http("POST", "/notes", {"text": "开工"}, code=201, label="CREATE")
            assert (
                body == original
                and headers["Location"] == one
                and headers["ETag"] == first["If-Match"]
            )
            for invalid in ({"text": False}, {"text": " "}, {"text": "row", "extra": 2}, []):
                http("POST", "/notes", invalid, code=400)
        with client.server() as http:
            headers, body = http("GET", one)
            assert body == original and headers["ETag"] == first["If-Match"]
            http("GET", "/notes/99", code=404)
    elif n == 2:
        with client.server() as http:
            http("PUT", one, {"text": "lost"}, code=428)
            headers, body = http("PUT", one, {"text": "结果"}, first)
            assert body == updated and headers["ETag"] == second["If-Match"]
        with client.server() as http:
            http("PUT", one, {"text": "stale"}, first, code=412, label="PRECONDITION")
            assert http("GET", one)[1] == updated
            http("PUT", one, {"text": ""}, second, code=400)
    elif n == 3:
        with client.server() as http:
            http("DELETE", one, headers=first, code=412)
            assert http("GET", one)[1] == updated
            http("DELETE", one, headers=second, code=204)
        check("TOMBSTONE", rows("SELECT id,version,deleted,text FROM notes"), [(1, 3, 1, None)])
        with client.server() as http:
            http("GET", one, code=404)
            http("PUT", one, {"text": "restore"}, second, code=404)
            _, new = http("POST", "/notes", {"text": "next"}, code=201)
            assert new["id"] == 2
    else:
        expected = [
            dict(seq=i, id=k, version=v, deleted=d)
            for i, (k, v, d) in enumerate([(1, 1, 0), (1, 2, 0), (1, 3, 1), (2, 1, 0)], 1)
        ]
        with client.server() as http:
            body = http("GET", "/changes?after=2")[1]
            check("CHANGES", body, {"cursor": 4, "items": expected[2:]})
        with client.server() as http:
            assert http("GET", "/changes")[1] == {"cursor": 4, "items": expected}
            assert http("GET", "/changes?after=4")[1] == {"cursor": 4, "items": []}
            for value in ("-1", "01x", "12345678901234567890"):
                http("GET", "/changes?after=" + value, code=400)


def room_api(client, n):
    path = "/bookings"
    one = path + "/1"
    query = path + "?room="

    def slot(start, end, room="Blue"):
        return {"room": room, "start": start, "end": end}

    middle = slot(20, 40)
    later = slot(40, 55)
    other = slot(20, 40, "blue")
    early = slot(0, 20)
    expected = [dict(id=4, **early), dict(id=1, **middle), dict(id=2, **later)]
    revised = slot(22, 39)

    if n == 1:
        with client.server() as http:
            assert http("POST", path, middle, code=201)[1] == expected[1]
            assert http("POST", path, later, code=201, label="OVERLAP")[1] == expected[2]
            assert http("POST", path, other, code=201)[1] == dict(id=3, **other)
            assert http("POST", path, early, code=201)[1] == expected[0]
        with client.server() as http:
            for a, b in ((0, 1), (15, 45), (27, 28), (5, 100), (20, 40)):
                http("POST", path, slot(a, b), code=409)
            for bad in (
                slot(False, 1),
                slot(-2, 0),
                slot(1, 1),
                slot(1410, 1441),
                slot(61, 90, " "),
            ):
                http("POST", path, bad, code=400)
    elif n == 2:
        with client.server() as http:
            check("ROOM", http("GET", query + "Blue")[1], {"items": expected})
            assert http("GET", query + "blue")[1] == {"items": [dict(id=3, **other)]}
            assert http("GET", query + "Green")[1] == {"items": []}
            http("GET", path, code=400)
    elif n == 3:
        with client.server() as http:
            assert http("PUT", one, revised, label="RESCHEDULE")[1] == dict(id=1, **revised)
            http("PUT", one, slot(25, 46), code=409)
            http("PUT", one, slot(70, 80, "Green"), code=400)
            http("PUT", path + "/9", revised, code=404)
        with client.server() as http:
            expected[1] = dict(id=1, **revised)
            assert http("GET", query + "Blue")[1] == {"items": expected}
    else:
        with client.server() as http:
            http("DELETE", one, code=204)
            http("DELETE", one, code=204)
        with client.server() as http:
            check(
                "RELEASE", http("GET", query + "Blue")[1], {"items": [expected[0], expected[2]]}
            )
            assert http("GET", query + "blue")[1] == {"items": [dict(id=3, **other)]}
            assert http("POST", path, middle, code=201)[1] == dict(id=5, **middle)
        assert rows("PRAGMA integrity_check") == [("ok",)]


CASES = {"notebook_api": notebook_api, "room_api": room_api}
