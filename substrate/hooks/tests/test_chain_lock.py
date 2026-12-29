"""FM-027: two hooks saving in the same second must both keep their block and their checkpoints."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

WORKER = """
import sys, io, contextlib
sys.path.insert(0, sys.argv[1]); import chain
for i in range(int(sys.argv[3])):
    with contextlib.redirect_stdout(io.StringIO()):
        chain.add_checkpoint(f"CP-{sys.argv[2]}-{i}.")
        b = chain.append_block(f"AP-{sys.argv[2]}-{i}.", "r") if i % 2 else chain.finalize("T")
    print(b["hash"] if b else "-", flush=True)
"""


def load(d):
    blocks = [json.loads(f.read_bytes()) for f in sorted((d / "blocks").glob("block-*.json"))]
    return sorted(blocks, key=lambda b: b["id"]), json.loads((d / "index.json").read_bytes())


def start(d, writers, each):
    shutil.copy(Path(__file__).resolve().parents[1] / "chain.py", d / "chain.py")
    (d / "worker.py").write_bytes(WORKER.encode())
    return [subprocess.Popen([sys.executable, str(d / "worker.py"), str(d), f"w{w}", str(each)],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE) for w in range(writers)]


def test_many_writers_lose_nothing(tmp_path):
    out = [p.communicate(timeout=60) for p in start(tmp_path, 8, 8)]
    assert all(not err for _, err in out), out
    said = {h for o, _ in out for h in o.decode().split() if h != "-"}
    blocks, index = load(tmp_path)
    assert said == {b["hash"] for b in blocks}
    assert [e["hash"] for e in index["blocks"]] == [b["hash"] for b in blocks]
    assert all(b["parent"] == a["hash"] for a, b in zip(blocks, blocks[1:]))
    text = "".join(f.read_bytes().decode() for f in [*tmp_path.glob("blocks/*"), *tmp_path.glob("pending/cp-*")])
    for w in range(8):
        for i in range(8):
            assert text.count(f"CP-w{w}-{i}.") >= 1
            assert i % 2 == 0 or f"AP-w{w}-{i}." in text


def test_block_the_index_missed_is_kept(tmp_path):
    [p.communicate(timeout=60) for p in start(tmp_path, 1, 2)]
    blocks, index = load(tmp_path)
    index["blocks"].pop()  # as if the writer died between its block and the index
    index["head"] = blocks[-1]["parent"]
    (tmp_path / "index.json").write_bytes(json.dumps(index).encode())
    [p.communicate(timeout=60) for p in start(tmp_path, 1, 2)]
    after, index = load(tmp_path)
    assert [b["hash"] for b in after[:2]] == [b["hash"] for b in blocks]
    assert len(index["blocks"]) == len(after) == 4
    assert all(b["parent"] == a["hash"] for a, b in zip(after, after[1:]))
