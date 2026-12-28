"""Qualification and private task custody. No client, network or payment route."""

import sys
from pathlib import Path

from . import boxes, custody, grading, packet
from .core import HERE, digest, disconnected, isolated_main, load, need, save


def main():
    disconnected()
    (mode,) = sys.argv[1:]
    if mode == "upstream":
        data = boxes.upstream()
        print("CLEAN", sum(k["passed"] for k in data.values()), flush=True)
    elif mode == "qualify":
        output = Path("/output")
        need(not list(output.iterdir()), "PRESERVE")
        tasks = packet.packets(Path("/packets"))
        code = packet.fingerprint()
        upstream = boxes.upstream()
        save(output / "upstream.json", upstream)
        for i, task in tasks.items():
            data = grading.qualify(task)
            save(output / f"{i}.json", dict(code=code, candidate=digest(task), rows=data))
        need(
            code == packet.fingerprint() and tasks == packet.packets(Path("/packets")),
            "CHANGED",
        )
        save(output / "complete.json", {"code": code, "roster": digest(list(tasks.values()))})
        print("QUALIFIED", len(tasks), code, flush=True)
        print("CLEAN", flush=True)
    elif mode in ("seal", "audit"):
        custody.baseline()
        if mode == "seal":
            note = custody.seal(Path("/packets"), Path("/proof"), Path("/output"))
        else:
            note = load(HERE / "seal.json")
            custody.audit(Path("/vault"), note)
        for role, stat in note["receipt"]["payload"]["counts"].items():
            print(
                "VERIFIED",
                role,
                stat["tickets"],
                stat["installation_paths"],
                stat["executions"],
                flush=True,
            )
        print("COMMITMENT", digest(note), flush=True)
        print("CLEAN", flush=True)
    else:
        raise ValueError


if __name__ == "__main__":
    isolated_main(main)
