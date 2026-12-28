#!/usr/bin/python3
"""Moves a running PostgreSQL 19 to our build and back again with switch/ingotsql-switch, while clients write.

Eight clients transfer money all the time and keep a list of the transactions that the server has confirmed. Their connection
string names both servers, nothing else changes for them. One more client writes without waiting for the disk.
PostgreSQL has its settings outside the data directory, as on Debian and Ubuntu, and a second database with a difficult name.

On the way the tool has to refuse where going on would lose data: another major version, an extension that is missing here,
an old server that still runs, one that was killed, and one that went on alone after the change. It also has to find one
changed row, to say which unlogged table does not come along, and to compare with a user who may only read. Passed: no confirmed transaction is missing or there twice, the total balance is right, all numbers are equal,
the indexes match their tables, our build reports no damaged page, and every refusal came with the right reason.
Both builds need the extension table_sum. Run it through ../damage/sandbox.sh.
"""
import argparse, ctypes, json, os, random, re, subprocess, sys, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "damage"))
from crash import ALARM, NEW_MAP, READ_ALL

TOOL, SECOND = HERE.parent.parent / "switch" / "ingotsql-switch", "Books of 'two' \\ \"three\""
CLIENTS, ACCOUNTS = 8, 20000
SETUP = f"""CREATE EXTENSION table_sum; CREATE EXTENSION amcheck; CREATE EXTENSION pg_prewarm;
CREATE TABLE account (id int PRIMARY KEY, balance bigint NOT NULL, pad text NOT NULL);
INSERT INTO account SELECT g, 1000, repeat('p', 100) FROM generate_series(1, {ACCOUNTS}) g;
CREATE TABLE transfer (client int, n int, a int, b int, at timestamptz DEFAULT now(), note text, PRIMARY KEY (client, n));
CREATE INDEX ON transfer USING gin (to_tsvector('simple', note)); CREATE INDEX ON transfer USING brin (at);
CREATE TABLE unimportant (n int, at timestamptz DEFAULT clock_timestamp());
CREATE ROLE checker LOGIN IN ROLE pg_read_all_data, pg_maintain"""
SETUP_SECOND = """CREATE SCHEMA "the tools"; CREATE EXTENSION table_sum SCHEMA "the tools"; CREATE TABLE "two\nlines" AS SELECT 1 a; CREATE UNLOGGED TABLE scratch AS SELECT 1 a;
CREATE SCHEMA "Year 'one'"; CREATE TABLE "Year 'one'"."a ""b"" c" AS SELECT g, md5(g::text) t FROM generate_series(1, 5000) g"""
QUIET = 'SELECT a FROM "two\nlines"'
INDEXES = "SELECT count(bt_index_check(c.oid, true)) FROM pg_class c JOIN pg_am m ON m.oid = relam WHERE relkind = 'i' AND amname = 'btree' AND relpersistence = 'p'"


def libpq(lib):
    pq, text, thing = ctypes.CDLL(f"{lib}/libpq.so.5"), ctypes.c_char_p, ctypes.c_void_p
    for name, result, arguments in (("PQconnectdb", thing, [text]), ("PQstatus", ctypes.c_int, [thing]), ("PQfinish", None, [thing]), ("PQexec", thing, [thing, text]), ("PQclear", None, [thing]),
                                    ("PQresultStatus", ctypes.c_int, [thing]), ("PQntuples", ctypes.c_int, [thing]), ("PQgetvalue", text, [thing, ctypes.c_int, ctypes.c_int]), ("PQerrorMessage", text, [thing])):
        f = getattr(pq, name)
        f.restype, f.argtypes = result, arguments
    return pq


class Session:
    "One connection. sql() gives the first column of the rows, or raises what the server or the network said."

    def __init__(self, pq, conninfo):
        self.pq, self.conn = pq, pq.PQconnectdb(f"{conninfo} user=postgres dbname=postgres".encode())
        if pq.PQstatus(self.conn):
            raise ConnectionError(self.close())

    def close(self):
        text = self.pq.PQerrorMessage(self.conn).decode().strip()
        self.pq.PQfinish(self.conn)
        return text

    def sql(self, text):
        r = self.pq.PQexec(self.conn, text.encode())
        try:
            if self.pq.PQresultStatus(r) not in (1, 2):
                raise ConnectionError(self.pq.PQerrorMessage(self.conn).decode().strip())
            return [self.pq.PQgetvalue(r, i, 0).decode() for i in range(self.pq.PQntuples(r))]
        finally:
            self.pq.PQclear(r)


class Client(threading.Thread):
    def __init__(self, number, pq, servers, end):
        super().__init__(daemon=True)
        self.number, self.pq, self.end, self.confirmed, self.errors, self.pauses, self.random = number, pq, end, set(), [], [], random.Random(number)
        self.conninfo = f"host={','.join(str(s.socket) for s in servers)} port={','.join(str(s.port) for s in servers)} target_session_attrs=read-write"

    def run(self):
        session, n, last = None, 1, time.monotonic()
        while not self.end.is_set():
            try:
                if session is None:
                    session = Session(self.pq, self.conninfo)
                    if session.sql(f"SELECT 1 FROM transfer WHERE client = {self.number} AND n = {n}"):      # the server had confirmed it, but the answer did not arrive
                        self.confirmed.add(n)
                        n += 1
                a, b = sorted(self.random.sample(range(1, ACCOUNTS + 1), 2))
                work = [f"UPDATE account SET balance = balance - 1 WHERE id = {a}", f"UPDATE account SET balance = balance + 1 WHERE id = {b}",
                        f"INSERT INTO transfer VALUES ({self.number}, {n}, {a}, {b}, DEFAULT, 'from {a} to {b}')"]
                session.sql("; ".join(work))
                self.confirmed.add(n)
                n, now = n + 1, time.monotonic()
                self.pauses.append((now - last, now))
                last = now
            except ConnectionError as x:
                if session:
                    session.close()
                    self.errors.append(str(x).splitlines()[0])
                session = None
                time.sleep(0.01)


class Careless(Client):
    "Does not wait for the disk, and nobody counts what it writes."

    def run(self):
        session, n = None, 0
        while not self.end.is_set():
            try:
                session = session or Session(self.pq, self.conninfo)
                session.sql(f"SET synchronous_commit = off; INSERT INTO unimportant VALUES ({n})")
                n += 1
            except ConnectionError:
                if session:
                    session.close()
                session = None
                time.sleep(0.01)


class Place:
    "A server with its programs and its data directory."

    def __init__(self, name, programs, work, port, options=""):
        self.bin, self.dir, self.port, self.options = Path(programs), Path(work) / name, port, options
        self.data, self.socket, self.at = self.dir / "data", self.dir / "s", f"host={self.dir / 's'} port={port} user=postgres"
        self.env = {"LC_ALL": "C", "PATH": "/usr/bin:/bin", "HOME": str(work)}
        self.socket.mkdir(parents=True)

    def do(self, name, *arguments, text=None):
        r = subprocess.run([self.bin / name, *map(str, arguments)], input=text, capture_output=True, text=True, env=self.env)
        if r.returncode:
            raise RuntimeError(f"{name}: {r.stderr or r.stdout}")
        return r.stdout.strip()

    def create(self, conf):
        self.do("initdb", "-D", self.data, "-U", "postgres", "-A", "trust", "-E", "UTF8", "--locale=C", "--no-sync")
        elsewhere = self.dir / "etc"
        elsewhere.mkdir()
        for x in ("postgresql.conf", "pg_hba.conf", "pg_ident.conf"):
            (self.data / x).rename(elsewhere / x)
        with open(elsewhere / "postgresql.conf", "a") as f:
            f.write(f"data_directory = '{self.data}'\nhba_file = '{elsewhere}/pg_hba.conf'\nident_file = '{elsewhere}/pg_ident.conf'\n"
                    f"listen_addresses = ''\nport = {self.port}\nunix_socket_directories = '{self.socket}'\n{conf}")
        self.options = f"-c config_file={elsewhere}/postgresql.conf"

    def start(self):
        self.do("pg_ctl", "start", "-w", "-s", "-D", self.data, "-l", self.dir / "log", *(["-o", self.options] if self.options else []))

    def stop(self, how="fast"):
        self.do("pg_ctl", "stop", "-w", "-s", "-D", self.data, "-m", how)

    def sql(self, text, database="postgres"):
        name = database.replace("\\", "\\\\").replace("'", "\\'")
        return self.do("psql", "-XAtq", "-v", "ON_ERROR_STOP=1", f"{self.at} dbname='{name}'", "-f", "-", text=text)


def main():
    ap = argparse.ArgumentParser()
    for o in ("--work", "--vanilla", "--ours"):
        ap.add_argument(o, required=True)
    ap.add_argument("--earlier", help="programs of an earlier major version, which the tool has to refuse")
    ap.add_argument("--seconds", type=float, default=2, help="how long the clients write between two steps")
    a = ap.parse_args()
    pq, r, wrong = libpq(Path(a.vanilla).parent / "lib"), {"clients": CLIENTS, "steps": []}, []
    old, new = Place("postgresql", a.vanilla, a.work, 5501), Place("ours", a.ours, a.work, 5502)
    old.create("autovacuum_naptime = 1s\ncheckpoint_timeout = 30s\nwork_mem = 5MB\n")
    r["versions"] = [p.do("postgres", "--version") for p in (old, new)]

    def tool(what, place, *arguments, expect, code=0, then=None):
        "Runs one command of the tool on the machine of this server. then: what to do when it asks for it."
        time.sleep(a.seconds)
        said, start = [], time.monotonic()
        p = subprocess.Popen([sys.executable, "-I", TOOL, "--bin", place.bin, *map(str, arguments)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=place.env)
        for line in p.stdout:
            said.append(line.rstrip().replace(str(a.work), "WORK"))
            if then and "now, the way you always do" in line:
                then()
        ok = p.wait() == code and all(any(e in x for x in said) for e in ([expect] if isinstance(expect, str) else expect))
        r["steps"].append({"step": what, "command": arguments[0], "exit": p.returncode, "seconds": round(time.monotonic() - start, 2), "ok": ok, "said": said})
        print("ok    " if ok else "NOT OK", what, "|", " / ".join(said)[-330:], flush=True)
        if not ok:
            wrong.append(what)

    def follows(standby):
        end = time.monotonic() + 30
        while not standby.sql("SELECT 1 FROM pg_stat_wal_receiver WHERE status = 'streaming'"):
            if time.monotonic() > end:
                raise RuntimeError("the standby does not follow")
            time.sleep(0.05)

    old.start()
    old.sql(SETUP)
    old.sql('CREATE DATABASE "{}"'.format(SECOND.replace('"', '""')))
    old.sql(SETUP_SECOND, SECOND)
    end = threading.Event()
    clients = [Client(i, pq, (old, new), end) for i in range(CLIENTS)]
    careless = Careless(CLIENTS, pq, (old, new), end)
    [c.start() for c in [*clients, careless]]

    if a.earlier:
        earlier = Place("earlier", a.earlier, a.work, 5503)
        earlier.create("")
        earlier.start()
        tool("refuses another major version", new, "join", earlier.at, new.data, code=1, expect="use pg_upgrade")
        earlier.stop()
    extra = Path(a.work) / "extra" / "extension"
    extra.mkdir(parents=True)
    (extra / "only_there.control").write_text("default_version = '1'\n")
    (extra / "only_there--1.sql").write_text("SELECT 1;\n")
    old.sql(f"SET extension_control_path = '$system:{extra.parent}'; CREATE EXTENSION only_there", SECOND)
    tool("refuses when an extension is missing here", new, "join", old.at, new.data, code=1, expect="extension only_there in database Books")
    old.sql("DROP EXTENSION only_there", SECOND)
    if new.data.exists():
        wrong.append("a refused join left files")
    planted, quiet, before = "", old.sql("SELECT pg_relation_filepath(oid) FROM pg_class WHERE relname LIKE 'two%'", SECOND), None
    if "--map" in new.do("pg_checksums", "--help"):
        old.sql("CHECKPOINT")
        before = (old.data / quiet).read_bytes()
        old.sql('UPDATE "two\nlines" SET a = 2', SECOND)
        while old.sql("SELECT relallvisible FROM pg_class WHERE relname LIKE 'two%'", SECOND) != "1":      # until then reading the table can change the page once more
            old.sql('VACUUM "two\nlines"', SECOND)
        old.sql("CHECKPOINT")
    tool("our build joins", new, "join", old.at, new.data, "--port", 5502, "--socket", new.socket, "--", "--no-sync", expect=["table public.scratch in database Books", "follows the old one, on port 5502"])
    if new.sql("SHOW work_mem") != "5MB":
        wrong.append("the settings did not come along")
    tool("refuses a role that sees less", new, "compare", *(p.at.replace("user=postgres", "user=checker") for p in (old, new)), code=1, expect="needs a superuser on both servers")
    tool("numbers, PostgreSQL writes", new, "compare", old.at, new.at, expect=["Equal: 5 tables", "elsewhere (foreign tables): public.scratch in"])
    if before:      # the disk gives back a page as it was before join, and nobody has changed it since
        file, log = new.data / quiet, new.dir / "log"
        new.stop()
        now, start = file.read_bytes(), log.stat().st_size if log.exists() else 0
        file.write_bytes(before + now[len(before):])
        new.start()
        try:
            wrong.append(f"an old page was read without an error: {new.sql(QUIET, SECOND)}")
        except RuntimeError as x:
            r["old_page_from_before_join"] = str(x).strip()[:200]
        new.stop()
        planted = log.read_bytes()[start:].decode(errors="replace")
        if "is not the version that was last written" not in planted:
            wrong.append("the log does not say that the page is old")
        file.write_bytes(now)
        new.start()
    tool("refuses while PostgreSQL still runs", new, "take-over", new.data, "--wait", 1, code=1, expect="waited 1 seconds for the old server to stop")
    tool("refuses after a kill", new, "take-over", new.data, code=1, expect="did not stop in order", then=lambda: old.stop("immediate"))
    old.start()
    follows(new)
    tool("our build takes over", new, "take-over", new.data, expect="it has everything that the old one had", then=old.stop)
    tool("PostgreSQL follows", old, "follow", old.data, new.at, expect="That is your way back", then=old.start)
    tool("numbers, our build writes", new, "compare", new.at, old.at, expect="Equal: 5 tables")
    tool("PostgreSQL takes over again", old, "take-over", old.data, expect="it has everything that the old one had", then=new.stop)
    tool("our build follows", new, "follow", new.data, old.at, expect="That is your way back", then=new.start)
    tool("numbers, PostgreSQL writes again", new, "compare", old.at, new.at, expect="Equal: 5 tables")
    time.sleep(a.seconds)
    end.set()
    [c.join(30) for c in [*clients, careless]]

    r["confirmed"], r["errors_seen_by_clients"] = sum(len(c.confirmed) for c in clients), sorted({x for c in clients for x in c.errors})
    r["errors_per_client"] = [len(c.errors) for c in clients]
    r["longest_pauses_s"] = [round(max(sorted(c.pauses, reverse=True)[i][0] for c in clients), 3) for i in range(3)]
    there = [tuple(map(int, x.split("|"))) for x in old.sql("SELECT client, n FROM transfer").splitlines()]
    r["lost"] = len({(c.number, n) for c in clients for n in c.confirmed} - set(there))
    r["twice"] = len(there) - len(set(there))
    r["not_known_to_a_client"] = len(set(there) - {(c.number, n) for c in clients for n in c.confirmed})
    r["balance_ok"] = old.sql("SELECT sum(balance), count(*) FROM account") == f"{1000 * ACCOUNTS}|{ACCOUNTS}"
    new.stop()
    new.start()      # so that every page comes from the disk again
    new.sql(READ_ALL)
    r["indexes_checked"] = [s.sql(INDEXES) for s in (old, new)]
    follows(new)

    a.seconds = 0      # nobody writes any more
    tool("our build takes over once more", new, "take-over", new.data, expect="it has everything that the old one had", then=old.stop)
    old.start()      # a mistake: now two servers accept changes
    old.sql("UPDATE account SET balance = balance + 1 WHERE id = 7")
    tool("refuses two servers that both accept changes", new, "compare", new.at, old.at, code=1, expect="does not follow the first one")
    old.stop()
    tool("refuses a server that went on alone", old, "follow", old.data, new.at, code=1, expect="has changes that the new one does not have")
    old.do("pg_rewind", "--write-recovery-conf", "-D", old.data, "--source-server", f"{new.at} dbname=postgres")      # what the tool says
    old.options += f" -c port={old.port} -c unix_socket_directories={old.socket}"      # those of the new server came with it
    old.start()
    follows(old)
    tool("the changes are gone after pg_rewind", new, "compare", new.at, old.at, expect="Equal: 5 tables")

    def written():      # the old server has everything, and it is on its disk
        new.sql("CHECKPOINT")
        at = new.sql("SELECT pg_current_wal_lsn()")
        while old.sql(f"SELECT pg_last_wal_replay_lsn() >= '{at}'") != "t":
            time.sleep(0.05)
        old.sql("CHECKPOINT")
    written()
    file = old.data / new.sql("SELECT pg_relation_filepath('account')")
    before = file.read_bytes()
    new.sql("UPDATE account SET balance = balance + 1 WHERE id = 7")
    written()
    old.stop()
    file.write_bytes(before)      # the disk of the standby lost that write. PostgreSQL reads the table without an error, so only a comparison can tell
    old.start()
    tool("finds one write that a standby has lost", new, "compare", new.at, old.at, code=1, expect="second server: 20000 rows")
    old.stop()
    logs = "".join(x.read_text(errors="replace") for x in (new.dir / "log", new.data / "startup.log")).replace(planted, "")
    r["false_alarms"] = [x[:200] for x in logs.splitlines() if ALARM.search(x) and NEW_MAP not in x]
    new.stop()
    r["wrong"], r["deadlocks"] = wrong, sum("deadlock" in x for c in clients for x in c.errors)
    r["passed"] = not (wrong or r["deadlocks"] or r["lost"] or r["twice"] or r["false_alarms"]) and r["balance_ok"] and r["confirmed"] > 0 and len(set(r["indexes_checked"])) == 1
    (Path(a.work) / "switch.json").write_text(json.dumps(r, indent=1))
    print({k: v for k, v in r.items() if k != "steps"}, "PASS" if r["passed"] else "FAIL", sep="\n")
    sys.exit(0 if r["passed"] else 1)


if __name__ == "__main__":
    main()
