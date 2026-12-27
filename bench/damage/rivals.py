#!/usr/bin/python3
"""Damage test for every kind of database: break one place in the files of a table, start the database, ask for all rows.

run.py breaks 600 pages of PostgreSQL at once. Other databases may stop at the first broken place they find, so here every
damage gets its own copy of the database, on the memory disk that sandbox.sh puts at /mnt. The table is loaded (copy "old"),
then every row is changed (copy "new"). A place is one block of the table files that the database wrote in between, and a
damaged disk does this to it:

  bitflip                 changes one bit
  torn                    writes only the first half
  misplaced_same_table    returns another block of the table
  misplaced_other_table   returns the block with the same number from another table
  zeroed                  returns zeroes
  lost_write              returns what was there before. For a new file that is what an older file had there, or zeroes

CockroachDB and TiDB keep all tables in the same files. There is only one table in them, so that nearly every block holds rows
that are asked for, and "misplaced_other_table" takes the block from another file.

After a start with the damage every row is asked for by primary key, 500 rows in one question whose answer is their number and
one checksum over all of them. The last question scans the whole table. The verdict:

  wrong       an answer is different or missing, and in the second case there was no error either
  noticed     all answers that came are right, and there was an error or the database did not start
  no effect   all answers are right

Usage: rivals.py --work DIR --name NAME --engine KIND:PATH [--client DIR] [--trials 600] [--seed 1]
       rivals.py --report OUT FILE...   puts the parts of a run together and prints the table
"""
import argparse, collections, hashlib, json, os, random, re, resource, shutil, signal, subprocess, sys, time
from pathlib import Path

LIVE, OLD, NEW = Path("/mnt/live"), Path("/mnt/old"), Path("/mnt/new")
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C.UTF-8", "HOME": str(LIVE), "TMPDIR": str(LIVE), "PGOPTIONS": "-c client_min_messages=warning"}
KINDS = ("bitflip", "torn", "misplaced_same_table", "misplaced_other_table", "zeroed", "lost_write")
VERDICTS = ("wrong", "noticed", "no effect")
ROWS, BATCH = 100_000, 500


def call(*args, text=None, timeout=600):
    """What a program prints, and its error or "" if there was none."""
    try:
        r = subprocess.run([str(x) for x in args], input=text, capture_output=True, text=True, errors="replace", env=ENV, cwd=LIVE, timeout=timeout)
        return r.stdout, r.stderr.strip() or (f"exit code {r.returncode}" if r.returncode else "")
    except subprocess.TimeoutExpired as e:
        return (e.stdout or b"").decode(errors="replace"), f"no answer within {timeout} s"


def must(*args):
    r = subprocess.run([str(x) for x in args], capture_output=True, text=True, errors="replace", env=ENV, cwd=LIVE, timeout=600)
    if r.returncode:
        raise RuntimeError(f"{Path(str(args[0])).name}: exit code {r.returncode}, {(r.stderr or r.stdout).strip()[-800:]}")
    return r.stdout


def slay():
    """Ends every process of the sandbox except this one."""
    procs, me = Path("/sys/fs/cgroup" + Path("/proc/self/cgroup").read_text().split("::")[1].strip()) / "cgroup.procs", os.getpid()
    while others := [int(p) for p in procs.read_text().split() if int(p) != me]:
        for p in others:
            try:
                os.kill(p, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            pass
        time.sleep(0.01)


def body(table, i):
    return "".join(hashlib.md5(f"{table} {i} {n}".encode()).hexdigest() for n in range(6))


def right_answers():
    """Computed here and not by a database: ver is 2, the balance has 250 more, and the halves of the body have changed places."""
    rows = [f"{i} 2 {1250 + i % 977} {b[96:]}{b[:96]}" for i in range(1, ROWS + 1) for b in [body("acc", i)]]
    right = {str(n): f"{BATCH}\t{hashlib.md5(','.join(rows[n * BATCH:(n + 1) * BATCH]).encode()).hexdigest()}" for n in range(ROWS // BATCH)}
    return right | {"total": f"{ROWS}\t{sum(1250 + i % 977 for i in range(1, ROWS + 1))}\t{ROWS * 192}"}


class Engine:
    first, unit = 0, 8192               # where the blocks of a file begin, and how large they are
    tables = ("acc", "other")
    columns = "(id BIGINT PRIMARY KEY, ver INT, balance BIGINT, body VARCHAR(255))"
    change = "UPDATE {t} SET ver = 2, balance = balance + 250, body = concat(substr(body, 97), substr(body, 1, 96)) WHERE id BETWEEN {a} AND {b};"
    digest = "md5(string_agg(id::text || ' ' || ver::text || ' ' || balance::text || ' ' || body, ',' ORDER BY id))"
    setup, session, version, goodbye = "", "", "SELECT version();", signal.SIGTERM

    def __init__(self, path, client):
        self.bin, self.client, self.procs = Path(path), client, []

    def prepare(self): pass
    def launch(self): pass
    def settle(self): pass              # after this and stop() every row is in the table files

    def spawn(self, *args):
        with open(LIVE / "log", "ab") as log:
            self.procs.append(subprocess.Popen([str(x) for x in args], stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=ENV, cwd=LIVE))

    def start(self, limit):
        """Starts it. Returns why it does not answer, or ""."""
        self.launch()
        end, err = time.time() + limit, ""
        while time.time() < end:
            out, err = self.ask("SELECT 1;", 10)
            if out.strip() == "1":
                return ""
            if any(p.poll() is not None for p in self.procs):
                log = (LIVE / "log").read_text(errors="replace")
                fatal = re.findall(r"^F\d{4} .*", log, re.M)      # YugabyteDB writes a stack trace after its reason
                return "ended at the start: " + (fatal[0][:300] if fatal else log[-300:])
            time.sleep(0.05)
        return f"no answer within {limit} s after the start: {err[-200:]}"

    def stop(self):
        for p in reversed(self.procs):
            p.send_signal(self.goodbye)
            p.wait(120)
        self.procs = []

    def load(self, table):
        rows = [f"({i}, 1, {1000 + i % 977}, '{body(table, i)}')" for i in range(1, ROWS + 1)]
        return f"CREATE TABLE {table} {self.columns};\n" + "".join(f"INSERT INTO {table} VALUES {','.join(rows[i:i + 1000])};\n" for i in range(0, ROWS, 1000))

    def update(self, table):
        return "".join(self.change.format(t=table, a=i + 1, b=i + 10_000) + "\n" for i in range(0, ROWS, 10_000))

    def questions(self):
        keys = lambda n: ",".join(map(str, range(n * BATCH + 1, (n + 1) * BATCH + 1)))
        return self.session + "".join(f"SELECT {n}, count(*), {self.digest} FROM acc WHERE id IN ({keys(n)});\n" for n in range(ROWS // BATCH)) + \
            "SELECT 'total', count(*), sum(balance), sum(length(body)) FROM acc;\n"

    def files(self, root, table):
        return sorted({f.relative_to(root) for g in self.globs[table] for f in root.glob(g) if f.is_file()})


class PostgreSQL(Engine):
    goodbye, host, port, user = signal.SIGINT, LIVE, 5432, "postgres"

    def prepare(self):
        must(self.bin / "initdb", "-D", LIVE / "data", "-U", "postgres", "--no-locale", "-E", "UTF8")

    def launch(self):
        self.spawn(self.bin / "postgres", "-D", LIVE / "data", "--listen_addresses=", f"--unix_socket_directories={LIVE}")

    def ask(self, text, timeout=600):
        return call(self.client / "psql", "-XAtq", "-F", "\t", "-h", self.host, "-p", self.port, "-U", self.user, "-d", self.user, text=text, timeout=timeout)

    def settle(self):
        self.globs = {t: ["data/" + self.ask(f"CHECKPOINT; SELECT pg_relation_filepath('{t}');")[0].strip()] for t in self.tables}


class CockroachDB(PostgreSQL):
    goodbye, host, port, user = signal.SIGTERM, "127.0.0.1", 26257, "root"
    tables, globs = ("acc",), {"acc": ["data/**/*.sst", "data/**/*.blob"]}

    def prepare(self):
        self.setup = "SET CLUSTER SETTING timeseries.storage.enabled = false;"

    def settle(self): pass

    def launch(self):
        self.spawn(self.bin, "start-single-node", "--insecure", f"--store={LIVE}/data", "--listen-addr=127.0.0.1:26257", "--http-addr=127.0.0.1:8080", "--cache=256MiB", "--max-sql-memory=512MiB")

    def ask(self, text, timeout=600):
        return call(self.client / "psql", "-XAtq", "-F", "\t", "-h", self.host, "-p", self.port, "-U", self.user, "-d", "defaultdb", text=text, timeout=timeout)

    def stop(self):
        super().stop()
        must(self.bin, "debug", "compact", LIVE / "data")


class YugabyteDB(PostgreSQL):
    goodbye, host, port, user = signal.SIGTERM, "127.0.0.1", 5433, "yugabyte"

    def prepare(self):      # its setup asks for this locale, which not every system has
        must("localedef", "-i", "en_US", "-f", "UTF-8", LIVE / "en_US.UTF-8")
        ENV["LOCPATH"] = str(LIVE)

    def launch(self):
        common = ("--webserver_interface=127.0.0.1", "--replication_factor=1", "--logtostderr", "--minloglevel=2", f"--tmp_dir={LIVE}")
        self.spawn(self.bin / "yb-master", f"--fs_data_dirs={LIVE}/master", "--master_addresses=127.0.0.1:7100", "--rpc_bind_addresses=127.0.0.1:7100", *common)
        self.spawn(self.bin / "yb-tserver", f"--fs_data_dirs={LIVE}/tserver", "--tserver_master_addrs=127.0.0.1:7100", "--rpc_bind_addresses=127.0.0.1:9100",
                   "--enable_ysql", "--pgsql_proxy_bind_address=127.0.0.1:5433", "--ysql_num_shards_per_tserver=1", "--memory_limit_hard_bytes=2147483648", *common)

    def settle(self):
        # a table of YSQL has the numbers of its database and of itself in the name of its folder
        found = self.ask("SELECT relname, d.oid, c.oid FROM pg_class c, pg_database d WHERE relname IN ('acc', 'other') AND datname = current_database();")[0]
        self.globs = {t: [f"tserver/**/table-{int(d):08x}000030008000{int(o):012x}/**/*.sst*"] for t, d, o in (x.split("\t") for x in found.splitlines())}
        for what in ("flush_all_tablets", "compact_all_tablets"):
            must(self.bin / "yb-ts-cli", "--server_address=127.0.0.1:9100", what)


class MySQL(Engine):
    unit, address = 16384, (f"--socket={LIVE}/s",)
    globs = {t: [f"data/bench/{t}.ibd"] for t in Engine.tables}
    digest = "md5(group_concat(concat(id, ' ', ver, ' ', balance, ' ', body) ORDER BY id SEPARATOR ','))"
    setup, session = "CREATE DATABASE bench;", "SET group_concat_max_len = 1000000;"

    def prepare(self):
        must(self.bin / "bin/mysqld", "--no-defaults", "--initialize-insecure", f"--basedir={self.bin}", f"--datadir={LIVE}/data")

    def launch(self):
        self.spawn(self.bin / "bin/mysqld", "--no-defaults", f"--basedir={self.bin}", f"--datadir={LIVE}/data", *self.address, "--skip-networking", "--mysqlx=OFF", "--innodb-buffer-pool-size=256M")

    def ask(self, text, timeout=600):
        use = "USE bench;\n" if re.search(r"\b(acc|other)\b", text[:200]) else ""
        return call(self.client / "bin/mysql", "--no-defaults", "-NBr", "--force", *self.address, "-u", "root", text=use + text, timeout=timeout)


class TiDB(MySQL):
    unit, address = 8192, ("--host=127.0.0.1", "--port=4000")
    tables, globs = ("acc",), {"acc": ["tikv/db/*.sst"]}

    def prepare(self):
        (LIVE / "tikv.toml").write_text('[storage]\nreserve-space = "0MB"\nreserve-raft-space = "0MB"\n[storage.block-cache]\ncapacity = "512MB"\n')

    def launch(self):
        self.spawn(self.bin / "pd-server", "--name=pd", f"--data-dir={LIVE}/pd", "--client-urls=http://127.0.0.1:2379", "--peer-urls=http://127.0.0.1:2380", f"--log-file={LIVE}/pd.log")
        self.spawn(self.bin / "tikv-server", "--pd-endpoints=127.0.0.1:2379", "--addr=127.0.0.1:20160", "--status-addr=127.0.0.1:20180", f"--data-dir={LIVE}/tikv", f"--config={LIVE}/tikv.toml", f"--log-file={LIVE}/tikv.log")
        self.spawn(self.bin / "tidb-server", "--store=tikv", "--path=127.0.0.1:2379", "--host=127.0.0.1", "-P=4000", "--status-host=127.0.0.1", "--status=10080", f"--socket={LIVE}/tidb.sock", f"--log-file={LIVE}/tidb.log", f"--temp-dir={LIVE}/tmp")

    def stop(self):
        # RocksDB writes what is only in its log to table files when it opens again
        for again in (True, False):
            super().stop()
            if again and (problem := self.start(300)):
                raise RuntimeError(problem)


class ClickHouse(Engine):
    columns = "(id Int64, ver Int32, balance Int64, body String) ENGINE = MergeTree ORDER BY id"
    change = "ALTER TABLE {t} UPDATE ver = 2, balance = balance + 250, body = concat(substr(body, 97), substr(body, 1, 96)) WHERE 1 SETTINGS mutations_sync = 2;"
    digest = "lower(hex(MD5(arrayStringConcat(arrayMap(x -> x.2, arraySort(groupArray((id, concat(toString(id), ' ', toString(ver), ' ', toString(balance), ' ', body))))), ','))))"
    outdated = ()

    def prepare(self):
        (LIVE / "config.xml").write_text(f"""<clickhouse><logger><level>warning</level><errorlog>{LIVE}/log</errorlog></logger><path>{LIVE}/data/</path><tcp_port>9000</tcp_port>
<listen_host>127.0.0.1</listen_host><mark_cache_size>268435456</mark_cache_size><profiles><default/></profiles><quotas><default/></quotas>
<users><default><password/><networks><ip>127.0.0.1</ip></networks><profile>default</profile><quota>default</quota></default></users></clickhouse>""")

    def launch(self):
        self.spawn(self.bin, "server", f"--config-file={LIVE}/config.xml")

    def ask(self, text, timeout=600):
        return call(self.bin, "client", "--host=127.0.0.1", "--ignore-error", "--format=TSVRaw", text=text, timeout=timeout)

    def update(self, table):
        return self.change.format(t=table)

    def load(self, table):
        return super().load(table) + f"OPTIMIZE TABLE {table} FINAL;"

    def settle(self):
        lines = lambda q: self.ask(q)[0].splitlines()
        self.globs = {t: [str(Path(p).relative_to(LIVE)) + "/all_*/*"] for t, p in (x.split("\t") for x in lines("SELECT name, data_paths[1] FROM system.tables WHERE name IN ('acc', 'other');"))}
        self.outdated = lines("SELECT path FROM system.parts WHERE NOT active AND table IN ('acc', 'other');")

    def stop(self):
        super().stop()
        for part in self.outdated:      # the server removes them itself, 8 minutes after they were replaced
            shutil.rmtree(part, ignore_errors=True)


class DuckDB(Engine):
    first, unit = 12288, 262144
    globs = {t: [f"{t}.db"] for t in Engine.tables}

    def start(self, limit):
        return self.ask("SELECT 1;", limit)[1]

    def ask(self, text, timeout=600):
        table = "other" if re.search(r"\bother\b", text[:200]) else "acc"
        return call(self.bin, "-no-agent", "-list", "-separator", "\t", "-noheader", LIVE / f"{table}.db", text=text, timeout=timeout)

    def load(self, table):
        return super().load(table) + "CHECKPOINT;"

    def update(self, table):
        return super().update(table) + "CHECKPOINT;"


ENGINES = {k.__name__.lower(): k for k in (PostgreSQL, CockroachDB, YugabyteDB, TiDB, MySQL, ClickHouse, DuckDB)}


def copy(source, to):
    shutil.rmtree(to, ignore_errors=True)
    subprocess.run(["cp", "-a", source, to], check=True)


def block(e, root, file, at):
    """A block of a file, or None where the file does not exist or is shorter."""
    try:
        with open(root / file, "rb") as f:
            f.seek(at)
            return f.read(e.unit) or None
    except FileNotFoundError:
        return None


def broken(e, kind, file, at, good, rnd, places, olds):
    """What the damaged disk returns for this block."""
    fit = lambda x: ((x or b"") + bytes(len(good)))[:len(good)]
    if kind == "bitflip":
        bad = bytearray(good)
        bit = rnd.randrange(len(bad) * 8)
        bad[bit // 8] ^= 1 << bit % 8
        return bytes(bad)
    if kind in ("torn", "lost_write"):
        # the same file from before, else an older file, first one with the same name
        older = (block(e, OLD, f, at) for f in [file, *sorted(olds, key=lambda f: (f.name != file.name, f))])
        before = fit(next(filter(None, older), None))
        return before if kind == "lost_write" else good[:len(good) // 2] + before[len(good) // 2:]
    if kind == "misplaced_same_table":
        return fit(block(e, NEW, *rnd.choice(places)))
    if kind == "misplaced_other_table":
        others = [f for f in e.files(NEW, e.tables[-1]) if f != file and block(e, NEW, f, at)]
        return fit(block(e, NEW, rnd.choice(others), at) if others else block(e, NEW, *rnd.choice(places)))
    return fit(None)


def logged(since):
    """The lines that the servers have added to their logs, and where the logs end now."""
    lines, ends = [], {}
    for f in (LIVE / "log", *sorted(LIVE.glob("*.log"))):
        if f.exists():
            with open(f, "rb") as x:
                x.seek(since.get(f, 0))
                lines += x.read().decode(errors="replace").splitlines()
                ends[f] = x.tell()
    return lines, ends


def measure(a):
    kind, path = a.engine.split(":", 1)
    e, rnd, began, right = ENGINES[kind](path, a.client), random.Random(a.seed), time.time(), right_answers()
    resource.setrlimit(resource.RLIMIT_NOFILE, (resource.getrlimit(resource.RLIMIT_NOFILE)[1],) * 2)

    def up():
        if problem := e.start(300):
            raise RuntimeError(problem)

    def sql(text):
        out, err = e.ask(text)
        if err:
            raise RuntimeError(err[-800:])
        return out

    try:
        LIVE.mkdir()
        e.prepare()
        up()
        if e.setup:
            sql(e.setup)
        about = sql(e.version).strip()
        for root, step in ((OLD, e.load), (NEW, e.update)):
            for table in e.tables:
                sql(step(table))
            e.settle()
            e.stop()
            copy(LIVE, root)
            if root == OLD:
                up()
        olds, news = (e.files(r, "acc") for r in (OLD, NEW))
        places = [(f, at) for f in news for at in range(e.first, (NEW / f).stat().st_size, e.unit) if block(e, NEW, f, at) != block(e, OLD, f, at)]
        print(f"{a.name}: ready after {time.time() - began:.0f} s, {len(places)} blocks of {e.unit} bytes in {len(news)} files, {about[:80]}", flush=True)
        if len(places) * e.unit < ROWS * 96:        # nothing can store the text of a row in less, so some rows are in other files
            raise RuntimeError("the table files are too small to hold all rows")
        found, patience = dict(name=a.name, kind=kind, about=about, rows=ROWS, unit=e.unit, blocks=len(places), trials=[]), 300
        for n in range(-1, a.trials):
            what = KINDS[(n + a.seed) % 6] if n >= 0 else "none"
            copy(NEW, LIVE)
            file = at = None
            while n >= 0:
                file, at = rnd.choice(places)
                good = block(e, NEW, file, at)
                bad = broken(e, what, file, at, good, rnd, places, olds)
                if bad != good:
                    with open(LIVE / file, "r+b") as f:
                        f.seek(at)
                        f.write(bad)
                    break
            before, t, out = logged({})[1], time.time(), ""
            err = e.start(patience)
            if not err:
                out, err = e.ask(e.questions(), patience)
            took, lines = time.time() - t, logged(before)[0]
            slay()
            e.procs = []
            got = dict(x.split("\t", 1) for x in out.splitlines() if "\t" in x)
            different = [k for k in got if got[k] != right.get(k)]
            missing = len(right.keys() - got.keys())
            verdict = "wrong" if different or (missing and not err) else "noticed" if err else "no effect"
            if n < 0:
                if verdict != "no effect":
                    raise RuntimeError(f"without damage: {verdict}, {len(got)} answers, {len(different)} different, {err[-500:]}")
                patience, usual = max(20, round(10 * took)), {re.sub(r"\d+", "", x) for x in lines}
                print(f"{a.name}: {took:.1f} s without damage, waits {patience} s at most", flush=True)
                continue
            trial = dict(seed=a.seed, damage=what, file=str(file), at=at, verdict=verdict, different=len(different), missing=missing, error=err[:300], seconds=round(took, 2))
            if verdict == "wrong":      # nobody told the client. Did the log say something that it does not say without damage?
                trial["log"] = [x[:300] for x in lines if re.sub(r"\d+", "", x) not in usual][:3]
            found["trials"].append(trial)
            (Path(a.work) / "rivals.json").write_text(json.dumps(found, indent=1))
        count = collections.Counter(x["verdict"] for x in found["trials"])
        print(f"{a.name}: {dict(count)} after {time.time() - began:.0f} s", flush=True)
    finally:
        slay()


def report(out, files):
    engines = {}
    for f in files:
        part = json.loads(Path(f).read_text())
        whole = engines.setdefault(part["name"], part | {"trials": []})
        whole["trials"] += part["trials"]
    Path(out).write_text(json.dumps(engines, indent=1))
    print(f"| | {' | '.join(engines)} |\n| --- |{' --- |' * len(engines)}")
    for what in (*KINDS, "together"):
        count = [collections.Counter(x["verdict"] for x in e["trials"] if what in (x["damage"], "together")) for e in engines.values()]
        print(f"| {what} | {' | '.join(', '.join(f'{c[v]} {v}' for v in VERDICTS if c[v]) or 'none' for c in count)} |")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--report"]:
        sys.exit(report(sys.argv[2], sys.argv[3:]))
    p = argparse.ArgumentParser()
    p.add_argument("--work", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--engine", required=True, help=f"KIND:PATH, a kind of {', '.join(ENGINES)}")
    p.add_argument("--client", type=Path, help="folder with psql, or the folder of MySQL with bin/mysql")
    p.add_argument("--trials", type=int, default=600, help="a multiple of 6 gives every kind of damage the same number")
    p.add_argument("--seed", type=int, default=1)
    measure(p.parse_args())
