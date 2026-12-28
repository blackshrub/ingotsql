#!/usr/bin/python3
"""Can a server remove rows that the exported snapshot of a new logical replication slot still shows?
While CREATE_REPLICATION_SLOT ... LOGICAL ... (SNAPSHOT 'export') runs, the slot keeps old rows. At the end ReplicationSlotRelease() gives this protection up, and
PostgreSQL 19.0 takes the flag PROC_IN_LOGICAL_DECODING away only after that. Because of the flag the xmin of the walsender does not count. gdb holds the walsender
when the slot has just given its protection up. Meanwhile one session deletes rows 1 to 100, updates rows 101 to 200 and runs VACUUM. Then a third session takes the snapshot and counts.
Case 1: as above. Case 2: the third session reads through the index as well. Case 3: a transaction that began before the slot was made stays open until the third
session has the snapshot, then VACUUM runs once more. Case 4: as case 1 without gdb, so everything happens after the release.
Right is 1000 rows, 100 of 1 to 100, 100 of 101 to 200 and all of these 100 with the value from before the update; through the index 200 rows, 200 old values.

python3 gap.py BIN WORKDIR      BIN is the bin folder of a server that was built with symbols
As root, because yama lets only root attach gdb. WORKDIR is an empty folder and stays. The server runs as nobody and listens on a socket only."""
import queue, re, shutil, subprocess, sys, threading, time
from pathlib import Path

BIN, WORK = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": str(WORK), "LD_LIBRARY_PATH": str(BIN.parent / "lib")}
NOBODY = ["setpriv", "--reuid", "nobody", "--regid", "nogroup", "--clear-groups"]
COUNT = ("SELECT count(*), count(*) FILTER (WHERE id <= 100), count(*) FILTER (WHERE id BETWEEN 101 AND 200), "
         "count(*) FILTER (WHERE id BETWEEN 101 AND 200 AND v = 0) FROM t;")
INDEX = "SELECT count(*), count(*) FILTER (WHERE v = 0) FROM t WHERE id BETWEEN 1 AND 200;"
GDB = """set pagination off
handle SIGUSR1 SIGUSR2 SIGURG SIGALRM SIGPIPE nostop noprint pass
break *ReplicationSlotRelease
shell touch {0}.ready
continue
tbreak *ReplicationSlotsComputeRequiredXmin
continue
finish
delete
printf "HELD when the slot had given its protection up\\n"
backtrace 3
shell touch {0}.held; for i in $(seq 1 1200); do test -e {0}.go && break; sleep 0.05; done
detach
"""


class Session:
    """A psql that stays open."""
    def __init__(self, options=""):
        self.psql = subprocess.Popen([*NOBODY, BIN / "psql", "-XqAt", f"host={WORK} user=postgres dbname=postgres {options}"], env=ENV, cwd=WORK, text=True,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.lines = queue.Queue()
        threading.Thread(target=lambda: [self.lines.put(line.rstrip("\n")) for line in self.psql.stdout], daemon=True).start()

    def send(self, text):
        self.psql.stdin.write(text + "\n\\echo done\n")
        self.psql.stdin.flush()

    def answer(self):
        found = []
        while (line := self.lines.get(timeout=60)) != "done":
            found.append(line)
        if any(re.match("(ERROR|FATAL|psql:)", line) for line in found):
            raise RuntimeError("\n".join(found))
        return found

    def ask(self, text):
        self.send(text)
        return self.answer()

    def close(self):
        self.psql.stdin.close()
        self.psql.wait(20)


def until(what, seconds=60):
    end = time.monotonic() + seconds
    while not (found := what()):
        if time.monotonic() > end:
            raise RuntimeError("waited too long")
        time.sleep(0.02)
    return found


def control(*words):
    subprocess.run([*NOBODY, BIN / "pg_ctl", "-D", WORK / "data", "-w", "-s", *words], env=ENV, cwd=WORK, check=True)


def hold(pid, name):
    """Attach gdb to a walsender of this server. It lets the walsender run up to the place between the two steps."""
    parent = re.search(r"^PPid:\s+(\d+)", Path(f"/proc/{pid}/status").read_text(), re.M)[1]
    if parent != (WORK / "data/postmaster.pid").read_text().split()[0]:
        raise RuntimeError(f"process {pid} is not of this server")
    Path(f"{name}.gdb").write_text(GDB.format(name))
    gdb = subprocess.Popen(["/usr/bin/gdb", "-nx", "-batch", "-iex", "set debuginfod enabled off", "-p", pid, "-x", f"{name}.gdb"], cwd=WORK, env=ENV,
                           stdin=subprocess.DEVNULL, stdout=open(f"{name}.out", "w"), stderr=subprocess.STDOUT)
    until(Path(f"{name}.ready").exists)
    return gdb


def case(number):
    name = str(WORK / f"case{number}")
    other = Session()
    until(lambda: other.ask("SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'walsender';") == ["0"])
    other.ask("DROP TABLE IF EXISTS t;\nCREATE TABLE t (id int PRIMARY KEY, v int);\nINSERT INTO t SELECT i, 0 FROM generate_series(1, 1000) i;\nVACUUM t;")
    older = gdb = None
    if number == 3:
        older = Session()
        older.ask("BEGIN ISOLATION LEVEL REPEATABLE READ;\nSELECT 1;")
    slot = Session("replication=database")
    pid = until(lambda: other.ask("SELECT pid FROM pg_stat_activity WHERE backend_type = 'walsender';"))[0]
    try:
        if number != 4:
            gdb = hold(pid, name)
        slot.send("CREATE_REPLICATION_SLOT gap TEMPORARY LOGICAL pgoutput (SNAPSHOT 'export');")
        if number != 4:
            until(Path(f"{name}.held").exists)
        else:
            snapshot = slot.answer()[0].split("|")[2]
        xmin = other.ask(f"SELECT backend_xmin FROM pg_stat_activity WHERE pid = {pid};")[0]
        other.ask("DELETE FROM t WHERE id <= 100;")
        other.ask("UPDATE t SET v = 1 WHERE id BETWEEN 101 AND 200;")
        vacuum = "\n".join(other.ask("VACUUM (VERBOSE) t;"))
    finally:
        if gdb:
            Path(f"{name}.go").touch()
            gdb.wait(60)
    if number != 4:
        snapshot = slot.answer()[0].split("|")[2]
    third = Session()
    third.ask(f"BEGIN ISOLATION LEVEL REPEATABLE READ;\nSET TRANSACTION SNAPSHOT '{snapshot}';")
    if older:
        older.close()
        until(lambda: other.ask("SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend';") == ["2"])
        other.ask("VACUUM t;")
    found, right = third.ask(COUNT)[0], "1000|100|100|100"
    if number == 2:
        third.ask("SET LOCAL enable_seqscan = off;\nSET LOCAL enable_bitmapscan = off;")
        plan = "".join(third.ask("EXPLAIN (COSTS OFF) " + INDEX))
        found, right = f"{found}, {re.search('Index[A-Za-z ]* Scan', plan)[0]} {third.ask(INDEX)[0]}", f"{right}, Index Scan 200|200"
    removed, cutoff = re.search(r"tuples: (.*)", vacuum)[1], re.search(r"removable cutoff: (\d+)", vacuum)[1]
    held = re.search(r"HELD.*", Path(f"{name}.out").read_text())[0] if gdb else "not held"
    print(f"case {number}: {found}  {'right' if found == right else 'WRONG'}\n    xmin of the walsender {xmin}, cutoff of VACUUM {cutoff}, tuples {removed}\n    {held}", flush=True)
    for session in (third, slot, other):
        session.close()


if any(WORK.iterdir()):
    sys.exit(f"{WORK} is not empty")
shutil.chown(WORK, "nobody", "nogroup")
subprocess.run([*NOBODY, BIN / "initdb", "-D", WORK / "data", "-U", "postgres", "-A", "trust", "-N", "-E", "UTF8", "--locale=C"], env=ENV, cwd=WORK, check=True,
               stdout=subprocess.DEVNULL)
with open(WORK / "data/postgresql.conf", "a") as conf:
    conf.write(f"listen_addresses = ''\nunix_socket_directories = '{WORK}'\nwal_level = logical\nautovacuum = off\nfsync = off\nshared_buffers = 32MB\n")
control("-l", WORK / "log", "start")
try:
    print(subprocess.run([BIN / "postgres", "-V"], env=ENV, capture_output=True, text=True).stdout.strip(), "in", BIN.parent.name, flush=True)
    for number in (1, 2, 3, 4):
        case(number)
finally:
    control("-m", "immediate", "stop")
