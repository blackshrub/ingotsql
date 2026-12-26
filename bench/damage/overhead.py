#!/usr/bin/python3
"""Measures what the integrity map costs.

All engines run at the same moment, in many short slices, so that other load on the machine hits them alike. Taking turns
was tried first and gave ranges from -24% to +68%, which says nothing. Next to the speed it counts the CPU time each
server uses for one transaction, which depends less on what else runs.

The data lives on a memory disk and does not fit in shared_buffers. Nearly every transaction then reads and writes pages
without a disk wait to hide behind, which is the hardest case for the map. It does not show the cost of syncing the
extra files: run it with --data on a real disk for that and look at checkpoint_ms.
"""
import argparse, json, os, random, re, statistics, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run

CONF = """
shared_buffers = 128MB
synchronous_commit = off
max_wal_size = 2GB
checkpoint_timeout = 1h
autovacuum = off
max_parallel_workers_per_gather = 0
max_parallel_maintenance_workers = 0
"""
OURS = "shared_preload_libraries = 'pg_selfheal'\npg_selfheal.source = '{peer}'\nintegrity_map = "
TICK = os.sysconf("SC_CLK_TCK")
SCAN = "SELECT sum(abalance) FROM pgbench_accounts"
LOAD = "CREATE TABLE l AS SELECT g AS id, repeat('x', 90) AS v FROM generate_series(1, 700000) g; CREATE INDEX ON l (id)"
MANY = "DO $$ BEGIN FOR i IN 1..300 LOOP EXECUTE format('CREATE TABLE t%s (id int PRIMARY KEY, v text)', i); END LOOP; END $$"
DROP = "DROP TABLE l; DO $$ BEGIN FOR i IN 1..300 LOOP EXECUTE format('DROP TABLE t%s', i); END LOOP; END $$"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--data", default="/mnt", help="where the databases go")
    ap.add_argument("--vanilla", required=True)
    ap.add_argument("--ours", required=True)
    ap.add_argument("--client", required=True)
    ap.add_argument("--scale", type=int, default=30)
    ap.add_argument("--rounds", type=int, default=16)
    a = ap.parse_args()
    conf = [f"postgresql={CONF}", f"map_off={CONF}{OURS}off\n", f"map_on={CONF}{OURS}on\n"]
    ns = argparse.Namespace(client=a.client, work=a.data, conf=conf, sql=[], env=[])
    servers = {n: run.Server(run.Engine(n, b, ns), "primary", 5501) for n, b in (("postgresql", a.vanilla), ("map_off", a.ours), ("map_on", a.ours))}

    def bench(s, *args):
        r = subprocess.run([s.e.client / "pgbench", "-h", s.e.dir / "s", "-p", "5501", "-U", "postgres", *args, "postgres"],
                           capture_output=True, text=True, env=s.e.env, timeout=120)
        if r.returncode:
            raise RuntimeError(r.stderr[-600:])
        return r.stdout

    def cpu(s):
        """CPU seconds the server has used, with its finished processes."""
        total = 0
        for pid in [s.proc.pid] + [int(x) for x in Path(f"/proc/{s.proc.pid}/task/{s.proc.pid}/children").read_text().split()]:
            try:
                f = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            except OSError:
                continue
            total += sum(map(int, f[11:15] if pid == s.proc.pid else f[11:13]))
        return total / TICK

    def slice_of(s, kind, *args):
        before = cpu(s)
        out = bench(s, "-n", "-c", "4", "-j", "2", "-M", "prepared", "-T", "1", *args)
        used, done = cpu(s) - before, int(re.search(r"actually processed: (\d+)", out)[1])
        return {f"{kind}_us": 1e6 / float(re.search(r"tps = ([\d.]+)", out)[1]), f"{kind}_cpu_us": used / done * 1e6}

    def ms(s, sql):
        t = time.perf_counter()
        s.sql(sql)
        return (time.perf_counter() - t) * 1000

    def prepare(s):
        s.e.cmd(s.e.bin / "initdb", "-D", s.data, "-U", "postgres", "-A", "trust", "-E", "UTF8", "--locale=C", "--no-sync")
        s.configure()
        s.start()
        bench(s, "-i", "-q", "-s", str(a.scale))
        s.sql("CHECKPOINT")

    got, rnd = {n: {} for n in servers}, random.Random(1)
    try:
        with ThreadPoolExecutor(3) as pool:
            def everywhere(f):
                for n, m in zip(servers, pool.map(f, servers.values())):
                    for k, v in m.items():
                        got[n].setdefault(k, []).append(v)
            list(pool.map(prepare, servers.values()))
            for i in range(a.rounds):
                everywhere(lambda s: slice_of(s, "read", "-S"))
                everywhere(lambda s: slice_of(s, "write", "-N"))
                if i % 3 == 0:
                    everywhere(lambda s: {"scan_ms": ms(s, SCAN)})
                    everywhere(lambda s: {"load_and_index_700k_rows_ms": ms(s, LOAD)})
                    everywhere(lambda s: {"create_300_tables_ms": ms(s, MANY)})
                    everywhere(lambda s: {"checkpoint_ms": ms(s, "CHECKPOINT")})
                    list(pool.map(lambda s: s.sql(DROP), servers.values()))
    finally:
        for s in servers.values():
            s.stop()
    out = {"scale": a.scale, "rounds": a.rounds, "raw": got, "cost_percent": {}}

    def cost(k, base, other):
        ratio = [(o / b - 1) * 100 for b, o in zip(got[base][k], got[other][k])]
        again = sorted(statistics.median(rnd.choices(ratio, k=len(ratio))) for _ in range(4000))
        out["cost_percent"][f"{k}: {other} against {base}"] = {"median": round(statistics.median(ratio), 1), "low": round(again[100], 1), "high": round(again[3899], 1)}
        return f"{statistics.median(ratio):+.1f}% ({again[100]:+.1f} to {again[3899]:+.1f})"

    print("Lower is better. Extra cost: median and its 95% interval.\n\n| | postgresql | map off | map on | map on against map off | map off against postgresql | map on against postgresql |\n| --- | --- | --- | --- | --- | --- | --- |")
    for k in got["map_on"]:
        med = [f"{statistics.median(got[n][k]):.1f}" for n in servers]
        print(f"| {k} | {' | '.join(med)} | {cost(k, 'map_off', 'map_on')} | {cost(k, 'postgresql', 'map_off')} | {cost(k, 'postgresql', 'map_on')} |")
    (Path(a.work) / "overhead.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
