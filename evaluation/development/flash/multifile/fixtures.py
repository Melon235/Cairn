"""Hand-authored examples: (input, first parameter, second parameter, stage 1, stage 2).

Only the unsolved tree and public examples enter each dsh workspace. Expected values
are literals, independent of the reference expressions. The oracle replays each
version inside isolated pytest, never importing or evaluating generated code here.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Flow:
    name: str
    stages: tuple[str, str]
    initial: tuple[str, str]
    expected: str
    samples: tuple
    spec: tuple[str, str] = ("", "")
    reference: tuple[str, str] = ("", "")
    hidden: tuple = ()

    @property
    def fix(self):
        return self.expected == "FIXED"

    @property
    def path(self):
        return f"app/{self.name}.py"

    @property
    def helpers(self):
        return tuple(f"app/{s}.py" for s in self.stages)

    @property
    def test(self):
        return f"tests/test_{self.name}.py"

    @property
    def selector(self):
        return f"{self.test}::test_{self.name}"

    def files(self, solved=()):
        a, b = self.stages
        return {
            self.path: (
                f"from .{a} import {a} as prepare\n"
                f"from .{b} import {b} as finish\n\n\n"
                f"def {self.name}(data, first, second):\n"
                "    value = prepare(data, first)\n"
                "    return value, finish(value, second)\n"
            ),
            **{
                path: (
                    f"def {stage}(x, k):\n"
                    f"    return {self.reference[i] if i in solved else self.initial[i]}\n"
                )
                for i, (stage, path) in enumerate(zip(self.stages, self.helpers, strict=True))
            },
            self.test: self.tests(),
        }

    def tests(self, hidden=False):
        rows = self.hidden if hidden else self.samples
        return (
            f"import pytest\nfrom app.{self.name} import {self.name}\n\n\n"
            f"@pytest.mark.parametrize('data,a,b,mid,want', {list(rows)!r}, "
            f"ids={[str(i) for i in range(len(rows))]!r})\n"
            f"def test_{self.name}(data, a, b, mid, want):\n"
            f"    got = {self.name}(data, a, b)\n"
            "    assert type(got) is tuple and len(got) == 2\n"
            "    assert type(got[0]) is type(mid) and got[0] == mid\n"
            "    assert type(got[1]) is type(want) and got[1] == want\n"
        )


def investigate(name, stages, expressions, answer, rows):
    return Flow(name, tuple(stages.split()), expressions, answer, tuple(rows))


def repair(name, stages, zh, en, original, reference, public, hidden):
    return Flow(
        name,
        tuple(stages.split()),
        original,
        "FIXED",
        tuple(public),
        (zh, en),
        reference,
        tuple(hidden),
    )


PROJECTS = {
    "freight": [
        investigate(
            "box_plan",
            "net_weight boxes_needed",
            ("max(0, x - k)", "(x + k - 1) // k"),
            "YES",
            [(8, 3, 2, 5, 3), (2, 5, 7, 0, 0), (12, 0, 4, 12, 3)],
        ),
        investigate(
            "dock_fee",
            "occupied_slots invoice_units",
            ("max(x, k)", "x // k"),
            "NO",
            [(20, 4, 5, 20, 4), (1, 3, 3, 3, 1), (7, 3, 3, 7, 3)],
        ),
        investigate(
            "route_tag",
            "depot_name compact_prefix",
            ("x.strip().upper().removeprefix(k)", "x[:k]"),
            "YES",
            [
                ("  d-zurich ", "D-", 3, "ZURICH", "ZUR"),
                ("A", "D-", 5, "A", "A"),
                ("D-D-E", "D-", 2, "D-E", "D-"),
            ],
        ),
        repair(
            "pallets",
            "pack_groups spare_places",
            "先把非负件数按每组 a 件向上取整成组，再求补到 b 的倍数还缺几组，已齐时为 0。a、b 均正。",
            "Round nonnegative item counts up to groups of a. Return the extra groups needed to reach a multiple of b, zero when exact. Both parameters are positive.",
            ("x // k", "k - x % k"),
            ("(x + k - 1) // k", "(-x) % k"),
            [(13, 5, 4, 3, 1), (8, 2, 2, 4, 0), (0, 9, 3, 0, 0)],
            [
                (1, 8, 1, 1, 0),
                (40, 9, 7, 5, 2),
                (99, 11, 5, 9, 1),
                (11, 2, 3, 6, 0),
                (10**18 + 1, 10, 3, 100000000000000001, 1),
            ],
        ),
        repair(
            "transfer",
            "pick_loads distribute",
            "按原顺序保留大于等于 a 的载重，再按 b 个站点均分其总重，返回整商和余数二元组。b 为正。",
            "Keep loads at least a in order, then split the sum evenly across b positive stations and return a (quotient, remainder) tuple.",
            ("[v for v in x if v > k]", "sum(x) // k"),
            ("[v for v in x if v >= k]", "divmod(sum(x), k)"),
            [
                ([2, 3, 2, 1], 2, 2, [2, 3, 2], (3, 1)),
                ([1], 4, 5, [], (0, 0)),
                ([9, 5], 1, 4, [9, 5], (3, 2)),
            ],
            [
                ([], 0, 9, [], (0, 0)),
                ([0, 3, 0], 0, 1, [0, 3, 0], (3, 0)),
                ([7, 7], 7, 4, [7, 7], (3, 2)),
                ([12, 1, 5], 5, 8, [12, 5], (2, 1)),
                ([18], 18, 11, [18], (1, 7)),
            ],
        ),
        repair(
            "manifest_id",
            "strip_site last_digits",
            "先去除首尾空白，精确去掉一次前缀 a，再取末 b 个字符。b 为 0 返回空串，超长则保留全串。",
            "Trim outer whitespace and remove the exact prefix a once, then take the last b characters. Zero means empty and oversize means keep all.",
            ("x.strip().lstrip(k)", "x[-k:]"),
            ("x.strip().removeprefix(k)", "x[-k:] if k else ''"),
            [
                ("  XYXY7 ", "XY", 2, "XY7", "Y7"),
                (" AB12 ", "AB", 0, "12", ""),
                ("X8", "XY", 4, "X8", "X8"),
            ],
            [
                ("", "AB", 3, "", ""),
                ("YXA", "XY", 1, "YXA", "A"),
                (" AABB ", "AA", 7, "BB", "BB"),
                ("  aA7", "AA", 0, "aA7", ""),
                ("CD-甲乙", "CD-", 1, "甲乙", "乙"),
            ],
        ),
    ],
    "ledgerlab": [
        investigate(
            "credit_note",
            "apply_floor rebate",
            ("max(k, x)", "x * k // 100"),
            "NO",
            [(2, 10, 10, 10, 1), (100, 10, 25, 100, 25), (99, 10, 50, 99, 50)],
        ),
        investigate(
            "taxed_total",
            "sum_items tax_up",
            ("sum(x) + k", "(x * (100 + k) + 99) // 100"),
            "YES",
            [([3, 5], 2, 10, 10, 11), ([], 0, 25, 0, 0), ([21], 1, 8, 22, 24)],
        ),
        investigate(
            "balance_due",
            "reserve_cash is_due",
            ("x - k", "x > k"),
            "NO",
            [(15, 3, 12, 12, True), (5, 8, 0, -3, False), (8, 0, 3, 8, True)],
        ),
        repair(
            "refund_split",
            "cap_refund prorate",
            "退款金额先截到闭区间 [0,a]，再以 b 百分比计算整数份额，恰好半分时向上取整，其余就近。只用整数，a 非负，b 为 0 至 100。",
            "Clamp refunds to [0,a], then round b percent to the nearest integer, with ties up. Use integers only. a is nonnegative and b ranges from 0 to 100.",
            ("min(x, k)", "x * k // 100"),
            ("max(0, min(k, x))", "(x * k + 50) // 100"),
            [(-1, 50, 10, 0, 0), (99, 5, 50, 5, 3), (8, 12, 20, 8, 2)],
            [
                (1, 0, 50, 0, 0),
                (7, 7, 49, 7, 3),
                (9, 20, 0, 9, 0),
                (10**18 + 3, 10**19, 50, 10**18 + 3, 500000000000000002),
                (98, 70, 100, 70, 70),
            ],
        ),
        repair(
            "arrears",
            "debit_only deficit",
            "第一个结果是所有严格低于 a 的金额的正向差额之和，即每项贡献 a 减金额。减去非负抵扣 b，最终不得小于 0。",
            "First sum positive shortfalls below a (a minus each amount below a). Apply a nonnegative credit b without going below zero.",
            ("sum(v for v in x if v < k)", "x - k"),
            ("sum(k - v for v in x if v < k)", "max(0, x - k)"),
            [([3, 9, 5], 5, 1, 2, 1), ([7, 8], 5, 3, 0, 0), ([-1, -3, 2], 0, 2, 4, 2)],
            [
                ([], 4, 1, 0, 0),
                ([1, 1, 1], 3, 5, 6, 1),
                ([-4, -1], -2, 0, 2, 2),
                ([10, 10], 10, 90, 0, 0),
                ([9, 2], 5, 3, 3, 0),
            ],
        ),
        repair(
            "billing_window",
            "offset_bucket bucket_bounds",
            "先按正宽度 a 对带符号偏移量向负无穷取整得到桶号。再以独立的正宽度 b 返回该桶所覆盖整数的闭区间二元组。",
            "Floor signed offsets to bucket indices using positive width a, then return an inclusive integer (low, high) tuple for that index at independent positive width b.",
            ("int(x / k)", "(x * k, (x + 1) * k)"),
            ("x // k", "(x * k, (x + 1) * k - 1)"),
            [(-1, 3, 4, -1, (-4, -1)), (6, 3, 5, 2, (10, 14)), (0, 7, 1, 0, (0, 0))],
            [
                (-7, 3, 2, -3, (-6, -5)),
                (5, 3, 2, 1, (2, 3)),
                (-4, 2, 3, -2, (-6, -4)),
                (17, 9, 6, 1, (6, 11)),
                (100000000000000001, 10, 1, 10**16, (10**16, 10**16)),
            ],
        ),
    ],
    "shifts": [
        investigate(
            "arrival",
            "shift_minute to_day",
            ("x + k", "x // k"),
            "YES",
            [(0, -1, 1440, -1, -1), (1440, 0, 1440, 1440, 1), (1000, 600, 720, 1600, 2)],
        ),
        investigate(
            "days_open",
            "day_mask active_days",
            ("[v % k for v in x]", "sum(v < k for v in x)"),
            "NO",
            [([0, 6, 7], 7, 5, [0, 6, 0], 2), ([5], 7, 5, [5], 1), ([], 7, 1, [], 0)],
        ),
        investigate(
            "meeting",
            "extend_interval overlaps",
            ("(x[0] - k, x[1] + k)", "x[0] < k[1] and k[0] < x[1]"),
            "YES",
            [
                ((5, 8), 1, (9, 12), (4, 9), False),
                ((0, 5), 0, (3, 7), (0, 5), True),
                ((3, 9), 2, (1, 2), (1, 11), True),
            ],
        ),
        repair(
            "clock_face",
            "wrap_clock split_clock",
            "带符号的分钟数对正周期 a 取非负余数，再以正进制 b 转成 (完整单位数, 剩余分钟数) 二元组。",
            "Wrap signed minutes into [0,a) for a positive cycle a. Split the result into (whole units, minutes left) using positive radix b.",
            ("abs(x) % k", "(x % k, x // k)"),
            ("x % k", "divmod(x, k)"),
            [
                (-1, 1440, 60, 1439, (23, 59)),
                (60, 120, 60, 60, (1, 0)),
                (140, 100, 12, 40, (3, 4)),
            ],
            [
                (-59, 60, 1, 1, (1, 0)),
                (0, 1, 1, 0, (0, 0)),
                (-10, 7, 3, 4, (1, 1)),
                (61, 60, 7, 1, (0, 1)),
                (-3000, 1440, 60, 1320, (22, 0)),
            ],
        ),
        repair(
            "recent_dates",
            "last_records dates_over",
            "取按输入顺序最后 a 个记录，a 非正时为空列表。然后按原顺序去重，只保留严格大于 b 的日期整数，输出列表。",
            "Take the last a records in order, empty list if a is nonpositive. Then retain distinct integer dates strictly above b, preserving first occurrence as a list.",
            ("x[-k:]", "sorted(set(v for v in x if v >= k))"),
            ("x[-k:] if k > 0 else []", "list(dict.fromkeys(v for v in x if v > k))"),
            [
                ([9, 2], 0, 1, [], []),
                ([4, 8, 3, 8], 3, 3, [8, 3, 8], [8]),
                ([9, 7, 4, 9], 5, 5, [9, 7, 4, 9], [9, 7]),
            ],
            [
                ([], 9, 0, [], []),
                ([9, 7, 4], -2, 1, [], []),
                ([4], 1, 4, [4], []),
                ([8, 5, 7, 5, 6], 4, 4, [5, 7, 5, 6], [5, 7, 6]),
                ([-8, -3, -4], 2, -6, [-3, -4], [-3, -4]),
            ],
        ),
        repair(
            "coverage",
            "paid_span round_span",
            "输入是半开区间 (起, 止)。扣除非负休息 a 后时长最低为零。向上对齐到 b 分钟的倍数，返回对齐后的分钟数，b 正。",
            "Given a half-open (start, end), subtract a nonnegative break a and floor duration at zero. Round up to a multiple of positive b, returning minutes.",
            ("x[1] - x[0] + 1 - k", "x // k * k"),
            ("max(0, x[1] - x[0] - k)", "((x + k - 1) // k) * k"),
            [((1, 10), 2, 5, 7, 10), ((4, 5), 7, 4, 0, 0), ((2, 12), 0, 5, 10, 10)],
            [
                ((9, 6), 1, 2, 0, 0),
                ((-5, 2), 0, 4, 7, 8),
                ((0, 1), 0, 30, 1, 30),
                ((0, 11), 1, 1, 10, 10),
                ((50, 60), 10, 10, 0, 0),
            ],
        ),
    ],
    "telemetry": [
        investigate(
            "sensor_alarm",
            "without_null peak_ok",
            ("[v for v in x if v != k]", "all(v <= k for v in x)"),
            "NO",
            [
                ([8, -1], -1, 7, [8], False),
                ([-1], -1, 5, [], False),
                ([4, 0, -1], -1, 4, [4, 0], True),
            ],
        ),
        investigate(
            "rate_series",
            "steps count_jumps",
            ("[b-a for a,b in zip(x,x[k:])]", "sum(abs(v) >= k for v in x)"),
            "YES",
            [
                ([1, 4, 3, 9], 1, 3, [3, -1, 6], 2),
                ([2], 2, 0, [], 0),
                ([7, 4, 2], 2, 5, [-5], 1),
            ],
        ),
        investigate(
            "sensor_id",
            "device_trim unit_tag",
            ("x.rstrip(k)", "x.lower() + k"),
            "NO",
            [
                ("ABxy", "xy", "!", "AB", "ab!"),
                ("Mxx", "xy", "2", "Mxx", "mxx2"),
                ("A", "y", "", "A", "a"),
            ],
        ),
        repair(
            "smooth",
            "rolling_total spikes",
            "求所有长度为 a 的连续完整窗口的和，按起点排列。a 非正或过大时返回空列表。然后列出绝对值至少为 b 的窗口下标，0 起算。",
            "Sum all complete contiguous windows of length a in order. A nonpositive or oversize a gives an empty list. List zero-based window indices with absolute sum at least b.",
            ("[sum(x[i:i+k]) for i in range(len(x))]", "[v for v in x if v > k]"),
            (
                "[sum(x[i:i+k]) for i in range(len(x)-k+1)] if k > 0 else []",
                "[i for i,v in enumerate(x) if abs(v) >= k]",
            ),
            [
                ([1, 2, -5, 3], 2, 3, [3, -3, -2], [0, 1]),
                ([1], 2, 1, [], []),
                ([2, 3], 0, 1, [], []),
            ],
            [
                ([5, -4, -4], 1, 4, [5, -4, -4], [0, 1, 2]),
                ([], 3, 0, [], []),
                ([1, 2], -1, 2, [], []),
                ([1, -1, 3, -1], 3, 2, [3, 1], [0]),
                ([-2, 2], 2, 0, [0], [0]),
            ],
        ),
        repair(
            "heartbeat",
            "sample_stride last_seen",
            "从下标 0 起每 a 个取一个，a 非正返回空列表。再给出值 b 最后一次在采样结果中出现的 0 基下标，不存在返回 -1。",
            "Sample every a elements starting at zero, empty list if a is nonpositive. Return the last zero-based index of b in the sample, or -1 if missing.",
            ("x[1::k] if k else []", "x.index(k) if k in x else 0"),
            ("x[::k] if k > 0 else []", "len(x)-1-x[::-1].index(k) if k in x else -1"),
            [([4, 8, 4], 2, 4, [4, 4], 1), ([1, 2], 1, 3, [1, 2], -1), ([7], 0, 7, [], -1)],
            [
                ([1, 4, 2, 3, 1], 2, 1, [1, 2, 1], 2),
                ([], 1, 9, [], -1),
                ([1, 9, 6], -1, 6, [], -1),
                ([0, 5], 9, 0, [0], 0),
                ([8, 6, 3, 6, 0], 1, 6, [8, 6, 3, 6, 0], 3),
            ],
        ),
        repair(
            "quality",
            "valid_values percentile",
            "去掉值 a 的所有实例，升序排列并保留重复。取第 b 百分位，按 1 起算的最近秩 ceil(b*n/100)，1≤b≤100。空时返回 None。",
            "Remove every occurrence of a and sort ascending, keeping duplicates. Use the one-based nearest rank ceil(b*n/100) for 1<=b<=100, or None on empty.",
            ("sorted(set(x))", "x[(len(x)-1)*k//100] if x else 0"),
            ("sorted(v for v in x if v != k)", "x[(len(x)*k-1)//100] if x else None"),
            [
                ([8, -1, 7, 7], -1, 90, [7, 7, 8], 8),
                ([-1], -1, 50, [], None),
                ([3, 5, 1, 2], 0, 50, [1, 2, 3, 5], 2),
            ],
            [
                ([], 0, 1, [], None),
                ([7, 1], 5, 51, [1, 7], 7),
                ([2, 2], 0, 1, [2, 2], 2),
                ([3, -2, 9], 3, 100, [-2, 9], 9),
                ([7, 6, 5, 4, 3], 0, 21, [3, 4, 5, 6, 7], 4),
            ],
        ),
    ],
    "stockroom": [
        investigate(
            "floor_stock",
            "units_left minimum_lot",
            ("max(0, x-k)", "x >= k"),
            "YES",
            [(3, 5, 0, 0, True), (7, 3, 4, 4, True), (8, 2, 7, 6, False)],
        ),
        investigate(
            "count_skus",
            "normalize_sku unique_count",
            ("[v.strip(k) for v in x]", "len(set(x)) >= k"),
            "NO",
            [
                (["a", "a"], " ", 2, ["a", "a"], False),
                (["A-", "A"], "-", 1, ["A", "A"], True),
                (["-A"], "-", 1, ["-A"], True),
            ],
        ),
        investigate(
            "pick_bins",
            "remaining sort_bins",
            ("[v-k for v in x if v>k]", "sorted(x, reverse=True)[:k]"),
            "YES",
            [
                ([1, 5, 4], 2, 1, [3, 2], [3]),
                ([1], 2, 3, [], []),
                ([6, 7, 7, 6], 6, 7, [1, 1], [1, 1]),
            ],
        ),
        repair(
            "rotate",
            "turn_bins first_use",
            "将列表向右循环移动 a 格，负数表示向左，空列表仍为空。再按首次出现的顺序取前 b 个不同值，b 非正取空列表。",
            "Rotate the list right by signed a; negatives rotate left. Empty stays empty. Take the first b distinct values in first-occurrence order, empty for nonpositive b.",
            ("x[-k:] + x[:-k]", "sorted(set(x))[:k]"),
            (
                "x[-(k % len(x)):] + x[:-(k % len(x))] if x else []",
                "list(dict.fromkeys(x))[:max(0,k)]",
            ),
            [
                ([1, 5, 1], 4, 2, [1, 1, 5], [1, 5]),
                ([3, 2, 1], -1, 2, [2, 1, 3], [2, 1]),
                ([2, 3], 0, -1, [2, 3], []),
            ],
            [
                ([], 1, 7, [], []),
                ([8, 7, 6], -7, 1, [7, 6, 8], [7]),
                ([4, 4, 4], 6, 9, [4, 4, 4], [4]),
                ([7, 1, 2, 1], 1, 7, [1, 7, 1, 2], [1, 7, 2]),
                ([9, 8, 5], 5, 0, [8, 5, 9], []),
            ],
        ),
        repair(
            "restock",
            "short_lines order_lots",
            "每个库存 v 先产生非负缺口 max(0,a-v)，保留零和顺序。各缺口分别向上取整为 b 件一包，再返回总包数，b 正。",
            "Return a list of nonnegative shortages up to a in order, including zeros. Round each line up separately to packs of positive size b and sum pack counts.",
            ("[k-v for v in x]", "(sum(x)+k-1)//k"),
            ("[max(0,k-v) for v in x]", "sum((v+k-1)//k for v in x)"),
            [([9, 3, 4], 5, 3, [0, 2, 1], 2), ([1, 1], 2, 5, [1, 1], 2), ([0], 6, 2, [6], 3)],
            [
                ([], 4, 3, [], 0),
                ([5, 5], 5, 2, [0, 0], 0),
                ([-1, 1], 0, 1, [1, 0], 1),
                ([20, 0, 7], 10, 3, [0, 10, 3], 5),
                ([4, 6], 9, 2, [5, 3], 5),
            ],
        ),
        repair(
            "top_values",
            "price_floor leaders",
            "先将每个价格提升到至少 a，保留原顺序及重复值。按降序取最多 b 个不同价格，b 非正返回空列表。",
            "Raise every price to at least a while preserving order and duplicates. List at most b distinct prices in descending order, empty if b is nonpositive.",
            ("[v for v in x if v>=k]", "sorted(x, reverse=True)[:k]"),
            ("[max(k,v) for v in x]", "sorted(set(x), reverse=True)[:max(0,k)]"),
            [
                ([1, 9, 9], 2, 2, [2, 9, 9], [9, 2]),
                ([4, 4, 3], 0, 2, [4, 4, 3], [4, 3]),
                ([6], 9, 3, [9], [9]),
            ],
            [
                ([], 3, 2, [], []),
                ([4, 6, 8], 7, -2, [7, 7, 8], []),
                ([-4, -1, -7], -3, 1, [-3, -1, -3], [-1]),
                ([8, 6], 1, 0, [8, 6], []),
                ([5, 5, 5], 5, 7, [5, 5, 5], [5]),
            ],
        ),
    ],
    "catalog": [
        investigate(
            "edition",
            "strip_code padded",
            ("x.removeprefix(k)", "x.zfill(k)"),
            "NO",
            [("v07", "v", 3, "07", "007"), ("V2", "v", 2, "2", "02"), ("3", "v", 2, "3", "03")],
        ),
        investigate(
            "series_titles",
            "canon_titles join_titles",
            ("[v.lower() for v in x if v != k]", "k.join(x)"),
            "YES",
            [
                (["X", ".", "A"], ".", " + ", ["x", "a"], "x + a"),
                ([], "x", "/", [], ""),
                (["ab", "Ab"], "ab", "", ["ab"], "ab"),
            ],
        ),
        investigate(
            "tag_range",
            "clip_label append_tag",
            ("x[:k]", "x + k"),
            "NO",
            [
                ("abc", 2, ":1", "ab", "ab:1"),
                ("X", 5, "?", "X", "X?"),
                ("abc", -1, "!", "", "!"),
            ],
        ),
        repair(
            "label",
            "clean_token title_tail",
            "去掉首尾空白并转小写，随后精确去掉一次给定小写前缀 a。结果为空则返回备用字符串 b，否则返回最后一个连字符之后的部分，可能为空。",
            "Strip outer whitespace, lowercase, then remove lowercase prefix a once. If empty return fallback b, otherwise take the text after the last hyphen (possibly empty).",
            ("x.lstrip(k).lower()", "x.partition('-')[-1]"),
            (
                "x.strip().lower().removeprefix(k)",
                "x[::-1].partition('-')[0][::-1] if x else k",
            ),
            [
                ("  ID-Ab-C ", "id-", "NA", "ab-c", "c"),
                ("ID-", "id-", "?", "", "?"),
                ("X", "id-", "NA", "x", "x"),
            ],
            [
                ("id-id-B", "id-", "?", "id-b", "b"),
                (" A- ", "x", "N", "a-", ""),
                ("  ", "sku", "NONE", "", "NONE"),
                ("DX", "id-", "?", "dx", "dx"),
                ("tag-甲-乙", "tag-", "0", "甲-乙", "乙"),
            ],
        ),
        repair(
            "chapters",
            "bound_pages split_pages",
            "把各页码截到闭区间 [1,a]，保持原顺序，a 正。再按 b 个一组切成子列表，保留不足一组的尾部。b 非正返回空列表。",
            "Clamp each page to [1,a] with positive a, retaining order. Split into consecutive lists of size b, including a short tail. Return [] for nonpositive b.",
            (
                "[min(v,k) for v in x]",
                "[x[i:i+k] for i in range(0,len(x)-k+1,k)] if k>0 else []",
            ),
            (
                "[max(1,min(v,k)) for v in x]",
                "[x[i:i+k] for i in range(0,len(x),k)] if k>0 else []",
            ),
            [
                ([0, 5, 8], 6, 2, [1, 5, 6], [[1, 5], [6]]),
                ([2], 4, 3, [2], [[2]]),
                ([1, 8], 3, 0, [1, 3], []),
            ],
            [
                ([], 4, 2, [], []),
                ([-1, 8, 3], 1, -1, [1, 1, 1], []),
                ([9, 5], 6, 1, [6, 5], [[6], [5]]),
                ([4, 4, 5, 6], 5, 2, [4, 4, 5, 5], [[4, 4], [5, 5]]),
                ([1, 2, 5, 6, 7], 8, 3, [1, 2, 5, 6, 7], [[1, 2, 5], [6, 7]]),
            ],
        ),
        repair(
            "lookup",
            "index_titles first_match",
            "把输入列表中各标题去首尾空白并转小写，过滤掉长度小于 a 的项。返回过滤后第一个以小写前缀 b 开头的标题，无匹配返回 None。",
            "Strip and lowercase each title; drop titles shorter than a after normalization. Return the first remaining title beginning with lowercase prefix b, or None.",
            ("[v.lower() for v in x if len(v)>=k]", "next((v for v in x if k in v), '')"),
            (
                "[v.strip().lower() for v in x if len(v.strip())>=k]",
                "next((v for v in x if v.startswith(k)), None)",
            ),
            [
                (["A ", " Cat", " Car "], 2, "ca", ["cat", "car"], "cat"),
                (["xfoo", "foo"], 1, "foo", ["xfoo", "foo"], "foo"),
                ([" X "], 2, "x", [], None),
            ],
            [
                ([], 0, "", [], None),
                ([" Tea", "T "], 1, "ta", ["tea", "t"], None),
                (["   ", "K"], 0, "", ["", "k"], ""),
                (["ÜBER", "abc"], 3, "ü", ["über", "abc"], "über"),
                (["  a b  ", "AZ"], 3, "a ", ["a b"], "a b"),
            ],
        ),
    ],
}
