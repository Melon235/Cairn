import pytest
from test_p20_contact import prepare

from cairn_navigation.repro import corroborate, imported_call, snippet


def block(source, heading="Reproducer"):
    return f"{heading}\n```python\n{source}\n```"


@pytest.mark.parametrize(
    "statement",
    [
        "from local.lib import parse_item\nassert parse_item('1') == 1",
        "from local.lib import parse_item as convert\nresult = convert('2')",
        "from local import lib as converter\nprint(converter.parse_item(3))",
        "import local.lib as src\nsrc.parse_item(2)",
        "import local.lib\nassert len(local.lib.parse_item('2')) == 1",
    ],
)
@pytest.mark.parametrize(
    "header", ["Reproducer", "Steps to reproduce:", "## Minimal reproduction", "最小复现："]
)
def test_accept_one_imported_call(statement, header):
    text = block(statement, header)
    assert snippet(text) == statement
    assert imported_call(text) == "local.lib.parse_item"


@pytest.mark.parametrize(
    "statement",
    [
        "from local.lib import parse_item\nprint('parse_item()')",
        "from local.lib import parse_item\nparse_item = 1\nparse_item()",
        "from local.lib import parse_item\n# parse_item('test')",
        "from local.lib import parse_item\nassert parse_item == 2",
        "from local.lib import *\nparse_item()",
        "from .lib import parse_item\nparse_item()",
        "from a import run\nfrom b import run\nrun()",
        "from a import run\nfrom b import start\nstart(run())",
        "from a import run\nrun()\nfrom b import run",
        "from a import run\nexec('run()')",
        "from a import run\nf'{run()}'",
        "from a import run\nif False: run()",
        "from a import run\n(run:=something)()",
        "from a import run\nlambda run:run()",
        "from a import run\n[run() for run in seq]",
        "from a import run\nx = 3\nx.run()",
        "import a.b\na.c.run()",
        "import a\na()",
        "from a import run\nrun(\n",
        "from a import run\nrun()\n" + "#" * 8200,
        "from a import run\nrun()\n" + "x=1\n" * 70,
        "from a import run\nrun()\x00",
        "from a import run\n" + "(" * 1000 + "run()" + ")" * 1000,
    ],
)
def test_unknown_or_conflicting_syntax_is_no_hint(statement):
    assert imported_call(block(statement)) is None


def test_only_one_designated_section(tmp_path):
    touched = tmp_path / "never"
    code = f"from os import mkdir\nmkdir({str(touched)!r})"
    bad = block(code, "An unrelated reproduction")
    assert imported_call(bad) is None
    assert not touched.exists()
    yes = block("from toolbox.mix import blend\nblend()")
    assert imported_call(bad + "\n" + yes + "\n" + bad) == "toolbox.mix.blend"
    assert imported_call(yes + "\n" + yes) is None
    assert imported_call(yes[:-1]) is None
    assert imported_call(yes.replace("python", "text")) is None
    assert imported_call(block(code)) == "os.mkdir"
    assert not touched.exists()


def test_verified_declaration_only(repo):
    _, items = prepare(repo, lib="raise Exception()\ndef parse_item(source): return source\n")
    text = block("from pkg.lib import parse_item as f\nf()")
    lead, supported = corroborate(repo, list(items), text, "parse one item")
    assert supported and lead.record.title == "pkg/lib.py" and lead.lines == ("parse_item:2",)
    assert not corroborate(repo, list(items), text, "cattle pasture")[1]
    assert not corroborate(repo, [], text, "parse")
    omitted = [r.model_copy(update={"body": "another:1"}) for r in items]
    assert not corroborate(repo, omitted, text, "parse")
    (repo / "pkg/lib.py").write_text("def parse_item():pass\n")
    assert not corroborate(repo, list(items), text, "parse")


@pytest.mark.parametrize(
    "code",
    [
        {"one.pkg.lib": "def parse_item(): pass\n", "two.pkg.lib": "def parse_item(): pass\n"},
        {"lib": "def parse_item(): pass\nparse_item = 7\n"},
        {"lib": "def parse_item(): pass\ndef parse_item(): pass\n"},
        {"lib": "def parse_item(): pass\nfrom external import *\n"},
        {"lib": "class Tools:\n    def parse_item(self):pass\n"},
        {"lib": "__all__=['parse_item']\nfrom external import parse_item\n"},
    ],
)
def test_reexports_or_uncertain_origins_cannot_supply_a_hint(repo, code):
    _, items = prepare(repo, **code)
    text = block("from pkg.lib import parse_item\nparse_item()")
    assert corroborate(repo, list(items), text, "parse item") is None
