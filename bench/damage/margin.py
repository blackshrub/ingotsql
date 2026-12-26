#!/usr/bin/python3
"""Measures what it costs not to trust the disk: crash_recovery_margin at its default, at 0, and PostgreSQL 19.

Every engine has a synchronous standby, everything is on a real disk with fsync on. They run the same load at the same
moment, in many short slices, so that other load on the machine hits them alike. At the end of each run all primaries are
killed under load. One copy of the data starts again as it is, a second one after what looks like a restart of the machine.
"""
import argparse, json, random, re, shutil, statistics, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import powercut, run

CONF = """
fsync = on
shared_buffers = 128MB
checkpoint_timeout = 30s
max_wal_size = 4GB
autovacuum = off
max_wal_senders = 4
synchronous_standby_names = '*'
"""
OURS = "shared_preload_libraries = 'pg_selfheal'\npg_selfheal.source = '{peer}'\ncrash_recovery_margin = "
LOAD = "CREATE TABLE l AS SELECT g AS id, repeat('x', 90) AS v FROM generate_series(1, 350000) g; CREATE INDEX ON l (id)"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--vanilla", required=True)
    ap.add_argument("--ours", required=True)
    ap.add_argument("--client", required=True)
    ap.add_argument("--scale", type=int, default=30)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--rounds", type=int, default=8)
    ap.add_argument("--seconds", type=int, default=3)
    ap.add_argument("--warmup", type=int, default=0, help="seconds of load before the first slice. In the first minute our "
                    "build cannot reuse WAL files yet, because the margin still needs all of them")
    a = ap.parse_args()
    conf = [f"postgresql={CONF}", f"margin_0={CONF}{OURS}0\n", f"margin_60={CONF}{OURS}60\n"]
    ns = argparse.Namespace(client=a.client, work=a.work, conf=conf, sql=[], env=[])
    engines = {n: run.Engine(n, b, ns) for n, b in (("postgresql", a.vanilla), ("margin_0", a.ours), ("margin_60", a.ours))}
    first, second, got, rnd = {}, {}, {n: {} for n in engines}, random.Random(1)

    def bench(s, *args):
        r = subprocess.run([s.e.client / "pgbench", "-h", s.e.dir / "s", "-p", "5501", "-U", "postgres", *args, "postgres"],
                           capture_output=True, text=True, env=s.e.env, timeout=300, cwd=s.e.dir)
        if r.returncode:
            raise RuntimeError(r.stderr[-600:])
        return r.stdout

    def prepare(n):
        s, standby = first[n], second[n]
        s.e.cmd(s.e.bin / "initdb", "-D", s.data, "-U", "postgres", "-A", "trust", "-E", "UTF8", "--locale=C", "--no-sync")
        s.configure()
        subprocess.run(["sync", "-f", s.e.dir], check=True)  # what earlier work left to write would delay the start
        s.launch()
        s.wait_ready(120)
        s.sql("SET synchronous_commit = local; ALTER SYSTEM SET synchronous_commit = 'local'; SELECT pg_reload_conf()")
        if n != "postgresql":
            s.sql("CREATE EXTENSION pg_selfheal")
        bench(s, "-i", "-q", "-s", str(a.scale))
        s.sql("ALTER SYSTEM RESET synchronous_commit")
        s.stop()
        shutil.copytree(s.data, standby.data)
        standby.configure()
        with open(standby.data / "postgresql.conf", "a") as f:
            f.write(f"primary_conninfo = 'host={s.e.dir / 's'} port=5501 user=postgres'\nsynchronous_standby_names = ''\n")
        (standby.data / "standby.signal").touch()
        subprocess.run(["sync", "-f", s.e.dir], check=True)
        s.launch()
        standby.launch()
        standby.wait_ready(120)
        s.wait_ready(120)

    def slice_of(n):
        for f in engines[n].dir.glob("log.*"):
            f.unlink()
        out = bench(first[n], "-n", "-c", "16", "-j", "4", "-M", "prepared", "-T", str(a.seconds), "-l", "--log-prefix=log")
        times = sorted(int(x.split()[2]) for f in engines[n].dir.glob("log.*") for x in f.read_text().splitlines())
        return {"transactions_per_s": float(re.search(r"tps = ([\d.]+)", out)[1]), "median_ms": times[len(times) // 2] / 1000, "p99_ms": times[len(times) * 99 // 100] / 1000}

    def warm_up(n):
        bench(first[n], "-n", "-c", "16", "-j", "4", "-M", "prepared", "-T", str(a.warmup))

    def load(n):
        began = time.perf_counter()
        first[n].sql(LOAD)
        took = (time.perf_counter() - began) * 1000
        first[n].sql("DROP TABLE l")
        return {"load_and_index_350k_rows_ms": took}

    def cut(n):
        """Stops the primary without a checkpoint, and starts it twice from the same state."""
        s = first[n]
        size = sum(f.stat().st_size for f in (s.data / "pg_wal").iterdir() if f.is_file()) / 2**20
        busy = pool.submit(lambda: subprocess.run([s.e.client / "pgbench", "-h", s.e.dir / "s", "-p", "5501", "-U", "postgres", "-n", "-c", "16", "-j", "4", "-M", "prepared", "-T", "20", "postgres"], capture_output=True, env=s.e.env))
        time.sleep(4)
        s.proc.send_signal(3)
        s.proc.wait(20)
        busy.result()
        again = run.Server(s.e, "again", 5501)
        shutil.copytree(s.data, again.data)
        took = {"wal_on_disk_mb": size}
        for what, server in (("start_after_kill_ms", s), ("start_after_power_cut_ms", again)):
            if server is again:
                control = again.data / "global/pg_control"
                powercut.another_boot(control)
                powercut.edit_control(control, 176, powercut.file_id(control))  # it should not look like a copy
            began = time.perf_counter()
            server.start()
            took[what] = (time.perf_counter() - began) * 1000
            server.proc.send_signal(3)
            server.proc.wait(20)
        return took

    def everywhere(f):
        for n, m in zip(engines, list(pool.map(f, engines))):
            for k, v in m.items():
                got[n].setdefault(k, []).append(v)

    with ThreadPoolExecutor(6) as pool:
        for _ in range(a.runs):
            first.update({n: run.Server(e, "primary", 5501) for n, e in engines.items()})
            second.update({n: run.Server(e, "standby", 5502) for n, e in engines.items()})
            try:
                list(pool.map(prepare, engines))
                if a.warmup:
                    list(pool.map(warm_up, engines))
                for _ in range(a.rounds):
                    everywhere(slice_of)
                    everywhere(load)
                everywhere(cut)
            finally:
                for s in [*first.values(), *second.values()]:
                    s.stop()
                for e in engines.values():
                    for d in ("primary", "standby", "again"):
                        shutil.rmtree(e.dir / d, ignore_errors=True)
    out = {"scale": a.scale, "runs": a.runs, "rounds": a.rounds, "seconds": a.seconds, "warmup": a.warmup, "raw": got, "difference_percent": {}}

    def difference(k, base, other):
        ratio = [(o / b - 1) * 100 for b, o in zip(got[base][k], got[other][k])]
        if len(ratio) < 5:
            return f"{statistics.median(ratio):+.1f}%"
        again = sorted(statistics.median(rnd.choices(ratio, k=len(ratio))) for _ in range(4000))
        out["difference_percent"][f"{k}: {other} against {base}"] = {"median": round(statistics.median(ratio), 1), "low": round(again[100], 1), "high": round(again[3899], 1)}
        return f"{statistics.median(ratio):+.1f}% ({again[100]:+.1f} to {again[3899]:+.1f})"

    print("Difference: median and its 95% interval.\n\n| | postgresql | margin 0 | margin 60 | margin 60 against 0 | margin 60 against postgresql |\n| --- | --- | --- | --- | --- | --- |")
    for k in got["postgresql"]:
        print(f"| {k} | {' | '.join(f'{statistics.median(got[n][k]):.1f}' for n in engines)} | {difference(k, 'margin_0', 'margin_60')} | {difference(k, 'postgresql', 'margin_60')} |")
    (Path(a.work) / "margin.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
