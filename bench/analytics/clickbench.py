#!/usr/bin/python3
"""ClickBench on one machine: load, size on disk and the 43 queries, for builds of PostgreSQL, DuckDB and ClickHouse.

ClickBench belongs to ClickHouse, Inc. (CC BY-NC-SA 4.0). Its tables and queries are read from a copy of its repository
(--bench) and are not part of this one. Settings and load commands are the ones it uses for each database.

Before the first run of a query the database stops and its files leave the kernel's cache, so that run is cold. The rest
of the machine keeps its cache. "Hot" is the faster one of the second and the third run. DuckDB does all three runs in one
process and keeps its own cache that way. ClickBench starts it again for each run.

The second form compares finished runs: clickbench.py --compare OUT WORKDIR...
"""
import argparse, hashlib, json, math, os, re, resource, shutil, subprocess, sys, time
from pathlib import Path

ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "HOME": "/nonexistent"}
ROWS = 99_997_497


def call(*args, text=None):
    r = subprocess.run([str(x) for x in args], input=text, capture_output=True, text=True, errors="replace", env=ENV)
    if r.returncode:
        raise RuntimeError(f"{Path(str(args[0])).name}: {(r.stderr or r.stdout).strip()[-600:]}")
    return r


GROUP = Path("/sys/fs/cgroup" + Path("/proc/self/cgroup").read_text().split("::")[1].strip())


def server_cpu():
    """CPU seconds of the sandbox so far, without this script and the clients that have ended."""
    own = [resource.getrusage(who) for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)]
    return int((GROUP / "cpu.stat").read_text().split()[1]) / 1e6 - sum(u.ru_utime + u.ru_stime for u in own)


class Database:
    server = None

    def __init__(self, a, name, path):
        self.a, self.bin, self.dir, self.bench = a, Path(path), Path(a.work) / name, a.bench / self.kind
        self.dir.mkdir(exist_ok=a.resume)

    def files(self):
        return [f for f in self.dir.rglob("*") if f.is_file() and not f.is_symlink()]

    def forget(self):
        """Takes the files out of the kernel's cache. What is not on the disk yet is written first."""
        for last in (False, False, True):
            files = self.files()
            held = [n for i in range(0, len(files), 5000) for n in call("fincore", "-bnr", "-o", "RES", *files[i:i + 5000]).stdout.split()]
            cached = [f for f, n in zip(files, held, strict=True) if int(n)]
            if last and cached:
                raise RuntimeError(f"{len(cached)} files are still in the cache, such as {cached[0]}")
            for f in cached:
                fd = os.open(f, os.O_RDONLY)
                os.fdatasync(fd)
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
                os.close(fd)

    def size(self, folder=""):
        total = 0
        for f in (self.dir / folder).rglob("*"):
            try:
                if f.is_file() and not f.is_symlink():
                    total += f.stat().st_blocks * 512
            except FileNotFoundError:       # a running server removes old WAL
                pass
        return total

    def launch(self, *args):
        self.server = subprocess.Popen([str(x) for x in args], env=ENV, cwd=self.dir, stdout=open(self.dir / "log", "ab"), stderr=subprocess.STDOUT)
        while True:
            try:
                return self.ask("SELECT 1")
            except RuntimeError:
                if self.server.poll() is not None:
                    raise RuntimeError((self.dir / "log").read_text(errors="replace")[-800:])
                time.sleep(0.01)

    def stop(self):
        if self.server:
            self.server.send_signal(2)
            self.server.wait()
            self.server = None

    def cold_start(self):
        """Seconds until the first answer, with nothing of this database in memory."""
        self.stop()
        self.forget()
        began = time.perf_counter()
        self.start()
        return time.perf_counter() - began

    def runs(self, query, n):
        """Seconds and CPU seconds of n runs, and the answer."""
        seconds, cpu = [], []
        for _ in range(n):
            before = server_cpu()
            took, answer = self.ask(query)
            seconds.append(took)
            cpu.append(server_cpu() - before)
        return seconds, cpu, answer


class PostgreSQL(Database):
    kind = "postgresql"
    about = "SELECT version(); SELECT name, setting FROM pg_settings WHERE source = 'command line' OR name IN ('data_checksums', 'integrity_map', 'jit') ORDER BY 1"

    def start(self):
        kb = self.a.memory * 2**20
        options = dict(shared_buffers=f"{kb // 4}kB", effective_cache_size=f"{kb - kb // 4}kB", work_mem="64MB", max_wal_size="32GB",
                       max_worker_processes=self.a.cpus + 15, max_parallel_workers=self.a.cpus, max_parallel_maintenance_workers=self.a.cpus // 2,
                       max_parallel_workers_per_gather=self.a.cpus // 2, listen_addresses="", unix_socket_directories=self.dir)
        if not (self.dir / "data").exists():
            call(self.bin / "initdb", "-D", self.dir / "data", "-U", "postgres")
        self.launch(self.bin / "postgres", "-D", self.dir / "data", *(f"--{k}={v}" for k, v in options.items()))

    def ask(self, query):
        out = call(self.bin / "psql", "-XAtq", "-F", "\t", "-v", "ON_ERROR_STOP=1", "-h", self.dir, "-U", "postgres", text=f"\\timing\n{query}\n").stdout
        times = re.findall(r"^Time: ([\d.]+) ms.*\n", out, re.M)
        return sum(map(float, times)) / 1000, re.sub(r"^Time: .*\n", "", out, flags=re.M)

    def load(self):
        text = self.a.data / "hits.tsv"
        source = f"'{text}'" if self.a.parts == 100 else f"PROGRAM 'head -n {self.a.parts * 1_000_000} {text}'"
        self.ask((self.bench / "create.sql").read_text())
        self.ask(f"BEGIN;\nTRUNCATE TABLE hits;\n\\copy hits FROM {source} WITH (FREEZE)\nCOMMIT;")
        self.ask("VACUUM ANALYZE hits;")

    def extra(self):
        return dict(wal_mb=round(self.size("data/pg_wal") / 1e6),
                    table_mb=round(int(self.ask("SELECT pg_total_relation_size('hits')")[1]) / 1e6))

    def problems(self):
        """Lines in the log that report a problem, such as a page that the integrity map refuses."""
        lines = (self.dir / "log").read_text(errors="replace").split("\n")
        return [x for x in lines if re.search("WARNING|ERROR|FATAL|PANIC", x) and "the database system is starting up" not in x]


class DuckDB(Database):
    kind = "duckdb"
    about = "SELECT version(), current_setting('threads'), current_setting('memory_limit')"

    def start(self):
        self.ask("SELECT 1")

    def cli(self, *commands):
        out = call(self.bin, "-no-agent", "-list", "-separator", "\t", "-noheader", self.dir / "hits.db", "-storage_version", "latest", "-c", ".timer on", *(x for c in commands for x in ("-c", c))).stdout
        return re.findall(r"((?:(?!Run Time).*\n)*)Run Time \(s\): real ([\d.]+) user ([\d.]+) sys ([\d.]+)", out)

    def ask(self, query):
        answer, real, _, _ = self.cli(query)[-1]
        return float(real), answer

    def runs(self, query, n):
        found = self.cli(*[query] * n)
        return [float(x[1]) for x in found], [float(x[2]) + float(x[3]) for x in found], found[0][0].lstrip("\n")

    def load(self):
        self.cli(f".read {self.bench}/create.sql", f"""INSERT INTO hits SELECT * REPLACE (make_date(EventDate) AS EventDate, epoch_ms(EventTime * 1000) AS EventTime,
            epoch_ms(ClientEventTime * 1000) AS ClientEventTime, epoch_ms(LocalEventTime * 1000) AS LocalEventTime)
            FROM read_parquet({[f"{self.a.data}/hits_{i}.parquet" for i in range(self.a.parts)]}, binary_as_string=True)""")

    def extra(self):
        return {}


class ClickHouse(Database):
    kind = "clickhouse"
    about = "SELECT version(), getSetting('max_threads'), (SELECT value FROM system.server_settings WHERE name = 'max_server_memory_usage')"

    def start(self):
        if not (self.dir / "config.xml").exists():
            (self.dir / "config.d").mkdir()
            for f in ("config.xml", "users.xml"):
                text = (self.a.clickhouse_config / f).read_text().replace("/var/lib/clickhouse/user_files/", f"{self.a.data}/")
                (self.dir / f).write_text(text.replace("/var/lib/clickhouse/", f"{self.dir}/data/").replace("/var/log/clickhouse-server/", f"{self.dir}/"))
            # what ClickBench adds to the default configuration
            (self.dir / "config.d/clickbench.yaml").write_text("async_load_databases: false\nquick_startup: true\nmerge_tree:\n  primary_key_lazy_load: 0\n"
                                                               "  columns_and_secondary_indices_sizes_lazy_calculation: 0\n")
        self.launch(self.bin, "server", f"--config-file={self.dir}/config.xml")

    def ask(self, query):
        r = call(self.bin, "client", "--time", "--format=TSVRaw", text=query)
        return float(r.stderr.split()[-1]), r.stdout

    def stop(self):
        if self.server:
            self.server.terminate()
        super().stop()

    def load(self):
        self.ask((self.bench / "create.sql").read_text())
        call(self.bin, "client", "--query", f"INSERT INTO hits SELECT * FROM file('hits_{{0..{self.a.parts - 1}}}.parquet')", "--max-insert-threads", self.a.cpus // 4)

    def extra(self):
        return dict(table_mb=round(int(self.ask("SELECT total_bytes FROM system.tables WHERE name = 'hits' AND database = 'default'")[1]) / 1e6))


KINDS = {k.kind: k for k in (PostgreSQL, DuckDB, ClickHouse)}


def measure(a):
    work, found, answers, databases = Path(a.work), {}, {}, {}
    if a.resume:
        found, answers = json.loads((work / "clickbench.json").read_text())["engines"], json.loads((work / "answers.json").read_text())

    def save():
        (work / "clickbench.json").write_text(json.dumps(dict(cpus=a.cpus, memory_gb=a.memory, disk_limit=(GROUP / "io.max").read_text().strip(), engines=found), indent=1))
        (work / "answers.json").write_text(json.dumps(answers))

    try:
        for spec in a.engine:
            name, kind, path = re.fullmatch("([^=]+)=([^:]+):(.+)", spec).groups()
            db = databases[name] = KINDS[kind](a, name, path)
            if name in found:
                continue
            db.start()
            began = time.perf_counter()
            db.load()
            call("sync", "-f", db.dir)
            load = time.perf_counter() - began
            rows = int(db.ask("SELECT count(*) FROM hits")[1])
            if rows != min(ROWS, a.parts * 1_000_000):
                raise RuntimeError(f"{name} has {rows} rows")
            found[name] = dict(kind=kind, about=db.ask(db.about)[1].split("\n")[:-1], rows=rows, load_s=round(load, 1), **db.extra(), start_s=[], seconds=[], cpu_s=[])
            answers[name] = []
            db.stop()
            found[name]["size_mb"] = round(db.size() / 1e6)
            print(f"{name}: loaded {rows:,} rows in {load:.1f} s, {found[name]['size_mb']:,} MB", flush=True)
        save()
        if a.load_only:
            a.keep = True
            return
        for i in range(43):
            for name, db in databases.items():
                if i < len(found[name]["seconds"]):
                    continue
                query = (db.bench / "queries.sql").read_text().split("\n")[i]
                f = found[name]
                f["start_s"].append(round(db.cold_start(), 3))
                try:
                    seconds, cpu, answer = db.runs(query, a.runs)
                except RuntimeError as e:
                    print(f"{name}: query {i + 1} failed: {str(e)[-300:]}", flush=True)
                    seconds = cpu = answer = None
                f["seconds"].append(seconds and [round(x, 4) for x in seconds])
                f["cpu_s"].append(cpu and [round(x, 3) for x in cpu])
                answers[name].append(answer)
                db.stop()
                if isinstance(db, PostgreSQL):
                    f["problems_in_log"] = db.problems()[:20]
            save()
        for name, f in found.items():
            print(f"{name}: cold {sum(t[0] for t in f['seconds'] if t):.2f} s, hot {sum(min(t[1:]) for t in f['seconds'] if t):.2f} s, failed {f['seconds'].count(None)}", flush=True)
    finally:
        for db in databases.values():
            db.stop()
            if not a.keep:
                shutil.rmtree(db.dir)


def alike(one, two):
    """Whether two answers have the same rows in any order. Numbers with a fraction may differ in the ninth digit."""
    def key(cell):
        return f"{float(cell):.8e}" if re.fullmatch(r"-?\d+(\.\d+)?(e[+-]?\d+)?", cell) and (len(cell) > 15 or "." in cell or "e" in cell) else cell
    return [sorted(tuple(map(key, row.split("\t"))) for row in x.split("\n") if row) for x in (one, two)]


def compare(out, folders):
    runs = [(json.loads((Path(f) / "clickbench.json").read_text()), json.loads((Path(f) / "answers.json").read_text())) for f in folders]
    engines = {n: dict(e, disk_limit=r["disk_limit"]) for r, _ in runs for n, e in r["engines"].items()}
    answers = {n: x for _, r in runs for n, x in r.items()}
    first = next(iter(engines))
    for n, e in engines.items():
        e["about"] = [x for x in e["about"] if not x.startswith("unix_socket_directories")]     # a folder of the machine that ran it
        e["answer_md5"] = [hashlib.md5((x or "").encode()).hexdigest() for x in answers[n]]
    for i in range(43):
        for n in engines:
            one, two = alike(answers[first][i] or "", answers[n][i] or "")
            engines[n].setdefault("same_answer_as_" + first, []).append(one == two)
    print(f"| | {' | '.join(engines)} |\n| --- |{' --- |' * len(engines)}")
    row = lambda what, f: print(f"| {what} | {' | '.join(f(e) for e in engines.values())} |")
    hot, cold = lambda t: min(t[1:]), lambda t: t[0]
    row("Load, s", lambda e: f"{e['load_s']:,}")
    row("Size of the table on disk, MB", lambda e: f"{e.get('table_mb') or e['size_mb']:,}")
    for what, pick in (("cold", cold), ("hot", hot)):
        best = [min(pick(e["seconds"][i]) for e in engines.values() if e["seconds"][i]) for i in range(43)]
        row(f"43 queries, {what}, s", lambda e: f"{sum(pick(t) for t in e['seconds'] if t):,.1f}")
        row(f"Times the fastest, {what}", lambda e: f"{math.exp(sum(math.log((0.01 + pick(t)) / (0.01 + b)) for t, b in zip(e['seconds'], best) if t) / sum(1 for t in e['seconds'] if t)):.2f}")
    row("CPU seconds, hot", lambda e: f"{sum(min(t[1:]) for t in e['cpu_s'] if t):,.0f}")
    row("Failed queries", lambda e: str(e["seconds"].count(None)))
    row("Different answers", lambda e: " ".join(str(i + 1) for i, x in enumerate(e["same_answer_as_" + first]) if not x) or "none")
    Path(out).write_text(json.dumps(dict(cpus=runs[0][0]["cpus"], memory_gb=runs[0][0]["memory_gb"], engines=engines), indent=1))


if __name__ == "__main__":
    if sys.argv[1] == "--compare":
        sys.exit(compare(sys.argv[2], sys.argv[3:]))
    p = argparse.ArgumentParser()
    p.add_argument("--work", required=True)
    p.add_argument("--bench", type=Path, required=True, help="copy of the ClickBench repository")
    p.add_argument("--data", type=Path, required=True, help="folder with hits_0.parquet to hits_99.parquet and hits.tsv")
    p.add_argument("--engine", action="append", required=True, help="name=postgresql:BINDIR, name=duckdb:FILE or name=clickhouse:FILE")
    p.add_argument("--clickhouse-config", type=Path, help="etc/clickhouse-server from the package clickhouse-server")
    p.add_argument("--parts", type=int, default=100, help="load only the first parts, a million rows each")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--cpus", type=int, default=16, help="must match the sandbox")
    p.add_argument("--memory", type=int, default=32, help="in GB, must match the sandbox")
    p.add_argument("--keep", action="store_true", help="keep the databases")
    p.add_argument("--load-only", action="store_true", help="load, keep the databases and end")
    p.add_argument("--resume", action="store_true", help="go on with databases that --load-only or an interrupted run with --keep left in --work")
    measure(p.parse_args())
