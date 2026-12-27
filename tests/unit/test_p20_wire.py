"""Node validates the actual staged adapter. No dsh, server or transport here."""

import shutil
import subprocess

import pytest

from integrations.dsh.first_contact.build import prepare

PROGRAM = r"""
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {assertHandoff,flashOptions,assertSelection} from "./flash.mjs";
import {unpack,host,view} from "./retrieval.mjs";

const digest = (item)=>createHash("sha256").update(JSON.stringify(item)).digest("hex");
const display={ranking:"LOCAL_HANDOFF",partial:false,evidence:[
  {kind:"IMPLEMENTATION_FACT",title:"root.py",text:"main:4"}],rules:[],wiki:[]};
const memory={...structuredClone(display),head:"a".repeat(40),revision:"b".repeat(40),
  snapshot:"c".repeat(64)};
const retrieval={requested:"handoff",decision:"ENTRY",ordering:"NONE",current:false,
  dense_hits:0,bm25_hits:0,parents:0,scored:0,reasons:[],parent_channels:[],parent_flow:[],
  task_bytes:21,query_bytes:21,admitted:0,lexical_protection:[],display_sha256:digest(display)};
function check(result) {
  const m = unpack(result,"handoff");
  assertHandoff(m,m[host]);
  assert.deepEqual(m[view],result.display);
  return m;
}
function sample(){return structuredClone({format:2,memory,display,retrieval});}
assert.equal(check(sample())[host].decision,"ENTRY");
const report=sample();
report.retrieval.decision="REPORT";
assert.equal(check(report)[host].decision,"REPORT");
const direct=sample();
direct.memory.ranking=direct.display.ranking="LOCAL_BM25";
direct.retrieval.display_sha256=digest(direct.display);
direct.retrieval.decision="DIRECT";
assert.equal(check(direct)[host].decision,"DIRECT");
assert.equal(flashOptions({}).retrieval,"handoff");
assert.throws(()=>assertSelection({model:"unknown",provider:"other"}));
for(const options of [{readerSocket:"/tmp/anything"},{retrieval:"lexical"},{details:false},
  {atlasLocal:true},{retrieval:"auto"},{retrieval:"vector"},{assessment:"assist"}])
  assert.throws(()=>flashOptions(options));
for (const mutate of [
  x=>x.format=1,
  x=>x.retrieval.requested="lexical",
  x=>x.retrieval.decision="DIRECT",
  x=>x.retrieval.decision="anything",
  x=>x.retrieval.ordering="DENSE",
  x=>x.retrieval.current=true,
  x=>x.retrieval.parents=1,
  x=>x.retrieval.dense_hits=1,
  x=>x.retrieval.scored=1,
  x=>x.retrieval.parent_flow=[{}],
  x=>x.retrieval.display_sha256="9".repeat(64),
  x=>x.memory.evidence[0].text="main:14",
  x=>x.memory.snapshot="a".repeat(40),
  x=>x.display.evidence[0].title="wrong.py",
  x=>x.display.retrieval=x.retrieval,
  x=>x.memory.minimum=[{status:"NOT_RUN"}],
  x=>x.retrieval.lexical_protection=[{reason:"PATH",position:1}],
  x=>x.memory.evidence[0].atlas_rank=1,
  x=>x.retrieval.reader={ordinal:1,wall_ms:1,keep_models:false,history_reused:0},
  x=>x.retrieval.entry_limit=1,
]) {
  const x=sample();
  mutate(x);
  assert.throws(()=>check(x));
}
"""


def test_adapter_contract(tmp_path):
    bundle = tmp_path / "profile"
    digest = prepare(bundle)
    assert digest == "a4da58355dc35236be54abf878204311e785d693af68c8c22e8ebb65568fc66b"
    node = shutil.which("node")
    assert node
    proc = subprocess.run(
        [node, "--input-type=module"],
        input=PROGRAM.encode(),
        cwd=bundle,
        timeout=15,
        capture_output=True,
        env={"PATH": "/usr/local/bin:/usr/bin:/bin"},
    )
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("name", ["../elsewhere", "missing/child"])
def test_output_cannot_escape_a_private_parent(tmp_path, name):
    with pytest.raises((ValueError, FileNotFoundError)):
        prepare(tmp_path / name)
