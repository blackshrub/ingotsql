#!/usr/bin/python3
"""Measures what the integrity map costs.

All engines run at the same moment, so that other load on the machine hits them alike. Taking turns was tried first and gave
ranges from -24% to +68%, which says nothing. Every round starts new servers with new data. A server keeps the same place in
memory until it stops, and that alone changes its speed by a few percent. With one start for all rounds the same machine gave
+9% in one run and +1% in the next, both with a narrow interval.

Next to the speed it counts the CPU time each server uses for one transaction, which depends less on what else runs. Linux
counts it for the control group of the server. Adding up the processes in /proc missed some that had just ended.

Every engine writes the same number of transactions. With a fixed time the faster one changed more pages, and the scan that
comes next had more to do in that engine. The first one to finish leaves the disk to the others, which helps the slower ones.

With --earlier it compares older builds of ours with this one, all with the map. That shows what the patches since then have
changed.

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
GROUP = Path("/sys/fs/cgroup" + Path("/proc/self/cgroup").read_text().split("::")[1].strip())
SCAN = "SELECT sum(abalance) FROM pgbench_accounts"
LOAD = "CREATE TABLE l AS SELECT g AS id, repeat('x', 90) AS v FROM generate_series(1, 700000) g; CREATE INDEX ON l (id)"
MANY = "DO $$ BEGIN FOR i IN 1..300 LOOP EXECUTE format('CREATE TABLE t%s (id int PRIMARY KEY, v text)', i); END LOOP; END $$"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--data", default="/mnt", help="where the databases go")
    ap.add_argument("--vanilla")
    ap.add_argument("--earlier", action="append", default=[], metavar="NAME=BINDIR", help="an older build of ours, instead of --vanilla")
    ap.add_argument("--ours", required=True)
    ap.add_argument("--client", required=True)
    ap.add_argument("--scale", type=int, default=30)
    ap.add_argument("--rounds", type=int, default=20)
    ap.add_argument("--seconds", type=int, default=2, help="how long pgbench reads in a round")
    ap.add_argument("--writes", type=int, default=60000, help="how many write transactions follow, the same number for every engine")
    a = ap.parse_args()
    earlier = dict(e.split("=", 1) for e in a.earlier)
    builds = {**earlier, "map_on": a.ours} if earlier else {"postgresql": a.vanilla, "map_off": a.ours, "map_on": a.ours}
    pairs = [(n, "map_on") for n in earlier] or [("map_off", "map_on"), ("postgresql", "map_off"), ("postgresql", "map_on")]
    conf = [f"postgresql={CONF}", f"map_off={CONF}{OURS}off\n"] + [f"{n}={CONF}{OURS}on\n" for n in (*earlier, "map_on")]
    ns = argparse.Namespace(client=a.client, work=a.data, conf=conf, sql=[], env=[])

    def bench(s, *args):
        r = subprocess.run([s.e.client / "pgbench", "-h", s.e.dir / "s", "-p", "5501", "-U", "postgres", *args, "postgres"],
                           capture_output=True, text=True, env=s.e.env, timeout=120)
        if r.returncode:
            raise RuntimeError(r.stderr[-600:])
        return r.stdout

    def count_cpu(s):
        """Moves the server to a control group of its own. The processes that it starts later follow it."""
        group = GROUP / s.e.name
        group.mkdir(exist_ok=True)
        (group / "cgroup.procs").write_text(str(s.proc.pid))
        for pid in Path(f"/proc/{s.proc.pid}/task/{s.proc.pid}/children").read_text().split():
            try:
                (group / "cgroup.procs").write_text(pid)
            except ProcessLookupError:      # it has just ended
                pass

    def cpu(s):
        """CPU seconds the server has used, with its finished processes."""
        return int((GROUP / s.e.name / "cpu.stat").read_text().split()[1]) / 1e6

    def slice_of(s, kind, *args):
        before = cpu(s)
        out = bench(s, "-n", "-c", "4", "-j", "2", "-M", "prepared", *args)
        used, done = cpu(s) - before, int(re.search(r"actually processed: (\d+)", out)[1])
        return {f"{kind}_us": 1e6 / float(re.search(r"tps = ([\d.]+)", out)[1]), f"{kind}_cpu_us": used / done * 1e6}

    def ms(s, sql):
        t = time.perf_counter()
        s.sql(sql)
        return (time.perf_counter() - t) * 1000

    def prepare(name):
        s = servers[name] = run.Server(run.Engine(name, builds[name], ns), "primary", 5501)
        s.e.cmd(s.e.bin / "initdb", "-D", s.data, "-U", "postgres", "-A", "trust", "-E", "UTF8", "--locale=C", "--no-sync")
        s.configure()
        s.start()
        count_cpu(s)
        bench(s, "-i", "-q", "-s", str(a.scale))
        s.sql("CHECKPOINT")

    servers, got, rnd = {}, {n: {} for n in builds}, random.Random(1)
    try:
        with ThreadPoolExecutor(3) as pool:
            def everywhere(f):
                for n, m in zip(builds, pool.map(f, [servers[n] for n in builds])):
                    for k, v in m.items():
                        got[n].setdefault(k, []).append(v)
            for _ in range(a.rounds):
                list(pool.map(prepare, builds))
                everywhere(lambda s: slice_of(s, "read", "-S", "-T", str(a.seconds)))
                everywhere(lambda s: slice_of(s, "write", "-N", "-t", str(a.writes // 4)))
                everywhere(lambda s: {"scan_ms": ms(s, SCAN)})
                everywhere(lambda s: {"load_and_index_700k_rows_ms": ms(s, LOAD)})
                everywhere(lambda s: {"create_300_tables_ms": ms(s, MANY)})
                everywhere(lambda s: {"checkpoint_ms": ms(s, "CHECKPOINT")})
                list(pool.map(run.Server.stop, servers.values()))
    finally:
        for s in servers.values():
            s.stop()
    out = {"scale": a.scale, "rounds": a.rounds, "writes": a.writes, "raw": got, "cost_percent": {}}

    def cost(k, base, other):
        ratio = [(o / b - 1) * 100 for b, o in zip(got[base][k], got[other][k])]
        again = sorted(statistics.median(rnd.choices(ratio, k=len(ratio))) for _ in range(4000))
        out["cost_percent"][f"{k}: {other} against {base}"] = {"median": round(statistics.median(ratio), 1), "low": round(again[100], 1), "high": round(again[3899], 1)}
        return f"{statistics.median(ratio):+.1f}% ({again[100]:+.1f} to {again[3899]:+.1f})"

    print("Lower is better. Extra cost: median and its 95% interval.\n")
    print("|".join(["", " ", *(f" {n} " for n in builds), *(f" {other} against {base} " for base, other in pairs), ""]))
    print("|" + " --- |" * (1 + len(builds) + len(pairs)))
    for k in got["map_on"]:
        print("|".join(["", f" {k} ", *(f" {statistics.median(got[n][k]):.1f} " for n in builds), *(f" {cost(k, *p)} " for p in pairs), ""]))
    (Path(a.work) / "overhead.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
