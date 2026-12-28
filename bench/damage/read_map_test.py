"""Test of docs/format.md: a server makes files, read_map.py checks them, then exactly the damaged pages are named.

    sandbox.sh read_map_test.py EMPTY_FOLDER --vanilla PROGRAMS_OF_POSTGRESQL_19 --ours PROGRAMS_OF_INGOTSQL

Needs 400 MB."""
import argparse, os, re, subprocess, sys
p = argparse.ArgumentParser()
for name in "work", "vanilla", "ours": p.add_argument("--" + name, required=True)
a = p.parse_args()
W, D, B, SIZE = a.work, a.work + "/data", a.ours, 8192
ENV = {"LC_ALL": "C", "PATH": "/usr/bin:/bin", "HOME": W, "LD_LIBRARY_PATH": f"{B}/../lib:{B}/../lib/x86_64-linux-gnu"}
failed = []
def run(*cmd, ok=(0,)):
    r = subprocess.run(cmd, capture_output=True, text=True, env=ENV)
    if r.returncode not in ok: sys.exit(f"{cmd}: {r.returncode}\n{r.stdout[-1500:]}\n{r.stderr[-1500:]}")
    return r
def start(options=""): run(B + "/pg_ctl", "-D", D, "-w", "-t", "200", "-l", W + "/log", "-o", options, "start")
def stop(): run(B + "/pg_ctl", "-D", D, "-w", "-t", "200", "-m", "fast", "stop")
def sql(db, *statements):
    return run(B + "/psql", "-h", W, "-U", "postgres", "-d", db, "-XAtq", "-v", "ON_ERROR_STOP=1", *(x for s in statements for x in ("-c", s))).stdout.strip()
def place(path, block): return f"{D}/{path}" + (f".{block // 131072}" if block >= 131072 else ""), block % 131072 * SIZE
def get(path, block):
    name, at = place(path, block)
    with open(name, "rb") as f: f.seek(at); return f.read(SIZE)
def put(path, block, page):
    name, at = place(path, block)
    with open(name, "r+b") as f: f.seek(at); f.write(page)
def check(what, good, detail=""):
    print("pass" if good else "FAIL", what, detail, flush=True)
    if not good: failed.append(what)
def reader():
    r = run("/usr/bin/python3", "-I", os.path.dirname(os.path.abspath(__file__)) + "/read_map.py", D, ok=(0, 1, 2))
    named = {(re.sub(r"\.\d+$", "", m[1]), int(m[2])) for m in re.finditer(r"^(\S+) block (\d+): ", r.stdout, re.M)}
    return r.returncode, named, (r.stdout.strip().splitlines() or [""])[-1], r
def blocks(text):      # pg_checksums counts from the start of a file, read_map.py through all files of a table
    found = re.findall(r'in file "' + re.escape(D) + r'/([^"]+)", block (\d+)', text) + [(f, b) for b, f in re.findall(r'block (\d+) in file "' + re.escape(D) + r'/([^"]+)" is not', text)]
    return {(re.sub(r"\.\d+$", "", f), int(b) + 131072 * int((re.search(r"\.(\d+)$", f) or [0, 0])[1])) for f, b in found}
def all_fit(what):
    code, named, last, r = reader()
    check(what, code == 0 and not named, last + " " + str(sorted(named)[:4]) + r.stderr[-300:])
    return last
def rows(table, n, more=""):
    return (f"CREATE TABLE {table} (id int, x text){more}", f"ALTER TABLE {table} ALTER x SET STORAGE PLAIN",
            f"INSERT INTO {table} SELECT i, repeat('x', 5000) FROM generate_series(1, {n}) i")
run(B + "/initdb", "-D", D, "-U", "postgres", "-A", "trust", "--no-sync", "-E", "UTF8", "--locale=C")
with open(D + "/postgresql.conf", "a") as f:
    f.write(f"listen_addresses=''\nunix_socket_directories='{W}'\nautovacuum=off\nshared_buffers=64MB\nmax_wal_size=256MB\nmin_wal_size=32MB\ncheckpoint_timeout=1h\nmax_connections=20\n")
os.mkdir(W + "/space")
start()
SIZES = 1, 63, 64, 65, 5000
for n in SIZES: sql("postgres", *rows(f"t{n}", n))
sql("postgres", "CREATE INDEX t5000_id ON t5000 (id)", "CREATE UNLOGGED TABLE u (id int PRIMARY KEY, x text)",
    "INSERT INTO u SELECT i, repeat('u', 1000) FROM generate_series(1, 2000) i", f"CREATE TABLESPACE other LOCATION '{W}/space'",
    *rows("s", 70, " TABLESPACE other"), "CREATE INDEX s_id ON s (id) TABLESPACE other",
    *rows("shrink", 130), *rows("gone", 70), "CHECKPOINT", "DELETE FROM shrink WHERE id > 40", "DROP TABLE gone", "VACUUM")
pages = lambda table: int(sql("postgres", f"SELECT pg_relation_size('{table}') / 8192"))
check("sizes", [pages(f"t{n}") for n in SIZES] == list(SIZES) and pages("shrink") == 40 and pages("s") == 70, str(pages("shrink")))
sql("template1", "CREATE DATABASE copy TEMPLATE postgres STRATEGY FILE_COPY", "CREATE DATABASE usual TEMPLATE postgres STRATEGY WAL_LOG")
sql("copy", "UPDATE t1 SET id = 2")
sql("postgres", *rows("big", 10))
where = lambda db, table: sql(db, f"SELECT pg_relation_filepath('{table}')")
path = {t: where("postgres", t) for t in ("t1", "t63", "t64", "t65", "t5000", "t5000_id", "s", "big")}
copy = {t: where("copy", t) for t in ("t64", "t65", "t5000")}
stop()
os.truncate(f"{D}/{path['big']}", 2**30)            # empty pages up to the end of the first segment, as a hole
open(f"{D}/{path['big']}.1", "wb").close()
start()
sql("postgres", "INSERT INTO big SELECT i, repeat('y', 5000) FROM generate_series(1, 200) i")
stop()
check("two segments", os.path.getsize(f"{D}/{path['big']}.1") >= 199 * SIZE, str(os.path.getsize(f"{D}/{path['big']}.1") // SIZE))
all_fit("new files")
old = get(path["t5000"], 4320)
start(); sql("postgres", "UPDATE t5000 SET id = -1 WHERE id = 4321", "UPDATE t63 SET id = -id WHERE id > 60"); stop()
all_fit("after changes")
def flip(page, byte): return page[:byte] + bytes([page[byte] ^ 4]) + page[byte + 1:]
EMPTY = bytes(SIZE)
damage = {(path["t5000"], 4320): old, (path["t63"], 7): get(path["t64"], 7), (path["t65"], 64): EMPTY,
          (path["t1"], 0): flip(get(path["t1"], 0), 6000), (path["big"], 131075): EMPTY,
          (path["s"], 69): flip(get(path["s"], 69), 4001), (copy["t64"], 63): get(copy["t65"], 63),
          (path["t5000_id"], 3): EMPTY, (path["t5000"] + "_vm", 0): flip(get(path["t5000"] + "_vm", 0), 100)}
good = {where_: get(*where_) for where_ in damage}
check("damage is damage", all(good[w] != damage[w] for w in damage))
for w, page in damage.items(): put(*w, page)
code, named, last, r = reader()
check("exactly the damaged pages", code == 1 and named == set(damage), last + " " + str(sorted(named ^ set(damage))[:6]))
print(r.stdout)
r = run(a.vanilla + "/pg_checksums", "--check", "-D", D, ok=(0, 1))
theirs = blocks(r.stderr)
check("PostgreSQL's pg_checksums --check names nothing else", theirs <= named, f"{len(theirs)} of {len(damage)}: " + ", ".join(f"{f} block {b}" for f, b in sorted(theirs)))
r = run(B + "/pg_checksums", "--map", "-D", D, ok=(0, 1))
tool = blocks(r.stderr)
check("pg_checksums --map names the same", tool == named, str(sorted(tool ^ named)))
code, again, last, r = reader()
check("the same pages after --map", code == 1 and again == named, last)
for w, page in good.items(): put(*w, page)
all_fit("pages put back")
end = os.path.getsize(f"{D}/{copy['t5000']}") // SIZE - 1
lost = get(copy["t5000"], end); os.truncate(f"{D}/{copy['t5000']}", end * SIZE)
code, named, last, r = reader()
check("a file that lost its last page", code == 1 and named == {(copy["t5000"], end)}, last + " " + r.stdout.splitlines()[0])
put(copy["t5000"], end, lost)
all_fit("page put back")
start("-c integrity_map=off"); sql("postgres", "UPDATE t64 SET id = id + 1"); code, named, last, r = reader()
check("a running server is refused", code == 2, r.stderr.strip()); stop()
code, named, last, r = reader()
check("no id after a start without the map", code == 2, r.stderr.strip())
run(B + "/pg_checksums", "--map", "-D", D)
last = all_fit("after pg_checksums --map")
empty = 0
for folder, _, files in os.walk(D, followlinks=True):
    if not re.search(r"/(global|base/\d+|PG_19_\d+/\d+)$", folder): continue
    for f in files:
        m = re.fullmatch(r"(\d+)(_vm|_init)?(\.\d+)?", f)
        if m and (m[2] == "_init" or m[1] + "_init" not in files):
            with open(f"{folder}/{f}", "rb") as g:
                while page := g.read(SIZE): empty += page[14:16] == b"\0\0"
check("only empty pages are without an entry", f" {empty} have no entry" in last, str(empty))
start(); check("the server still reads all", sql("postgres", "SELECT count(*) FROM t5000") == "5000"); stop()
start()
segment = sql("postgres", "SELECT pg_walfile_name(pg_current_wal_insert_lsn())")
sql("postgres", "SELECT pg_replication_origin_create('one')", "SELECT pg_replication_origin_advance('one', '0/12345678')", "CHECKPOINT",
    "INSERT INTO t1 VALUES (7, 'after the checkpoint')")
run(B + "/pg_ctl", "-D", D, "-w", "-m", "immediate", "stop")
r = run(a.vanilla + "/pg_waldump", "-r", "ReplicationOrigin", f"{D}/pg_wal/{segment}", ok=(0, 1))
records = re.findall(r"desc: SET set (\d+; lsn \S+);", r.stdout)
check("PostgreSQL's pg_waldump reads our records", records[-2:] == ["1; lsn 0/12345678", "65535; lsn 0/00000000"], str(records))
run(a.vanilla + "/pg_ctl", "-D", D, "-w", "-t", "200", "-l", W + "/log", "start")
found = sql("postgres", "SELECT current_setting('server_version'), (SELECT count(*) FROM t1 WHERE id = 7), external_id, remote_lsn FROM pg_replication_origin_status")
stop()
check("PostgreSQL recovers from our WAL after a crash", re.fullmatch(r"19\S*\|1\|one\|0/12345678", found), found)
code, named, last, r = reader()
check("no id after PostgreSQL ran on the folder", code == 2, r.stderr.strip())
print("FAILED: " + ", ".join(failed) if failed else "all passed")
sys.exit(bool(failed))
