#!/usr/bin/python3
"""Transactions on one server, for builds of PostgreSQL and for Vitess with MySQL.

  tpcc  the mix of transactions from TPC-C, with go-tpc: new orders per minute and the time of the slowest percent
  rows  reads and writes of a single row, with sysbench, at several numbers of connections

One database runs at a time. All its processes together get --server-cpus and --memory, the clients run on --client-cpus
and are not counted. The order changes in every round. Everything is on a real disk and every commit waits for it. Nothing
that protects the data is turned off, and all databases use READ COMMITTED.

Other programs on the machine can take time on the same CPUs. "others" in the raw data says how many of the CPUs of the
server they used during a run.

Before the rows, every database stops and starts again, so that nothing of the transactions is left to write. PostgreSQL
starts a checkpoint 5 minutes after its start: with a warm-up of 300 s, the 300 s that are measured hold a whole one.

Standard library only. Run it through ../damage/sandbox.sh with TASKS=30000. sysbench has to be built from its main branch:
release 1.0.20 gives up when 10,000 connections are not open after 30 s.
"""
import argparse, json, os, re, resource, shutil, signal, statistics, subprocess, time, urllib.request
from pathlib import Path

GROUP = Path("/sys/fs/cgroup" + Path("/proc/self/cgroup").read_text().split("::")[1].strip())
TICK = os.sysconf("SC_CLK_TCK")
# Four of the conditions that the TPC-C tables must meet after any number of transactions. Each counts what breaks it.
CHECKS = """
SELECT count(*) FROM warehouse JOIN (SELECT d_w_id, sum(d_ytd) s FROM district GROUP BY d_w_id) d ON d_w_id = w_id WHERE w_ytd <> s;
SELECT count(*) FROM district JOIN (SELECT o_w_id, o_d_id, max(o_id) m FROM orders GROUP BY o_w_id, o_d_id) o ON o_w_id = d_w_id AND o_d_id = d_id WHERE d_next_o_id - 1 <> m;
SELECT count(*) FROM (SELECT max(no_o_id) - min(no_o_id) + 1 - count(*) x FROM new_order GROUP BY no_w_id, no_d_id) n WHERE x <> 0;
SELECT count(*) FROM (SELECT o_w_id, o_d_id, sum(o_ol_cnt) n FROM orders GROUP BY o_w_id, o_d_id) o
  JOIN (SELECT ol_w_id, ol_d_id, count(*) c FROM order_line GROUP BY ol_w_id, ol_d_id) l ON ol_w_id = o_w_id AND ol_d_id = o_d_id WHERE n <> c;
"""


def cpus(text):
    return [c for part in text.split(",") for c in range(int(part.split("-")[0]), int(part.split("-")[-1]) + 1)]


def enter(group, allowed):
    """For a new process: from here on it and its children are in this group and on these CPUs."""
    def f():
        (group / "cgroup.procs").write_text("0")
        os.sched_setaffinity(0, allowed)
    return f


def busy(which):
    """CPU seconds that anything on the machine has used on these CPUs."""
    rows = [x.split() for x in Path("/proc/stat").read_text().split("\n") if re.match(r"cpu\d", x)]
    return sum(sum(map(int, r[1:4] + r[6:9])) for r in rows if int(r[0][3:]) in which) / TICK


class Server:
    options, huge = {}, 0      # huge: bytes of the machine's huge pages that this database uses. Linux does not count them against memory.max

    def __init__(self, a, name, path):
        self.a, self.name, self.bin, self.dir, self.procs = a, name, Path(path), Path(a.work) / name, []
        self.ready = self.dir / "ready.json"        # exists when all tables are loaded
        if not self.ready.exists():
            shutil.rmtree(self.dir, ignore_errors=True)
        self.dir.mkdir(exist_ok=True)
        self.group = GROUP / name
        self.group.mkdir()
        (self.group / "memory.max").write_text(str((a.memory << 30) - self.huge))
        self.given = dict(o.split(":", 1)[1].split("=", 1) for o in a.option if o.split(":", 1)[0] == name)
        self.env = {"PATH": f"{path}:/usr/bin:/bin", "LC_ALL": "C.UTF-8", "HOME": str(self.dir), "TMPDIR": str(self.dir)}

    def spawn(self, *args):
        log = open(self.dir / f"{Path(str(args[0])).name}.log", "ab")
        p = subprocess.Popen([str(x) for x in args], env=self.env, cwd=self.dir, stdout=log, stderr=log, preexec_fn=enter(self.group, self.a.server_cpus))
        self.procs.append(p)
        return p

    def call(self, *args, text=None):
        r = subprocess.run([str(x) for x in args], input=text, env=self.env, cwd=self.dir, capture_output=True, text=True, errors="replace", preexec_fn=enter(self.group, self.a.server_cpus))
        if r.returncode:
            raise RuntimeError(f"{self.name}: {Path(str(args[0])).name}: {(r.stderr or r.stdout).strip()[-800:]}")
        return r.stdout

    def until(self, what, check, limit=1800):
        """Waits for a program. The limit is long, because a database that was killed first repeats its log, which can be 32 GB."""
        end = time.time() + limit
        while True:
            try:
                return check()
            except (RuntimeError, OSError) as e:
                if time.time() > end or any(p.poll() is not None for p in self.procs):
                    raise RuntimeError(f"{self.name}: {what} did not start: {e}")
                time.sleep(0.1)

    def cpu(self):
        return int((self.group / "cpu.stat").read_text().split()[1]) / 1e6

    def memory(self):
        """GB that the processes need now, without the files that Linux keeps in memory."""
        m = dict(x.split() for x in (self.group / "memory.stat").read_text().splitlines())
        return (sum(int(m[k]) for k in ("anon", "shmem", "pagetables", "kernel_stack")) + self.huge) / 1e9

    def broken(self):
        return [int(x) for x in self.direct(CHECKS).split()]

    def kill(self):
        (self.group / "cgroup.kill").write_text("1")
        while "populated 1" in (self.group / "cgroup.events").read_text():
            time.sleep(0.1)
        for p in self.procs:
            p.wait()
        self.procs.clear()

    def end(self, p, how):
        p.send_signal(how)
        p.wait(120)
        self.procs.remove(p)


class PostgreSQL(Server):
    driver, port, user = "postgres", 5432, "postgres"

    def __init__(self, a, name, path):
        self.huge = a.huge_pages << 21
        super().__init__(a, name, path)

    def start(self, connections):
        kb = self.a.memory << 20
        self.options = dict(shared_buffers=f"{kb // 4}kB", effective_cache_size=f"{kb // 4 * 3}kB", max_wal_size="32GB", max_connections=connections + 10,
                            listen_addresses="127.0.0.1", unix_socket_directories="") | (dict(huge_pages="on") if self.huge else {}) | self.given
        new = not (self.dir / "data").exists()
        if new:
            self.call(self.bin / "initdb", "-D", self.dir / "data", "-U", "postgres", "-E", "UTF8", "--locale=C")
        self.main = self.spawn(self.bin / "postgres", "-D", self.dir / "data", *(f"--{k}={v}" for k, v in self.options.items()))
        self.until("PostgreSQL", lambda: self.sql("SELECT 1", "postgres"))
        if new:
            self.sql("CREATE DATABASE bench", "postgres")

    def sql(self, text, db="bench"):
        return self.call(self.bin / "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1", "-U", "postgres", db, text=text).strip()

    direct = sql

    def settle(self):
        self.sql("VACUUM ANALYZE")
        self.sql("CHECKPOINT")

    def stop(self):
        self.end(self.main, signal.SIGINT)

    def about(self):
        return self.sql("SELECT version(); SELECT name || ' = ' || setting FROM pg_settings WHERE name IN "
                        "('fsync', 'synchronous_commit', 'full_page_writes', 'data_checksums', 'integrity_map', 'default_transaction_isolation', 'huge_pages_status')").split("\n")


class Vitess(Server):
    """etcd, one MySQL, one vttablet and one vtgate. The keyspace has one shard, because there is one server."""
    driver, port, user = "mysql", 15306, "root"
    topo = ("--topo-implementation", "etcd2", "--topo-global-server-address", "127.0.0.1:2379", "--topo-global-root", "/vitess/global")

    def __init__(self, a, name, path):
        super().__init__(a, name, path)
        self.env.update(VTDATAROOT=str(self.dir), VT_MYSQL_ROOT=str(a.mysql), EXTRA_MY_CNF=str(self.dir / "extra.cnf"), PATH=f"{path}:{a.mysql}/bin:/usr/sbin:/usr/bin:/sbin:/bin")
        mysql = dict(innodb_buffer_pool_size=f"{a.memory * 11 // 16}G", innodb_redo_log_capacity="16G", transaction_isolation="READ-COMMITTED", max_connections=4000)
        (self.dir / "extra.cnf").write_text("".join(f"{k} = {v}\n" for k, v in mysql.items()))
        # With the default of 1 s for the last one, clients that wait for a free transaction get an error.
        self.pools = {"queryserver-config-pool-size": 16, "queryserver-config-transaction-cap": 300, "queryserver-config-txpool-timeout": "30s"} | self.given
        self.options = mysql | self.pools

    def control(self, *args):
        return self.call(self.bin / "vtctldclient", "--server", "internal", *self.topo, "--action-timeout", "60s", *args)

    def page(self, port):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/debug/vars", timeout=5) as r:
            return json.load(r)

    def start(self, connections):
        new = not (self.dir / "etcd").exists()
        self.etcd = self.spawn(self.a.etcd, "--data-dir", self.dir / "etcd")
        self.until("etcd", lambda: self.call(self.a.etcd.parent / "etcdctl", "endpoint", "health"))
        if new:
            self.control("AddCellInfo", "--root", "/vitess/zone1", "--server-address", "127.0.0.1:2379", "zone1")
            self.control("CreateKeyspace", "--durability-policy=none", "bench")
        mysqlctl = (self.bin / "mysqlctl", "--config-file-not-found-handling=ignore", "--tablet-uid", "100", "--mysql-port", "17100")
        self.call(*mysqlctl, "init" if new else "start")
        self.tablet = self.spawn(self.bin / "vttablet", *self.topo, "--config-file-not-found-handling=ignore", "--tablet-path", "zone1-0000000100", "--tablet-hostname", "127.0.0.1",
                                 "--init-keyspace", "bench", "--init-shard", "0", "--init-tablet-type", "replica", "--port", "15100", "--grpc-port", "16100",
                                 "--service-map", "grpc-queryservice,grpc-tabletmanager,grpc-updatestream", *(f"--{k}={v}" for k, v in self.pools.items()))
        self.until("vttablet", lambda: self.page(15100))
        if new:
            self.until("the shard", lambda: self.control("PlannedReparentShard", "--new-primary", "zone1-0000000100", "bench/0"))
        self.gate = self.spawn(self.bin / "vtgate", *self.topo, "--config-file-not-found-handling=ignore", "--cell", "zone1", "--cells-to-watch", "zone1", "--tablet-types-to-wait", "PRIMARY",
                               "--port", "15001", "--grpc-port", "15991", "--mysql-server-port", self.port, "--mysql-server-bind-address", "127.0.0.1", "--mysql-auth-server-impl", "none")
        self.until("vtgate", lambda: self.sql("SELECT 1"))
        self.control("SetWritable", "zone1-0000000100", "true")     # after a restart MySQL accepts no writes until somebody says so

    def sql(self, text):
        return self.call(self.a.mysql / "bin/mysql", "--no-defaults", "-NB", "-h", "127.0.0.1", "-P", self.port, "-u", "root", "bench", text=text).strip()

    def direct(self, text):
        return self.call(self.a.mysql / "bin/mysql", "--no-defaults", "-NB", "-S", self.dir / "vt_0000000100/mysql.sock", "-u", "vt_dba", "vt_bench", text=text).strip()

    def settle(self):
        self.direct("".join(f"ANALYZE LOCAL TABLE {t};" for t in self.direct("SHOW TABLES").split("\n")))

    def stop(self):
        self.end(self.gate, signal.SIGTERM)
        self.end(self.tablet, signal.SIGTERM)
        self.call(self.bin / "mysqlctl", "--config-file-not-found-handling=ignore", "--tablet-uid", "100", "shutdown")
        self.end(self.etcd, signal.SIGTERM)

    def about(self):
        names = "version sync_binlog innodb_flush_log_at_trx_commit innodb_doublewrite innodb_checksum_algorithm transaction_isolation innodb_buffer_pool_size innodb_redo_log_capacity".split()
        got = self.direct("".join(f"SELECT '{n}', @@global.{n};" for n in names))
        return [self.call(self.bin / "vtgate", "--version").strip(), *(x.replace("\t", " = ") for x in got.split("\n"))]


KINDS = {"postgresql": PostgreSQL, "vitess": Vitess}


def client(a, db, *args, folder=None):
    """Runs a client. Returns its output, what the server and other programs used meanwhile, and the CPU seconds of the server."""
    before, others, began, most = db.cpu(), busy(a.server_cpus), time.perf_counter(), db.memory()
    r = subprocess.Popen([str(x) for x in args], env={"PATH": "/usr/bin:/bin", "HOME": a.work, "LD_LIBRARY_PATH": str(a.libraries or "")}, cwd=folder or a.work,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", preexec_fn=enter(GROUP / "clients", a.client_cpus))
    while True:
        try:
            out, err = r.communicate(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            most = max(most, db.memory())
    took, used = time.perf_counter() - began, db.cpu() - before
    (Path(a.work) / "last-client.txt").write_text(out + err)
    if r.returncode:
        raise RuntimeError(f"{db.name}: {Path(str(args[0])).name} {args[1]} after {took:.0f} s and with {most:.1f} GB in the server: {(out + err).strip()[-1500:]}")
    return out, dict(server_cpus=round(used / took, 2), others=round((busy(a.server_cpus) - others - used) / took, 2), memory_gb=round(most, 1), took_s=round(took, 1)), used


def tpcc(a, db, what, threads, *more):
    params = "sslmode=disable" if db.driver == "postgres" else ""
    return client(a, db, a.go_tpc, "tpcc", what, "-d", db.driver, "-H", "127.0.0.1", "-P", db.port, "-U", db.user, "-D", "bench", "--conn-params", params,
                  "--warehouses", a.warehouses, "-T", threads, *more)


def tpcc_run(a, db, threads, seconds):
    out, use, used = tpcc(a, db, "run", threads, "--time", f"{seconds}s", "--ignore-error", "--interval", "1h")
    rows = {m[1]: m for m in re.finditer(r"^\[Summary\] (\w+) +- Takes\(s\): ([\d.]+), Count: (\d+), TPM: ([\d.]+), Sum\(ms\): [\d.]+, Avg\(ms\): ([\d.]+), 50th\(ms\): ([\d.]+), "
                                         r"90th\(ms\): [\d.]+, 95th\(ms\): [\d.]+, 99th\(ms\): ([\d.]+), 99.9th\(ms\): ([\d.]+), Max\(ms\): ([\d.]+)", out, re.M)}
    done = sum(int(m[3]) for n, m in rows.items() if not n.endswith("_ERR"))
    new = rows["NEW_ORDER"]
    kinds = {}
    for line in re.findall(r"execute run failed, err (.*)", out):
        kind = (re.findall(r"Error \d+|deadlock detected|could not serialize|code = \w+", line) or [line[-80:]])[0]
        kinds[kind] = kinds.get(kind, 0) + 1
    return dict(new_orders_per_min=float(new[4]), p99_ms=float(new[7]), p50_ms=float(new[6]), max_ms=float(new[9]), transactions=done, failed=sum(kinds.values()), errors=kinds,
                p99_all={n: float(m[7]) for n, m in rows.items()}, cpu_us=round(used / max(done, 1) * 1e6, 1), **use)


def sysbench(a, db, script, threads, *more):
    kind = "pgsql" if db.driver == "postgres" else "mysql"
    more = [*more, "--pgsql-db=bench"] if kind == "pgsql" else [*more, "--mysql-db=bench"]
    return client(a, db, a.sysbench, script, f"--db-driver={kind}", f"--{kind}-host=127.0.0.1", f"--{kind}-port={db.port}", f"--{kind}-user={db.user}",
                  "--tables=10", f"--table-size={a.rows // 10}", f"--threads={threads}", "--rand-type=uniform", "--percentile=99",
                  f"--thread-init-timeout={a.connect_limit}", *more, folder=a.lua)


def rows_run(a, db, script, threads, seconds):
    out, use, used = sysbench(a, db, script, threads, f"--time={seconds}", "--events=0", "run")
    pick = lambda what: float(re.search(what + r"\D*([\d.]+)", out)[1])
    done = pick(r"transactions:")
    return dict(per_s=float(re.search(r"transactions: +\d+ +\(([\d.]+) per sec", out)[1]), p99_ms=pick(r"99th percentile:"), avg_ms=pick(r"\n +avg:"), max_ms=pick(r"\n +max:"),
                transactions=int(done), failed=int(pick(r"ignored errors:")), cpu_us=round(used / max(done, 1) * 1e6, 1), **use)


def attempt(a, db, most, run, *args):
    """One measurement. If it fails, the database starts again, so that the next one can run."""
    lost = lambda: int(re.search(r"^oom_kill (\d+)", (db.group / "memory.events").read_text(), re.M)[1])
    before = lost()
    try:
        return run(a, db, *args)
    except RuntimeError as e:
        killed, began = lost() - before, time.perf_counter()
        try:
            if killed:
                raise RuntimeError("Linux has killed a process of it")
            db.stop()
        except (RuntimeError, OSError, subprocess.SubprocessError):
            db.kill()
        db.start(most)
        return dict(error=re.sub(r"\s+", " ", str(e))[:900], killed_for_memory=killed, back_after_s=round(time.perf_counter() - began, 1))


def measure(a):
    work, found = Path(a.work), {}
    (GROUP / "clients").mkdir()
    (GROUP / "clients/cgroup.procs").write_text("0")
    (GROUP / "cgroup.subtree_control").write_text("+cpu +memory +io +pids")
    resource.setrlimit(resource.RLIMIT_NOFILE, (resource.getrlimit(resource.RLIMIT_NOFILE)[1],) * 2)
    most = max(a.threads, a.load_threads, *a.connections)
    servers = []
    try:
        for spec in a.engine:
            name, kind, path = re.fullmatch("([^=]+)=([^:]+):(.+)", spec).groups()
            servers.append(KINDS[kind](a, name, path))
        for db in servers:
            if db.ready.exists():
                found[db.name] = json.loads(db.ready.read_text())
                continue
            began = time.perf_counter()
            db.start(most)
            if "tpcc" in a.tests:
                tpcc(a, db, "prepare", a.load_threads, "--no-check")
            if "rows" in a.tests:
                sysbench(a, db, "oltp_point_select", 10, "prepare")
            db.settle()
            found[db.name] = dict(about=db.about(), options=db.options, load_s=round(time.perf_counter() - began, 1), runs=[])
            db.stop()
            db.ready.write_text(json.dumps(found[db.name]))
            print(f"{db.name}: ready after {found[db.name]['load_s']} s", flush=True)
        for r in range(a.rounds):
            for db in servers[r % len(servers):] + servers[:r % len(servers)]:
                runs = found[db.name]["runs"]
                db.start(most)
                if "tpcc" in a.tests:
                    attempt(a, db, most, tpcc_run, a.threads, a.warm_up)
                    runs.append(dict(round=r, test="tpcc", connections=a.threads, **attempt(a, db, most, tpcc_run, a.threads, a.seconds)))
                    print(db.name, json.dumps(runs[-1]), flush=True)
                if "rows" in a.tests:
                    if "tpcc" in a.tests:       # a stop writes everything that the transactions have left to write
                        db.stop()
                        db.start(most)
                    db.direct("".join(f"SELECT max(length(pad)) FROM sbtest{n};" for n in range(1, 11)))        # all rows in memory
                    for test, script in (("read", "oltp_point_select"), ("write", "oltp_update_non_index")):
                        attempt(a, db, most, rows_run, script, 64, a.rows_warm_up)
                        for n in a.connections:
                            runs.append(dict(round=r, test=test, connections=n, **attempt(a, db, most, rows_run, script, n, a.rows_seconds)))
                            print(db.name, json.dumps(runs[-1]), flush=True)
                if "tpcc" in a.tests and r == a.rounds - 1:
                    found[db.name]["broken_conditions"] = db.broken()
                    print(db.name, "broken conditions:", found[db.name]["broken_conditions"], flush=True)
                db.stop()
                settings = {k: str(v) for k, v in vars(a).items() if k in "server_cpus client_cpus memory huge_pages warehouses threads rows rounds warm_up seconds rows_warm_up rows_seconds connect_limit".split()}
                (work / "one_server.json").write_text(json.dumps(dict(settings=settings, disk_limit=(GROUP / "io.max").read_text().strip(), engines=found), indent=1))
        report(found)
    finally:
        for db in servers:
            if not a.keep:
                db.kill()
                for log in db.dir.glob("*.log"):
                    shutil.copy(log, work / f"{db.name}-{log.name}")
                shutil.rmtree(db.dir, ignore_errors=True)


def report(found):
    """Median and range of the rounds, and how many of them did not finish."""
    names, what = list(found), {}
    for f in found.values():
        for x in f["runs"]:
            what[(x["test"], x["connections"])] = "new_orders_per_min" if x["test"] == "tpcc" else "per_s"
    print(f"\n| | {' | '.join(names)} |\n| --- |{' --- |' * len(names)}")
    for (test, n), speed in what.items():
        for k in (speed, "p99_ms", "cpu_us", "memory_gb", "failed", "others"):
            cells = []
            for name in names:
                runs = [x for x in found[name]["runs"] if (x["test"], x["connections"]) == (test, n)]
                v = [x[k] for x in runs if k in x]
                cells.append((f"{statistics.median(v):,.5g} ({min(v):,.5g} to {max(v):,.5g})" if v else "") + (f" {len(runs) - len(v)} of {len(runs)} failed" if len(v) < len(runs) else ""))
            print(f"| {test}, {n} connections: {k} | {' | '.join(cells)} |")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--work", required=True)
    p.add_argument("--engine", action="append", required=True, help="name=postgresql:BINDIR or name=vitess:BINDIR")
    p.add_argument("--mysql", type=Path, help="unpacked MySQL for Vitess")
    p.add_argument("--etcd", type=Path, help="the program etcd, with etcdctl next to it")
    p.add_argument("--go-tpc", type=Path)
    p.add_argument("--sysbench", type=Path)
    p.add_argument("--lua", type=Path, default=Path("/usr/share/sysbench"), help="the Lua scripts of sysbench")
    p.add_argument("--libraries", type=Path, help="libraries of sysbench, if it is not installed")
    p.add_argument("--tests", default="tpcc,rows")
    p.add_argument("--server-cpus", type=cpus, default=cpus("32-47"))
    p.add_argument("--client-cpus", type=cpus, default=cpus("48-63"))
    p.add_argument("--memory", type=int, default=32, help="GB for the processes and the cached files of one database")
    p.add_argument("--huge-pages", type=int, default=0, help="pages of 2 MB that the machine has set aside for PostgreSQL. They are a part of --memory")
    p.add_argument("--rounds", type=int, default=3)
    p.add_argument("--warehouses", type=int, default=200)
    p.add_argument("--threads", type=int, default=128, help="connections for tpcc")
    p.add_argument("--load-threads", type=int, default=64)
    p.add_argument("--warm-up", type=int, default=300, help="seconds of tpcc before each measurement")
    p.add_argument("--seconds", type=int, default=300, help="seconds of tpcc that are measured")
    p.add_argument("--rows", type=int, default=10_000_000)
    p.add_argument("--connections", type=lambda x: [int(n) for n in x.split(",")], default=[16, 256, 10000])
    p.add_argument("--connect-limit", type=int, default=600, help="seconds in which all connections of sysbench must be open")
    p.add_argument("--rows-warm-up", type=int, default=15)
    p.add_argument("--rows-seconds", type=int, default=20)
    p.add_argument("--option", action="append", default=[], help="ENGINE:NAME=VALUE, a setting of PostgreSQL or an option of vttablet")
    p.add_argument("--keep", action="store_true", help="keep the databases; the next run with the same --work uses them again")
    measure(p.parse_args())
