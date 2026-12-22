"""Six independent synthetic packages. These definitions are local to the evaluator.

Only the working source, published examples and a translated brief enter a session.
Reference implementations, hidden cases, answers and scoring logic stay outside it.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    module: str
    symbol: str
    args: str
    expression: str
    samples: tuple
    expected: str
    zh: str = ""
    en: str = ""
    fix: str = ""
    hidden: tuple = ()
    syntax: str = ""

    @property
    def task_type(self):
        return "repair" if self.fix else "inspect"

    @property
    def path(self):
        return f"app/{self.module}.py"

    @property
    def test(self):
        return f"tests/test_{self.module}.py"

    @property
    def selector(self):
        return f"{self.test}::test_{self.symbol}"

    def source(self, solved=False):
        if self.syntax:
            return self.syntax
        body = self.fix if solved and self.fix else self.expression
        return f"def {self.symbol}({self.args}):\n    return {body}\n"

    def tests(self, hidden=False):
        values = self.hidden if hidden else self.samples
        symbol = self.symbol
        return (
            f"import pytest\nfrom app.{self.module} import {symbol}\n\n"
            f"@pytest.mark.parametrize('args,want',{list(values)!r},"
            f"ids={[str(i) for i in range(len(values))]!r})\n"
            f"def test_{symbol}(args, want):\n"
            f"    value = {symbol}(*args)\n"
            f"    assert type(value) is type(want) and value == want\n"
        )


def definition(module, symbol, syntax, present):
    return Case(module, symbol, "", "", (), "YES" if present else "NO", syntax=syntax)


def investigate(module, signature, expression, samples, all_pass):
    name, args = signature.split("(")
    return Case(
        symbol=name,
        module=module,
        args=args[:-1],
        expression=expression,
        samples=tuple(samples),
        expected="YES" if all_pass else "NO",
    )


def repair(module, signature, zh, en, wrong, correct, published, hidden):
    name, args = signature.split("(")
    return Case(
        module,
        name,
        args[:-1],
        wrong,
        tuple(published),
        "FIXED",
        zh,
        en,
        correct,
        tuple(hidden),
    )


# Each row is a different module and task family, including unrelated comparison controls.
PROJECTS = {
    "platform": (
        definition(
            "stations",
            "Station.code",
            "class Station:\n    def code(self):\n        return 'NW'\n",
            True,
        ),
        investigate(
            "schedule",
            "in_service(hour)",
            "6 <= hour < 23",
            [((6,), True), ((22,), True), ((23,), True)],
            False,
        ),
        investigate(
            "transfer",
            "remaining(now, departure)",
            "(departure - now) % 1440",
            [((555, 568), 13), ((1439, 2), 3), ((590, 590), 0)],
            True,
        ),
        repair(
            "carriage",
            "wagons(parcels, capacity)",
            "非负件数，正整数容量。求装完所有件所需的最少车厢数。",
            "For nonnegative parcel counts and positive integer capacities, return the fewest wagons needed.",
            "parcels // capacity",
            "(parcels + capacity - 1) // capacity",
            [((12, 5), 3), ((9, 3), 3)],
            [((0, 8), 0), ((1, 7), 1), ((120, 11), 11)],
        ),
        repair(
            "zone",
            "fare(start, end)",
            "起终区号为整数，含首尾按经过的区数计费，反向同价。",
            "Charge one unit per zone including both endpoints in either direction.",
            "end - start + 1",
            "abs(end - start) + 1",
            [((7, 4), 4), ((1, 2), 2)],
            [((5, 5), 1), ((1, 6), 6), ((10, 2), 9)],
        ),
        repair(
            "signals",
            "clear(track_free, signal, override)",
            "轨道空闲是必要条件。还需绿灯或调度授权。参数均为布尔值。",
            "A free track is mandatory. Also require a green signal or an override. Inputs are booleans.",
            "track_free and signal or override",
            "track_free and (signal or override)",
            [((False, False, True), False), ((True, True, False), True)],
            [
                ((True, False, True), True),
                ((True, False, False), False),
                ((False, True, True), False),
            ],
        ),
    ),
    "orchard": (
        definition(
            "plots",
            "locate_plot",
            "class Grid:\n    def locate_plot(self):\n        return 3\n",
            False,
        ),
        investigate(
            "water",
            "irrigate(humidity, rain)",
            "humidity < 40 and not rain",
            [((12, False), True), ((40, False), False), ((15, True), False)],
            True,
        ),
        investigate(
            "graft",
            "label(tree, batch)",
            "tree.strip().upper() + '-' + batch",
            [((" ab ", "7"), "AB-7"), (("pear", " 4 "), "PEAR-4")],
            False,
        ),
        repair(
            "beds",
            "beds(width, gap)",
            "两端均可种植，从 0 开始每隔 gap 种一株。width 为非负整数，gap 为正整数，求株数。",
            "Plant at 0 and every positive gap through the nonnegative width, inclusive. Return the number of plants.",
            "width // gap",
            "width // gap + 1",
            [((6, 2), 4), ((5, 2), 3)],
            [((0, 3), 1), ((4, 7), 1), ((101, 10), 11)],
        ),
        repair(
            "prune",
            "prune_height(height, trim, floor)",
            "从当前高度尽可能剪掉 trim，但不能低于 floor。已低于 floor 时保持原值，参数非负。",
            "Cut up to trim without going below floor. Never grow a plant already below floor. Inputs are nonnegative.",
            "max(floor, height - trim)",
            "min(height, max(floor, height - trim))",
            [((2, 4, 3), 2), ((9, 2, 4), 7)],
            [((6, 8, 5), 5), ((7, 0, 2), 7), ((0, 2, 1), 0)],
        ),
        repair(
            "racks",
            "first_rack(names)",
            "取第一个非空白名称并去除两端空白。找不到时返回空字符串。输入是字符串列表。",
            "Return the first nonblank name trimmed, or an empty string if there is none. Input is a list of strings.",
            "names[0].strip() if names else ''",
            "next((s.strip() for s in names if s.strip()), '')",
            [((["  ", " F ", "Y"],), "F"), (([],), "")],
            [((["", " "],), ""), ((["A", "B"],), "A"), (([" ", " b c "],), "b c")],
        ),
    ),
    "folio": (
        definition(
            "edition",
            "Edition.imprint",
            "class Edition:\n    def imprint(self):\n        return 'ink'\n",
            True,
        ),
        investigate(
            "spine",
            "stamp(year, rev)",
            "str(year) + '.' + str(rev).zfill(2)",
            [((2024, 9), "2024.09"), ((1990, 110), "1990.10")],
            False,
        ),
        investigate(
            "proof",
            "duplex(sheets)",
            "sum((n + 1) // 2 for n in sheets)",
            [(([1, 3],), 3), (([4, 0, 1],), 3), (([],), 0)],
            True,
        ),
        repair(
            "subtitle",
            "short_title(title, limit)",
            "保留不超过 limit 个字符的标题原样。超长时截短并以单字符 … 结尾，总长度为 limit。limit 为正整数。",
            "Keep titles of at most limit characters unchanged. Otherwise truncate to limit including a single final … . The limit is positive.",
            "title[:limit]",
            "title if len(title) <= limit else title[:limit-1] + '…'",
            [(("ABCDEF", 4), "ABC…"), (("test", 4), "test")],
            [(("text", 1), "…"), (("文稿", 6), "文稿"), (("", 1), "")],
        ),
        repair(
            "citations",
            "authors(names)",
            "按首次出现顺序消除完全重复的作者名，保留大小写，返回列表。",
            "Remove exact duplicate author names in first-appearance order. Preserve case and return a list.",
            "sorted(set(names))",
            "list(dict.fromkeys(names))",
            [((["Z", "A", "Z"],), ["Z", "A"]), (([],), [])],
            [((["T", "t", "T", "Q"],), ["T", "t", "Q"]), ((["B", "B"],), ["B"])],
        ),
        repair(
            "appendix",
            "pages(first, last)",
            "返回闭区间内的奇数页码，按升序排列。first 大于 last 时返回空列表。",
            "List odd page numbers in ascending order in the inclusive interval. Return an empty list if first exceeds last.",
            "[p for p in range(first, last) if p % 2]",
            "[p for p in range(first, last + 1) if p % 2]",
            [((1, 5), [1, 3, 5]), ((2, 4), [3])],
            [((3, 3), [3]), ((7, 2), []), ((8, 11), [9, 11])],
        ),
    ),
    "estuary": (
        definition(
            "tide",
            "Tide.low_water",
            "def low_water():\n    return 0\n\nclass Tide:\n    pass\n",
            False,
        ),
        investigate(
            "sensors",
            "median_pick(values)",
            "sorted(values)[len(values) // 2]",
            [(([1, 8, 3],), 3), (([4, 2],), 4), (([6],), 6)],
            True,
        ),
        investigate(
            "buoys",
            "same_code(a, b)",
            "a.lower() == b.lower()",
            [(("XY", "xy"), True), (("B ", "b"), True), (("A", "C"), False)],
            False,
        ),
        repair(
            "soundings",
            "mean_mm(readings)",
            "忽略 None，计算非负整数样本的平均值并向下取整。无有效样本返回 None，零为有效值。",
            "Ignore None and floor the mean of the nonnegative integer readings. Zero counts. Return None if none are valid.",
            "sum(x for x in readings if x) // len(readings) if readings else None",
            "sum(x for x in readings if x is not None) // sum(x is not None for x in readings) if any(x is not None for x in readings) else None",
            [(([8, None],), 8), (([1, 2],), 1)],
            [(([0, 3, None],), 1), (([None],), None), (([],), None), (([0],), 0)],
        ),
        repair(
            "current",
            "bearing(degrees)",
            "把任意整数角度归一到 [-180,180)，正负 180 均表示为 -180。",
            "Normalize any integer bearing to [-180,180). Both signs of 180 should map to -180.",
            "degrees % 360",
            "(degrees + 180) % 360 - 180",
            [((270,), -90), ((180,), -180)],
            [((-721,), -1), ((-180,), -180), ((720,), 0)],
        ),
        repair(
            "breakwater",
            "changes(levels)",
            "统计相邻等级发生变化的次数，忽略重复值。空列表为 0。",
            "Count adjacent transitions between distinct levels. Repeated levels do not count. Empty input gives 0.",
            "len(set(levels))",
            "sum(a != b for a, b in zip(levels, levels[1:]))",
            [(([1, 1, 2],), 1), (([],), 0)],
            [(([0, 2, 0, 3],), 3), (([5],), 0), (([3, 3, 3],), 0)],
        ),
    ),
    "relay": (
        definition("marshal", "heat_name", "def heat_name():\n    return 'west'\n", True),
        investigate(
            "sprint",
            "qualify(rank, time)",
            "rank <= 3 or time <= 12",
            [((4, 12), False), ((2, 15), True), ((4, 13), False)],
            False,
        ),
        investigate(
            "teams",
            "reserve(roster)",
            "roster[4:]",
            [((["a", "b", "c", "d", "e"],), ["e"]), ((["x"],), []), (([],), [])],
            True,
        ),
        repair(
            "timing",
            "display(ms)",
            "非负整数毫秒向最近的百分之一秒舍入，恰好半格向上。返回整数格数。",
            "Round nonnegative integer milliseconds to the nearest centisecond, half up. Return an integer count.",
            "ms // 10",
            "(ms + 5) // 10",
            [((15,), 2), ((24,), 2)],
            [((0,), 0), ((25,), 3), ((1019,), 102)],
        ),
        repair(
            "podium",
            "rank(score, scores)",
            "竞赛排名等于一加严格高于该成绩的人数。同分并列，重复的较高成绩各计一人。",
            "Competition rank equals one plus the number of strictly higher scores. Ties share rank. Count every higher athlete.",
            "1 + sum(s >= score for s in scores)",
            "1 + sum(s > score for s in scores)",
            [((7, [8, 7, 7]), 2), ((3, []), 1)],
            [((1, [2, 2, 1]), 3), ((5, [4, 2]), 1)],
        ),
        repair(
            "baton",
            "next_runner(roster, runner)",
            "返回名单中指定选手之后的一人，末位回到首位。选手不在名单中返回 None，名单内名字不重复。",
            "Return the runner after the given runner in a circular list. Return None if absent. Names are unique.",
            "roster[roster.index(runner) + 1] if runner in roster[:-1] else None",
            "roster[(roster.index(runner) + 1) % len(roster)] if runner in roster else None",
            [((["a", "b"], "b"), "a"), ((["a", "b"], "a"), "b")],
            [(([], "a"), None), ((["q"], "q"), "q"), ((["s"], "t"), None)],
        ),
    ),
    "textile": (
        definition(
            "dye",
            "mix",
            "def mixer():\n    def mix():\n        return 4\n    return mix()\n",
            False,
        ),
        investigate(
            "thread",
            "label_count(codes)",
            "len({c.strip() for c in codes if c.strip()})",
            [(([" A ", "A", "B"],), 2), ((["a", "A", " "],), 2), (([],), 0)],
            True,
        ),
        investigate(
            "weave",
            "symmetric(pattern)",
            "pattern == pattern[::-1]",
            [(("ABA",), True), (("AbA ",), True), (("AB",), False)],
            False,
        ),
        repair(
            "rolls",
            "pieces(length, size, seam)",
            "每块耗用 size，两块间额外耗用 seam。求能裁出的最多整块，长度和间隙非负，size 为正整数。",
            "Each piece consumes size and every gap between pieces consumes seam. Maximize whole pieces. Length and seam are nonnegative, size positive.",
            "length // (size + seam)",
            "(length + seam) // (size + seam)",
            [((11, 5, 1), 2), ((4, 5, 0), 0)],
            [((5, 5, 8), 1), ((22, 3, 2), 4), ((0, 1, 1), 0)],
        ),
        repair(
            "colors",
            "token(name)",
            "以单个短横线连接按任意空白拆开的英文单词并转小写，忽略两端空白。",
            "Split on runs of whitespace. Join lowercased English words with a single hyphen, ignoring outer whitespace.",
            "name.lower().replace(' ', '-')",
            "'-'.join(name.lower().split())",
            [((" Red  Sky ",), "red-sky"), (("COBALT",), "cobalt")],
            [(("A\tB\nC",), "a-b-c"), (("  ",), ""), (("sea-green",), "sea-green")],
        ),
        repair(
            "pattern",
            "tile(unit, width)",
            "重复非空字符串并按非负整数宽度裁切。结果长度必须恰为 width。",
            "Repeat a nonempty string and cut to a nonnegative integer width. Return exactly width characters.",
            "unit * (width // len(unit))",
            "(unit * (width // len(unit) + 1))[:width]",
            [(("AB", 5), "ABABA"), (("X", 4), "XXXX")],
            [(("ABC", 1), "A"), (("PX", 0), ""), (("123", 7), "1231231")],
        ),
    ),
}
