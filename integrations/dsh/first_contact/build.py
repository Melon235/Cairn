"""Build a distinct, opt-in dsh profile from pinned inputs without editing the trial."""

import hashlib
import os
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
INPUTS = {
    "package.json": "bd183843128898f481b510df7c2baadb6fc1ed1e7a6c3afb0af36b98fcd0599d",
    "install.mjs": "95bfbe366484d17ccfe2a5cb370deab1f5d66ba410f860e4137b8111b9a3ce19",
    "index.mjs": "5e07f5f795b50809777353a3bdeb4248169732151408ce424891782dc0cb0d46",
    "flash.mjs": "cf8d4dfe62c351902e5603b923968b28bbca9585602090b57343e41529fb75ea",
    "assessment.mjs": "b45501d1682337a01d22d02c2f945cce23fd8397e941802aa350fb9f9937afbd",
    "assessment-view.mjs": "f7227263fa271e58a48536778f06143b6a7bacfe8bb8533f10fa8bf2f9bde792",
    "turn-ledger.mjs": "8526c91cc29245b0e19dbddfeaa71a1f3a9a864e0218661f22da8cc446bf1148",
    "final-answer.mjs": "2917493e338e88a400636d9a4dab7cf6683d46687f058edf84f411ffeaff836f",
    "trace.mjs": "d120e77a84ae79e0d83a094498bde22c73a996cc7731f26cbda8c1f66595df70",
    "context.mjs": "b56b61edb857734989b974edca145eba8ea4e9dac7439dca709692ee08e37a1b",
    "verification.mjs": "ce0efaee1bb2ee806e5789c651781132f99165a032a9d47753dd210aed4569ef",
    "sources.mjs": "5778c91f367c8e6dc535151727e74c460ddce3596b291f1d01e608fc7e252cbf",
    "retrieval.mjs": "73974ec2396c126bb46a467253409d6be016e719d7de7b345eb4e709a63d07d2",
    "reader.mjs": "ef3df8d4e0d8996ce7e6691afb57b726a896feb6a4926bcdb4928520f1d562f8",
    "history.mjs": "c2e85ab143827a51b0f49be5b73b92f3384adb76902a30b67985ffd05f0289e1",
}


def require(condition):
    if not condition:
        raise ValueError("Unexpected dsh client source or installation path")


def transform(file, text):
    def change(a, b, count=1):
        nonlocal text
        require(text.count(a) == count)
        text = text.replace(a, b)

    if file == "flash.mjs":
        change(
            "options.atlasLocal ||",
            "options.atlasLocal || options.readerSocket !== undefined ||",
        )
        change('"lexical"', '"handoff"', 4)
        change("lexical recall", "handoff recall")
        change("assertLexical", "assertHandoff")
        change(
            'memory?.ranking !== "LOCAL_BM25"',
            'memory?.ranking !== (stats?.decision === "DIRECT" ? "LOCAL_BM25" : "LOCAL_HANDOFF")',
        )
        change("stats.reader?.keep_models ||", "stats.reader !== undefined ||")
    elif file == "index.mjs":
        change('"lexical"', '"handoff"', 3)
        change("assertLexical", "assertHandoff", 2)
        change(
            "    assertHandoff(memory, memory[host]);",
            """    assertHandoff(memory, memory[host]);
    if (memory[host].task_bytes !== Buffer.byteLength(task) || memory[host].query_bytes < 1 ||
        memory[host].query_bytes > 131072) throw new Error("Cairn handoff text drift");""",
        )
    elif file == "trace.mjs":
        change(
            'const ranking = ["LOCAL_BM25",', 'const ranking = ["LOCAL_HANDOFF", "LOCAL_BM25",'
        )
    elif file == "retrieval.mjs":
        change(
            'const decisions = new Set(["auto", "lexical", "vector", "atlas-required", "atlas-local"]);',
            """import {createHash} from "node:crypto";
const decisions = new Set(["handoff"]);
const branches = new Set(["ABSENT","AMBIGUOUS","DIRECT","SYMBOL","ENTRY","MATCH","PREVIOUS","CONTINUATION","REPORT"]);""",
        )
        change('retrieval ?? "auto"', 'retrieval ?? "handoff"')
        change(
            "Expected --retrieval auto, vector, atlas-required or lexical",
            "Expected --retrieval handoff",
        )
        change('requested === "lexical" ||', 'requested === "handoff" ||')
        change(
            "memory?.ranking === rankings[data.ordering] &&",
            """branches.has(data.decision) && data.ordering === "NONE" && !data.reader && !data.timings &&
    data.parent_flow?.length === 0 && Array.isArray(data.lexical_protection) &&
    (data.decision === "DIRECT" || data.lexical_protection.length === 0) &&
    memory?.ranking === (data.decision === "DIRECT" ? "LOCAL_BM25" : "LOCAL_HANDOFF") &&
    /^[a-f0-9]{64}$/.test(memory.snapshot ?? "") &&
    display && Object.keys(display).every(k => ["ranking","evidence","rules","wiki","partial",
      "more","minimum","entries","links","degraded"].includes(k)) &&
    createHash("sha256").update(JSON.stringify(display)).digest("hex") === data.display_sha256 &&""",
        )
        change(
            "value: { requested, current, ordering,",
            "value: { decision:data.decision, display_sha256:data.display_sha256, requested, current, ordering,",
        )
    return text


def files(source=BASE):
    result = {}
    for name, expected in INPUTS.items():
        path = source / name
        require(path.is_file() and path.resolve() == path and path.stat().st_nlink == 1)
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == expected)
        result[name] = transform(name, raw.decode()).encode()
    return result


def prepare(directory):
    """Use a new, private directory in a trusted host-owned parent."""
    parent = directory.parent
    require(
        directory.is_absolute()
        and parent.resolve() == parent
        and not directory.exists()
        and not directory.is_symlink()
        and parent.stat().st_uid == os.getuid()
        and not parent.stat().st_mode & 0o077
    )
    bundle = files()
    with tempfile.TemporaryDirectory(dir=parent) as temp:
        ready = Path(temp) / "plugin"
        ready.mkdir(mode=0o700)
        for name, content in bundle.items():
            with (ready / name).open("xb") as stream:
                stream.write(content)
            (ready / name).chmod(0o400)
        ready.rename(directory)
    return hashlib.sha256(
        b"".join(
            name.encode() + b"\0" + hashlib.sha256(raw).digest()
            for name, raw in sorted(bundle.items())
        )
    ).hexdigest()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(2)
    print(prepare(Path(sys.argv[1])))
