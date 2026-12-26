#!/usr/bin/python3
"""Moves one data directory between PostgreSQL 19 and our build and back, also after a kill -9, and through pg_upgrade.

The map must notice that somebody else wrote the pages. So no healthy page may be reported as damaged, and no row may
differ from what was written.
"""
import argparse, json, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run
from crash import ALARM, NEW_MAP, READ_ALL, map_id, slay

CONTENT = "SELECT count(*), sum(v), sum(hashtextextended(t::text, 0)) FROM t"


def server(a, name, bindir):
    e = run.Engine(name, bindir, argparse.Namespace(client=a.client, work=a.work, conf=[f"{name}=shared_buffers = 4MB\n"], sql=[], env=[]))
    return run.Server(e, "data", 5501)


def alarms(s):
    return [x[:200] for x in (s.e.dir / "data.log").read_text(errors="replace").splitlines() if ALARM.search(x) and NEW_MAP not in x]


def initdb(s):
    s.e.cmd(s.e.bin / "initdb", "-D", s.data, "-U", "postgres", "-A", "trust", "-E", "UTF8", "--locale=C", "--no-sync")
    s.configure()


def swap(a):
    s = server(a, "swap", a.vanilla)
    r, builds = {"steps": []}, {"postgresql": Path(a.vanilla), "ours": Path(a.ours)}
    initdb(s)
    expected = None
    for n, (who, end) in enumerate([("postgresql", "stop"), ("ours", "stop"), ("ours", "kill"), ("ours", "stop"), ("postgresql", "stop"), ("ours", "kill"),
                                    ("postgresql", "kill"), ("ours", "stop"), ("postgresql", "kill"), ("ours", "stop")]):
        s.e.bin = builds[who]
        s.start()
        if n == 0:
            s.sql("CREATE EXTENSION pg_prewarm; CREATE TABLE t AS SELECT g AS id, 0::bigint AS v, repeat('t', 100) AS pad FROM generate_series(1, 30000) g; ALTER TABLE t ADD PRIMARY KEY (id)")
        s.sql(READ_ALL)
        before = s.sql(CONTENT)
        ok = expected in (None, before)
        s.sql(f"UPDATE t SET v = v + {n + 1} WHERE id % 3 = {n % 3}; VACUUM t")
        if n % 4 == 3:
            s.sql("CHECKPOINT")
        expected = s.sql(CONTENT)
        r["steps"].append({"by": who, "ended_with": end, "content_ok": ok, "map": f"{map_id(s):x}" if (s.data / "pg_integrity/state").exists() else None})
        s.stop() if end == "stop" else slay(s)
    r["false_alarms"] = alarms(s)
    r["passed"] = not r["false_alarms"] and all(x["content_ok"] for x in r["steps"])
    return r


def upgrade(a, mode):
    old, new = server(a, f"old_{mode}", a.vanilla), server(a, f"new_{mode}", a.ours)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(initdb, (old, new)))
    old.start()
    old.sql("CREATE EXTENSION pg_prewarm; CREATE TABLE t AS SELECT g AS id, g::bigint AS v, repeat('t', 100) AS pad FROM generate_series(1, 30000) g; ALTER TABLE t ADD PRIMARY KEY (id); VACUUM t")
    before = old.sql(CONTENT)
    old.stop()
    new.e.env["TMPDIR"] = str(new.e.dir)
    run.subprocess.run([new.e.bin / "pg_upgrade", "-b", old.e.bin, "-B", new.e.bin, "-d", old.data, "-D", new.data, "-U", "postgres", f"--{mode}", "-s", new.e.dir / "s", "--no-sync"],
                       cwd=new.e.dir, env=new.e.env, check=True, capture_output=True, text=True, timeout=100)
    new.start()
    new.sql(READ_ALL)
    r = {"mode": mode, "content_ok": new.sql(CONTENT) == before}
    new.sql("UPDATE t SET v = v + 1; VACUUM t; CHECKPOINT")
    new.stop()
    new.start()
    new.sql(READ_ALL)
    new.stop()
    r["false_alarms"] = alarms(new)
    r["passed"] = r["content_ok"] and not r["false_alarms"]
    return r


def safe(f, *args):
    try:
        return f(*args)
    except Exception as x:
        return {"test": [f.__name__, *args[1:]], "passed": False, "problem": f"{type(x).__name__}: {x} {getattr(x, 'stdout', '') or ''}"[-1500:]}


def main():
    ap = argparse.ArgumentParser()
    for o in ("--work", "--vanilla", "--ours", "--client"):
        ap.add_argument(o, required=True)
    a = ap.parse_args()
    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(safe, swap, a)] + [pool.submit(safe, upgrade, a, m) for m in ("copy", "link", "swap")]
        results = [j.result() for j in jobs]
    (Path(a.work) / "swap.json").write_text(json.dumps(results, indent=1))
    for r in results:
        print(r)
    print("PASS" if all(r["passed"] for r in results) else "FAIL")
    sys.exit(0 if all(r["passed"] for r in results) else 1)


if __name__ == "__main__":
    main()
