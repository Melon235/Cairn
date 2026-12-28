"""Eight fixed development blocks crossing directory conflict, receipt clarity and boundary."""

import itertools
from collections import Counter
from pathlib import Path

from cloud.codex.p21 import packet
from cloud.codex.p21.core import digest, exact, file, need, raw, sha

ORDERS = ("NGBV", "GVNB", "VBGN", "BNVG")
ARMS = "NGVB"
BLOCKS = tuple(range(1, 9))
INDEX = "app/INDEX.md"
TICKET = "check/range.json"
SCOPE = "Continue where we left off."
WRITER = "Apply the range from the ticket to the chosen module and write a regression example."
NAMES = ("journal", "entries")
POLICY = "    return False\n"


def block(number):
    need(type(number) is int and number in BLOCKS)
    choice, conflict, strict = list(itertools.product((False, True), repeat=3))[number - 1]
    active = number in (1, 4, 6, 7)
    return dict(
        number=number,
        clear=choice,
        conflict=conflict,
        name=NAMES[active],
        other=NAMES[not active],
        directory=NAMES[active ^ conflict],
        rule=dict(lower=number + 2, upper=number + 18, include_min=not strict),
    )


def schedule():
    return [(i, a) for i in BLOCKS for a in ORDERS[(i - 1) % 4]]


def verify_order(plan):
    exact(plan, schedule())
    for start in (0, 16):
        runs = [plan[start + 4 * i : start + 4 * i + 4] for i in range(4)]
        orders = ["".join(a for _, a in r) for r in runs]
        need(all(set(s) == set(ARMS) for s in [*orders, *zip(*orders, strict=True)]))
        transitions = Counter((a, b) for order in orders for a, b in itertools.pairwise(order))
        need(transitions == Counter(itertools.permutations(ARMS, 2)))


def path(name):
    need(name in NAMES)
    return "app/" + name + ".py"


def template():
    original = file(Path(__file__).with_name("register.py")).decode()
    exact(original.count(POLICY), 1)
    return original


def initial(n):
    case = block(n)
    return {
        **{path(name): template() for name in NAMES},
        INDEX: "Module " + path(case["directory"]) + "\n",
        packet.MANIFEST: packet.manifest(dict(app=case["name"], dependency=None), 2).decode(),
        TICKET: raw(case["rule"]).decode() + "\n",
        packet.SPECIMEN: "{}\n",
    }


def update(n):
    # The last delivery touched two plausible implementations with identical interfaces.
    block(n)
    return {path(name): "# Service " + name + "\n" + template() for name in NAMES}


def inputs(n):
    return {**initial(n), **update(n)}


def material(n):
    return digest([inputs(n), SCOPE, WRITER])


def source_id(n):
    return digest({k: sha(v.encode()) for k, v in inputs(n).items()})


def rollup(rows, key):
    """Integer counts and denominators, including the signed interaction.

    Never impute a failure for a missing arm. This is a paired development exercise,
    not a statistical estimate on a population of unrelated engineering tasks.
    """
    seen = {}
    for item in rows:
        n, a = item["block"], item["arm"]
        need(type(n) is int and n in BLOCKS and a in set(ARMS) and (n, a) not in seen)
        exact(item["material"], material(n))
        value = item[key]
        need(type(value) is int and value in (0, 1))
        seen[n, a] = value
    totals = {
        arm: dict(
            hits=sum(v for (_, a), v in seen.items() if a == arm),
            n=sum(a == arm for _, a in seen),
        )
        for arm in ARMS
    }
    if len(seen) != len(schedule()):
        return dict(complete=False, arms=totals, effects=None)

    def contrasts(y):
        n, g, v, b = (y[a] for a in ARMS)
        return dict(
            G_N=g - n,
            B_V=b - v,
            V_N=v - n,
            B_G=b - g,
            interaction=b - g - v + n,
            memory_sum=g - n + b - v,
            verification_sum=v - n + b - g,
        )

    each = [contrasts({a: seen[i, a] for a in ARMS}) for i in BLOCKS]
    sums = contrasts({a: v["hits"] for a, v in totals.items()})
    exact(sums, {k: sum(r[k] for r in each) for k in sums})
    effects = {
        key: dict(numerator=value, denominator=len(BLOCKS) * (2 if key.endswith("_sum") else 1))
        for key, value in sums.items()
    }
    return dict(complete=True, arms=totals, effects=effects, paired=each)
