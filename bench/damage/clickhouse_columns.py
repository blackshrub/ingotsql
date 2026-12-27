#!/usr/bin/python3
"""Damages the first block of small column files of ClickHouse in the way rivals.py does, then asks 200 questions about the rows: which answers are
old, and does ClickHouse say so? Every row has ver 2 and had ver 1 before.

Usage: clickhouse_columns.py --work DIR --clickhouse PROGRAM   (through sandbox.sh, like rivals.py)"""
import argparse, collections, importlib.util, json, random, re
from pathlib import Path
spec = importlib.util.spec_from_file_location("rivals", Path(__file__).with_name("rivals.py")); r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)
p = argparse.ArgumentParser(); p.add_argument("--work"); p.add_argument("--clickhouse"); a = p.parse_args()
e, found = r.ClickHouse(a.clickhouse, None), {}
right = {n: sum(1250 + i % 977 for i in range(n * 500 + 1, n * 500 + 501)) for n in range(200)}
def up():
    if problem := e.start(300): raise SystemExit(problem)
try:
    r.LIVE.mkdir(); e.prepare(); up()
    for root, step in ((r.OLD, e.load), (r.NEW, e.update)):
        for table in e.tables:
            out, err = e.ask(step(table)); assert not err, err[-500:]
        e.settle(); e.stop(); r.copy(r.LIVE, root)
        if root == r.OLD: up()
    olds, news = (e.files(x, "acc") for x in (r.OLD, r.NEW))
    for name in ("none", "ver.bin", "balance.bin", "id.bin"):
        file = next((f for f in news if f.name == name), news[0]); good = r.block(e, r.NEW, file, 0)
        for kind in ("torn", "lost_write"):
            r.copy(r.NEW, r.LIVE); bad = good if name == "none" else r.broken(e, kind, file, 0, good, random.Random(1), [(f, 0) for f in news], olds)
            with open(r.LIVE / file, "r+b") as f: f.write(bad)
            up(); out, err = e.ask("".join(f"SELECT {n}, min(ver), max(ver), sum(balance) FROM acc WHERE id BETWEEN {n * 500 + 1} AND {n * 500 + 500};\n" for n in range(200)))
            rows, got = [x.split("\t") for x in out.splitlines()], collections.Counter()
            for n, lo, hi, total in rows: got[f"ver {lo} to {hi}, balance {'right' if int(total) == right[int(n)] else 'wrong'}"] += 1
            found[f"{name} {kind}"] = dict(size=(r.NEW / file).stat().st_size, changed=bad != good, answers=dict(got), without_answer=200 - len(rows), errors=err.count("Code:"), kinds=dict(collections.Counter(re.findall(r"Checksum doesn't match|CORRUPTED_DATA|Cannot decompress|Unknown codec[^:]*|Size of compressed", err))))
            print(name, kind, json.dumps(found[f"{name} {kind}"]), flush=True); r.slay(); e.procs = []
    (Path(a.work) / "check.json").write_text(json.dumps(found, indent=1))
finally: r.slay()
