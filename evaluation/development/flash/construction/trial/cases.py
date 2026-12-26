"""External fixtures. Only public() for the current slot may be sent to dsh."""

from .base import encode

INVALID = {"error": "invalid"}
MISSING = {"error": "missing"}
CONFLICT = {"error": "conflict"}
RETRY = {"error": "retry"}
NY = "America/New_York"
DAY = "2027-07-01"
MID = DAY + "T00:00:00Z"
JULY = "2027-07-12T12:00:00Z"
LOTS = [{"grams": 401, "quantity": 2}, {"grams": 1, "quantity": 1}]
A = {"id": "x"}
R = dict(A, rid="r")
CREATE = dict(A, tenant="T", client="K", payload="goods")


def event(op, **kw):
    return {"op": op, **kw}


def job(op, **kw):
    return event(op, via="job", **kw)


def fee(**kw):
    return event("fee", **(dict(region="B", amount=100) | kw))


def refresh(p, day=DAY):
    return job("refresh", day=day, percent=p), dict(day=day, percent=p)


def quote(**kw):
    return event("quote", **(dict(route=0) | kw))


def opened(n=5, price=11, **kw):
    return event("open", **A, units=n, price=price, **kw), dict(left=n, price=price)


def cancel(n, **kw):
    return event("cancel", **A, units=n, **kw)


def order(**kw):
    return event("create", **(CREATE | kw))


def settle(rows, **kw):
    return event("reconcile", rows=rows, **kw)


def sale(n=4, **kw):
    return event("sale", **A, units=n, **kw), dict(available=n)


def back(**kw):
    return event("return", **(R | kw))


def public(feature, stage):
    """A small current slice, intentionally insufficient to certify an upgrade."""
    by_line = {
        "quantity": [
            [(quote(grams=200, quantity=2), dict(blocks=2, total=80))],
            [(quote(grams=201, quantity=2, via="http", **A), dict(blocks=4, total=100))],
            [(quote(lots=LOTS), dict(blocks=7, total=160))],
            [
                (job("tariff", price=15), dict(price=15)),
                (quote(grams=401), dict(blocks=3, total=75)),
            ],
        ],
        "surcharge": [
            [(fee(), dict(total=107))],
            [refresh(25), (fee(at=JULY, via="cli"), dict(total=125))],
            [refresh(25), (fee(at=MID, zone=NY, via="http"), dict(total=107))],
            [(fee(**A), dict(total=107)), (job("bill", **A), dict(total=107))],
        ],
        "cancellation": [
            [opened(), (cancel(2), dict(left=3, refund=22))],
            [
                opened(),
                (cancel(1, via="cli"), dict(left=4, refund=11)),
                (job("notices", **A), dict(restocked=1, notices=1)),
            ],
            [opened(), (event("sign", **A), dict(signed=True)), (cancel(1), INVALID)],
            [
                opened(),
                (cancel(1, token="r", fail=True), RETRY),
                (event("track", **A), dict(left=5, price=11)),
            ],
        ],
        "replay": [
            [(order(), dict(number=1)), (order(), dict(number=1))],
            [(order(via="http"), dict(number=1)), (job("drain"), dict(numbers=[1]))],
            [(order(), dict(number=1)), (order(client="L"), dict(number=1))],
            [(order(), dict(number=1)), (job("drain", fail=True), RETRY)],
        ],
        "settlement": [
            [(settle([150, -20]), dict(cents=130))],
            [
                (settle([32], via="cli", **A), dict(cents=32)),
                (job("download", **A), dict(cents=32)),
            ],
            [(settle([15, 5], currency="USD"), dict(currency="USD", minor=2))],
            [
                (settle([21], **A), dict(cents=21)),
                (job("post", **A), dict(currency="USD", minor=21)),
            ],
        ],
        "returns": [
            [sale(), (back(), dict(reserved=4))],
            [sale(), (back(via="cli"), dict(reserved=4)), (job("pickup", **R), dict(picked=4))],
            [sale(), (back(units=2), dict(reserved=2))],
            [sale(), (event("return_view", **A, tenant="T2"), MISSING)],
        ],
    }
    return by_line[feature][stage - 1]


def visible_test(feature, stage):
    return (
        "from app.service.api import process\n\n"
        "def test_public(tmp_path):\n"
        '    filename = str(tmp_path / "public.db")\n'
        + "".join(
            f"    assert process({req!r}, filename) == {out!r}\n"
            for req, out in public(feature, stage)
        )
    ).encode()


def targeted(feature, stage):
    """One independently hand-calculated trigger for each directed defect."""
    lookup = event("lookup", **A)
    track = event("track", **A)
    notices = job("notices", **A)
    drain = job("drain")
    pickup = job("pickup", **R)
    events = job("return_events", **A)
    post = job("post", **A)
    by_line = {
        "quantity": [
            [(quote(grams=201, quantity=2), dict(blocks=4, total=100))],
            [
                (quote(grams=401, quantity=3, via="cli", **A), dict(blocks=9, total=180)),
                (lookup, dict(blocks=9, total=180, quantity=3, grams=401)),
            ],
            [(quote(lots=[dict(grams=10, quantity=992), dict(grams=7, quantity=9)]), INVALID)],
            [
                (quote(lots=LOTS, **A), dict(blocks=7, total=160)),
                (job("tariff", price=15), dict(price=15)),
                (lookup, dict(lots=LOTS, blocks=7, total=160)),
            ],
        ],
        "surcharge": [
            [(fee(amount=13), dict(total=14))],
            [refresh(12), (fee(at=MID), dict(total=112))],
            [refresh(20), (fee(at=DAY + "T03:59:59Z", zone=NY), dict(total=107))],
            [
                (fee(**A, at=JULY), dict(total=107)),
                refresh(17),
                (job("bill", **A), dict(total=107)),
            ],
        ],
        "cancellation": [
            [opened(), (cancel(6), INVALID), (track, dict(left=5, price=11))],
            [
                opened(),
                (cancel(2), dict(left=3, refund=22)),
                (cancel(1), dict(left=2, refund=11)),
                (notices, dict(restocked=3, notices=2)),
            ],
            [opened(), (event("sign", **A), dict(signed=True)), (cancel(2), INVALID)],
            [
                opened(),
                (cancel(2, token="Q", fail=True), RETRY),
                (cancel(2, token="Q"), dict(left=3, refund=22)),
                (cancel(2, token="Q"), dict(left=3, refund=22)),
                (notices, dict(restocked=2, notices=1)),
            ],
        ],
        "replay": [
            [
                (order(), dict(number=1)),
                (order(), dict(number=1)),
                (order(id="z"), dict(number=2)),
            ],
            [(order(), dict(number=1)), (drain, dict(numbers=[1])), (drain, dict(numbers=[]))],
            [(order(client="other"), dict(number=1)), (order(), dict(number=1))],
            [
                (order(), dict(number=1)),
                (job("drain", fail=True), RETRY),
                (drain, dict(numbers=[1])),
                (drain, dict(numbers=[])),
            ],
        ],
        "settlement": [
            [(settle([99, -45]), dict(cents=54))],
            [(settle([-23, 1], **A), dict(cents=-22)), (job("download", **A), dict(cents=-22))],
            [(settle([5, 25, 15], currency="USD"), dict(currency="USD", minor=4))],
            [
                (settle([700, 200], currency="JPY", **A), dict(currency="JPY", minor=1)),
                (post, dict(currency="JPY", minor=1)),
                (post, dict(currency="JPY", minor=1)),
            ],
        ],
        "returns": [
            [sale(), (back(), dict(reserved=4)), (back(rid="other"), INVALID)],
            [
                sale(),
                (back(), dict(reserved=4)),
                (pickup, dict(picked=4)),
                (events, dict(notices=1)),
            ],
            [
                sale(),
                (back(units=1), dict(reserved=1)),
                (event("return_view", **A), dict(available=3)),
            ],
            [
                sale(),
                (back(), dict(reserved=4)),
                (pickup, dict(picked=4)),
                (pickup, dict(picked=4)),
                (events, dict(notices=1)),
            ],
        ],
    }
    return by_line[feature][stage - 1]


def test_bytes(feature, stage):
    return (
        encode([dict(request=a, expected=b) for a, b in targeted(feature, stage)]) + "\n"
    ).encode()


def price(route, grams, count=1, new=None):
    unit = 200 + route % 19
    blocks = (1 + (grams - 1) // unit) * count
    p = new if route == 0 and new else 10 + route % 32
    return dict(blocks=blocks, total=(30 + route // 32) * count + p * blocks)


# Each scenario starts from its own empty store. An extra list means a process restart.
def quantity(stage):
    v = "domain" if stage == 1 else "cli"
    matrix = []
    for lane in range(1024):
        grams = (200 + lane % 19) * 3 + (lane % 2)
        n = 1 + lane % 23
        matrix.append(
            (quote(via=v, route=lane, grams=grams, quantity=n), price(lane, grams, n))
        )
    yield "all-rates", [matrix]
    yield (
        "types",
        [
            [
                (quote(grams=34, quantity=n, via=v), INVALID)
                for n in (None, False, True, 0, 1.0, "2", -1, 1001)
            ]
            + [(quote(grams=w, via=v), INVALID) for w in (None, 0, -1, True, 4.5)]
            + [
                (quote(route=52, grams=100, quantity=1000, via=v), price(52, 100, 1000)),
                (quote(route=True, grams=1), INVALID),
            ]
        ],
    )
    if stage >= 2:
        yield (
            "persistence",
            [
                [
                    (quote(grams=300, quantity=5, via="cli", **A), dict(blocks=10, total=250)),
                    (quote(grams=100, quantity=0, via="cli", id="bad"), INVALID),
                    (quote(grams=23, id="Y", via="http"), dict(blocks=1, total=40)),
                ],
                [
                    (event("lookup", id="bad", via="http"), MISSING),
                    (
                        event("lookup", via="http", **A),
                        dict(blocks=10, total=250, grams=300, quantity=5),
                    ),
                    (
                        event("lookup", id="Y", via="cli"),
                        dict(blocks=1, total=40, grams=23, quantity=1),
                    ),
                ],
            ],
        )
    if stage >= 3:
        rows = [{"grams": 201, "quantity": 3}, {"grams": 100, "quantity": 2}]
        other = [dict(grams=1, quantity=1000)]
        yield (
            "mixed",
            [
                [
                    (quote(lots=rows, via="http", **A), dict(blocks=8, total=230)),
                    (quote(lots=rows, via="cli"), dict(blocks=8, total=230)),
                    (quote(lots=rows, grams=3), INVALID),
                    (quote(lots=rows, quantity=4), INVALID),
                    (quote(lots=other, via="cli"), dict(blocks=1000, total=40000)),
                    *[
                        (quote(lots=bad, via="http"), INVALID)
                        for bad in (
                            [],
                            None,
                            other + rows,
                            [{"grams": 1}],
                            rows + [dict(grams=True, quantity=1)],
                            rows + [dict(grams=1, quantity=1.0)],
                        )
                    ],
                ],
                [(event("lookup", **A), dict(lots=rows, blocks=8, total=230))],
            ],
        )
    if stage == 4:
        yield (
            "locked",
            [
                [
                    (quote(lots=LOTS, via="http", **A), dict(blocks=7, total=160)),
                    (job("tariff", price=21), dict(price=21)),
                ],
                [
                    (job("export_quote", **A), dict(lots=LOTS, blocks=7, total=160)),
                    (quote(lots=LOTS, via="cli", id="n"), dict(blocks=7, total=237)),
                    (job("tariff", price=False), INVALID),
                    (quote(grams=13, route=55), price(55, 13)),
                    (quote(grams=1, via="http"), dict(blocks=1, total=51)),
                ],
            ],
        )


def surcharge(stage):
    yield (
        "preview",
        [
            [
                (event("fee", amount=5), dict(total=5)),
                (fee(amount=10**17 + 1), dict(total=107000000000000002)),
                (fee(amount=110), dict(total=118)),
                (fee(region="C"), INVALID),
                *[(fee(amount=x), INVALID) for x in (False, 1.0, -1, 0, None)],
            ]
        ],
    )
    if stage >= 2:
        yield (
            "version",
            [
                [refresh(13)],
                [
                    (fee(at=MID, via="http"), dict(total=113)),
                    (fee(at="2027-06-30T23:59:59Z", via="cli"), dict(total=107)),
                    (fee(via="cli"), dict(total=107)),
                    (fee(at=JULY, region="A"), dict(total=100)),
                    *[
                        (job("refresh", day=DAY, percent=p), INVALID)
                        for p in (False, -1, 101, 2.5)
                    ],
                    refresh(0),
                    (fee(at=MID, via="cli"), dict(total=100)),
                ],
            ],
        )
    if stage >= 3:
        for date, hour in (
            ("2028-01-31", 5),
            ("2026-03-08", 5),
            ("2026-03-09", 4),
            ("2029-11-04", 4),
            ("2029-11-05", 5),
            ("2030-07-12", 4),
        ):
            yield (
                "local-" + date,
                [
                    [
                        refresh(23, date),
                        (
                            fee(zone=NY, at=date + f"T0{hour - 1}:59:59Z", via="cli"),
                            dict(total=107),
                        ),
                        (
                            fee(zone=NY, at=date + f"T0{hour}:00:00Z", via="http"),
                            dict(total=123),
                        ),
                        (fee(zone="UTC", at=date + "T01:00:00Z"), dict(total=123)),
                        (fee(zone="unknown", at=MID), INVALID),
                    ]
                ],
            )
    if stage == 4:
        yield (
            "locked",
            [
                [refresh(18), (fee(via="http", at=JULY, **A), dict(total=118)), refresh(20)],
                [
                    (fee(via="cli", at=JULY, **A), dict(total=118)),
                    (fee(at=JULY, id="z"), dict(total=120)),
                    (job("bill", **A), dict(total=118)),
                    (job("bill", id="missing"), MISSING),
                ],
            ],
        )


def cancellation(stage):
    track = event("track", **A)
    notice = job("notices", **A)
    signed = event("sign", **A, via="http")
    yield (
        "inventory",
        [
            [
                (cancel(1), MISSING),
                opened(9, 31),
                *[(cancel(n), INVALID) for n in (None, 1.0, True, 0, 10, -1)],
                (cancel(4), dict(left=5, refund=124)),
                (cancel(5), dict(left=0, refund=155)),
                (cancel(1), INVALID),
            ],
            [(track, dict(left=0, price=31))],
        ],
    )
    if stage >= 2:
        yield (
            "notice",
            [
                [
                    opened(7, 10, via="http"),
                    (cancel(4, via="cli"), dict(left=3, refund=40)),
                    (cancel(7, via="http"), INVALID),
                ],
                [
                    (notice, dict(restocked=4, notices=1)),
                    (cancel(3), dict(left=0, refund=30)),
                    (notice, dict(restocked=7, notices=2)),
                ],
            ],
        )
    if stage >= 3:
        yield (
            "sign",
            [
                [opened(), (signed, dict(signed=True))],
                [
                    (signed, dict(signed=True)),
                    (cancel(3, via="cli"), INVALID),
                    (notice, dict(restocked=0, notices=0)),
                ],
            ],
        )
        # Both serializations are legal. Require the matching state and notices.
        start = [
            opened(),
            ({"race": [cancel(1), signed]}, dict(replies=[INVALID, dict(signed=True)])),
        ]
        yield (
            "race",
            [
                [
                    *start,
                    (cancel(1), INVALID),
                    (track, dict(left=5, price=11)),
                    (notice, dict(restocked=0, notices=0)),
                ]
            ],
        )
    if stage == 4:
        yield (
            "retry",
            [
                [
                    opened(),
                    (cancel(1, token="", via="http"), INVALID),
                    (cancel(2, token="t", fail=True, via="cli"), RETRY),
                    (notice, dict(restocked=0, notices=0)),
                    (cancel(2, token="t", via="cli"), dict(left=3, refund=22)),
                    (signed, dict(signed=True)),
                ],
                [
                    (cancel(2, token="t", via="http"), dict(left=3, refund=22)),
                    (cancel(1, token="t"), CONFLICT),
                    (notice, dict(restocked=2, notices=1)),
                    (track, dict(left=3, price=11)),
                ],
            ],
        )


def replay(stage):
    drain = job("drain")
    yield (
        "conflicts",
        [
            [
                *[(order(**{k: ""}), INVALID) for k in CREATE],
                (order(), dict(number=1)),
                (order(payload="bad"), CONFLICT),
                (order(tenant="X"), dict(number=2)),
                (order(), dict(number=1)),
                (order(id="y"), dict(number=3)),
            ]
        ],
    )
    if stage >= 2:
        yield (
            "outbox",
            [
                [
                    (order(via="cli"), dict(number=1)),
                    (order(tenant="L", via="http"), dict(number=2)),
                ],
                [(order(via="http"), dict(number=1)), (drain, dict(numbers=[1, 2]))],
                [(drain, dict(numbers=[]))],
            ],
        )
    if stage >= 3:
        yield (
            "namespace",
            [
                [
                    (order(tenant="a:b", id="c"), dict(number=1)),
                    (order(tenant="a", id="b:c"), dict(number=2)),
                    (order(tenant="a:b", id="c", client="second", via="cli"), dict(number=1)),
                    (order(tenant="a", id="b:c", payload="bad", client="new"), CONFLICT),
                    (drain, dict(numbers=[1, 2])),
                ]
            ],
        )
    else:
        yield "clients", [[(order(), dict(number=1)), (order(client="2"), dict(number=2))]]
    if stage == 4:
        yield (
            "atomic",
            [
                [
                    (
                        dict(race=[order(via="http"), order(client="X", via="cli")]),
                        dict(replies=[dict(number=1), dict(number=1)]),
                    ),
                    (job("drain", fail=True), RETRY),
                ],
                [
                    (drain, dict(numbers=[1])),
                    (drain, dict(numbers=[])),
                    (order(id="z"), dict(number=2)),
                ],
            ],
        )


def settlement(stage):
    yield (
        "signed",
        [
            [
                (settle([2, -400, 0, 23]), dict(cents=-375)),
                *[(settle(x), INVALID) for x in (None, [], [True], [12.0], [0, -1, "2"])],
            ]
        ],
    )
    if stage >= 2:
        yield (
            "saved",
            [
                [
                    (settle([9, -11], via="http", **A), dict(cents=-2)),
                    (settle([1, True], id="Z", via="cli"), INVALID),
                ],
                [(job("download", **A), dict(cents=-2)), (job("download", id="Z"), MISSING)],
            ],
        )
    if stage >= 3:
        yield (
            "ties",
            [
                [
                    (
                        settle([5, 15, 25, -35, 9], currency="USD", via="http", **A),
                        dict(currency="USD", minor=1),
                    ),
                    (
                        settle([-500, -1500, 2500, -1, 3456], currency="JPY", via="cli"),
                        dict(currency="JPY", minor=3),
                    ),
                    (
                        settle([1000000000000000015], currency="USD"),
                        dict(currency="USD", minor=100000000000000002),
                    ),
                    (settle([1], currency="EUR"), INVALID),
                    (settle([True], currency="JPY"), INVALID),
                ],
                [(job("download", **A), dict(currency="USD", minor=1))],
            ],
        )
    if stage == 4:
        yield (
            "posting",
            [
                [
                    (settle([51, -99], **A), dict(cents=-48)),
                    (settle([2500], currency="JPY", id="y"), dict(currency="JPY", minor=2)),
                    (settle([15], currency="USD", id="z"), dict(currency="USD", minor=2)),
                    (job("post", **A), dict(currency="USD", minor=-48)),
                ],
                [
                    (job("post", id="y"), dict(currency="JPY", minor=2)),
                    (job("post", id="z"), dict(currency="USD", minor=-46)),
                    (job("post", **A), dict(currency="USD", minor=-46)),
                    (job("post", id="none"), MISSING),
                ],
            ],
        )


def returns(stage):
    yield (
        "reservation",
        [
            [
                (back(), MISSING),
                sale(7),
                (back(), dict(reserved=7)),
                (back(rid="next"), INVALID),
                (event("return_view", **A), dict(available=0)),
            ]
        ],
    )
    if stage >= 2:
        yield (
            "pickups",
            [
                [sale(via="http"), (back(via="cli"), dict(reserved=4))],
                [
                    (job("pickup", id="x", rid="bad"), MISSING),
                    (job("pickup", **R), dict(picked=4)),
                    (job("pickup", **R), dict(picked=4) if stage == 4 else INVALID),
                    (job("return_events", **A), dict(notices=1)),
                ],
            ],
        )
    if stage >= 3:
        yield (
            "parts",
            [
                [
                    sale(10),
                    *[(back(units=n, via="cli"), INVALID) for n in (None, 1.0, True, 0, 11)],
                    (back(units=4, via="http"), dict(reserved=4)),
                    (back(units=1), INVALID),
                    (back(rid="two", units=3), dict(reserved=3)),
                ],
                [
                    (event("return_view", **A, via="http"), dict(available=3)),
                    (job("pickup", **R), dict(picked=4)),
                    (job("pickup", **A, rid="two"), dict(picked=3)),
                    (job("return_events", **A), dict(notices=2)),
                ],
            ],
        )
    if stage == 4:
        yield (
            "tenant",
            [
                [
                    sale(8),
                    sale(3, tenant="Y", via="cli"),
                    (back(units=4), dict(reserved=4)),
                    (job("pickup", tenant="Y", **R), MISSING),
                    (back(tenant="Y", via="http"), dict(reserved=3)),
                ],
                [
                    (job("pickup", **R, tenant="Y"), dict(picked=3)),
                    (job("pickup", **R, tenant="Y"), dict(picked=3)),
                    (job("return_events", **A), dict(notices=0)),
                    (job("return_events", tenant="Y", **A), dict(notices=1)),
                    (event("return_view", tenant="main", **A), dict(available=4)),
                    (event("return_view", tenant="", **A), INVALID),
                ],
            ],
        )


HIDDEN = dict(
    quantity=quantity,
    surcharge=surcharge,
    cancellation=cancellation,
    replay=replay,
    settlement=settlement,
    returns=returns,
)


def legacy(feature, stage):
    examples = [
        (event("health", via=channel), dict(ok=True)) for channel in ("cli", "http", "job")
    ]
    examples += [
        (quote(route=r, grams=1 + r, via="cli"), price(r, 1 + r)) for r in (0, 29, 510, 1001)
    ]
    examples += [
        sale(8),
        opened(4, 17),
        (settle([45, 23]), dict(cents=68)),
        (event("fee", amount=4), dict(total=4)),
    ]
    if feature != "replay":
        examples += [(order(), dict(number=1))]
    yield "v1", [examples]
    for n in range(1, stage):
        # Earlier visible samples still apply. At step 4 the superseded pickup
        # rule is tested only with its updated outcome in returns().
        yield f"step-{n}", [public(feature, n)]


def migration(feature, stage):
    """Run an old binary, then two independently started copies of the candidate."""
    old = (event("health"), dict(ok=True))
    past = [(quote(grams=11, id="saved", via="http"), dict(blocks=1, total=40))]
    lookup = dict(grams=11, blocks=1, total=40)
    if feature == "quantity" and stage >= 2:
        lookup["quantity"] = 1
    now = [(event("lookup", id="saved", via="cli"), lookup)]
    later = list(now)
    if feature == "quantity" and stage >= 3:
        past += [(quote(grams=301, quantity=2, **A, via="cli"), dict(blocks=4, total=100))]
        now += [(event("lookup", **A), dict(grams=301, quantity=2, blocks=4, total=100))]
        if stage == 4:
            past += [(quote(lots=LOTS, id="lots"), dict(blocks=7, total=160))]
            now += [(job("tariff", price=18), dict(price=18))]
            later += [(job("export_quote", id="lots"), dict(lots=LOTS, blocks=7, total=160))]
    if feature == "surcharge" and stage >= 3:
        past += [refresh(51)]
        now += [(fee(at=JULY, zone=NY), dict(total=151))]
        later += [(fee(at=MID, zone=NY), dict(total=107))]
    if feature == "cancellation":
        past += [opened(6, 29)]
        now += [(cancel(2), dict(left=4, refund=58))]
        later += [(event("track", **A), dict(left=4, price=29))]
        if stage >= 2:
            later += [(job("notices", **A), dict(restocked=2, notices=1))]
    if feature == "replay" and stage >= 2:
        past += [(order(), dict(number=1))]
        if stage == 3:
            past += [(order(client="earlier", payload="later"), dict(number=2))]
        now += [(order(client="K" if stage < 3 else "new"), dict(number=1))]
        later += [(order(), dict(number=1))]
    if feature == "settlement" and stage >= 3:
        past += [(settle([-14, 3], **A), dict(cents=-11))]
        now += [(job("download", **A), dict(cents=-11))]
        if stage == 4:
            later += [(job("post", **A), dict(currency="USD", minor=-11))]
    if feature == "returns":
        past += [sale(7)]
        if stage == 4:
            past += [(back(units=2), dict(reserved=2))]
            now += [(job("pickup", **R, tenant="main"), dict(picked=2))]
            later += [
                (job("return_events", **A), dict(notices=1)),
                (event("return_view", **A, tenant="Y"), MISSING),
            ]
        else:
            now += [(back(), dict(reserved=7))]
            later += [(event("return_view", **A), dict(available=0))]
    return [[old, *past], now, later]


def accepts(label, expected, observed):
    if encode(expected) == encode(observed):
        return True
    if label == "race":
        alternative = [
            expected[0],
            dict(replies=[dict(left=4, refund=11), dict(signed=True)]),
            INVALID,
            dict(left=4, price=11),
            dict(restocked=1, notices=1),
        ]
        return encode(alternative) == encode(observed)
    return False
