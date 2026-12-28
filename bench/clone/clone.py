#!/usr/bin/python3
"""Is the second server that ingotsql-clone makes whole, and does the source lose anything? Eight clients move money between three tables all the time and know what
the server has confirmed. Passed: no line says FAIL. The parts:
  money   one clone after the other. Each has all money and the last transaction of every client, takes writes, and has a number of its own
  kill    the source is killed 8 times while the tool copies it. It loses nothing, and no half copy starts with wrong data
  flush   by turns with a copy of the tool that waits for the disk with every file: the slowest transaction of the source, where recovery starts, and the tool
          killed before the files are on the disk
  blocks  both servers have their data at the same place on the disk until one of them writes
  inside  what PostgreSQL 19 does itself: a second database in the same server, and only while nobody is in the first one
  size    how much more space a clone needs, and pg_basebackup beside it. Needs about 15 GB
  debian  PostgreSQL 16 of Ubuntu 24.04 with a job in pg_cron, from the packages postgresql-16 and postgresql-16-cron. As the user postgres
  ext4    what the tool says where blocks cannot be shared. The server "16 main" of that package has to be on ext4. As the user postgres
  plain   together with other parts: the source is an unmodified PostgreSQL 19
DIR has to be on XFS. For a try, as root: truncate -s 40G /x.img; mkfs.xfs /x.img; mkdir /x; mount -o loop /x.img /x; chown postgres: /x
With --copy it can be on any file system. Each clone is a full copy then, and debian and ext4 do not work.

clone.py --work DIR --ours BINDIR --vanilla BINDIR [--copy] [--times 20] [--other DIR] [--tmp DIR] [--tool FILE] PART...
--other: a directory on another disk, for pg_wal and a tablespace. --tmp: a place with a short path for the sockets of the tool, where /tmp is closed (sandbox.sh: /mnt)"""
import argparse, fcntl, os, random, re, signal, struct, subprocess, sys, threading, time
from pathlib import Path

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
for x in "--work", "--ours", "--vanilla":
    ap.add_argument(x, type=Path, required=True)
for x in "--other", "--tmp":
    ap.add_argument(x, type=Path)
ap.add_argument("--tool", type=Path, default=Path(__file__).resolve().parents[2] / "clone/ingotsql-clone")
ap.add_argument("--copy", action="store_true")
ap.add_argument("--times", type=int, default=20)
ap.add_argument("part", nargs="+", choices="money kill flush blocks inside size debian ext4 plain".split())
args = ap.parse_args()

W, OURS, PLAIN = args.work.absolute(), args.ours.absolute(), args.vanilla.absolute()
MODE, CLONES, PARTS = "copy" if args.copy else "share", args.times, args.part
OTHER = args.other.absolute() / W.name if args.other else W / "other"
SOURCE = PLAIN if "plain" in PARTS else OURS
MORE = ["--copy", "--set", "listen_addresses="] if args.copy else []
S, TOTAL, STOP, LOST, COUNT = W / "s", 90_000_000, threading.Event(), [], {"compared": 0, "PASS": 0, "FAIL": 0}
# The copy that waits for the disk with every file: the first start does it, and the flush at its end is left out
EACH = {'"fsync": "off" if KERNEL >= (5, 8) else "on"': '"fsync": "on"', "\n        flush(x)\n": "\n        pass\n"}
if args.tmp:
    os.environ["TMPDIR"] = str(args.tmp)
os.environ["PATH"] = f"{OURS}:{os.environ['PATH']}"
for x in (W, OTHER, S, W / "arch"):
    x.mkdir(exist_ok=True)


def run(*a, ok=True, **k):
    r = subprocess.run([str(x) for x in a], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, **k)
    if ok and r.returncode:
        raise Exception(f"{' '.join(map(str, a))[:150]}: {r.stdout[-600:]}")
    return r


def sql(port, text, base="postgres", host=S):
    return run(OURS / "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-h", host, "-p", port, "-U", "postgres", "-d", base, "-c", text).stdout.strip()


def say(good, name, more=""):
    word = "PASS" if good else "FAIL"
    COUNT[word] += 1
    COUNT["compared"] += 1
    print(word, name, more, flush=True)


def ctl(programs, data, *words, ok=True):
    return run(programs / "pg_ctl", "-D", data, "-l", f"{data}.log", "-w", "-t", "60", *words, ok=ok)


def make(programs, name, port, conf="", *more):
    run(programs / "initdb", "-D", W / name, "-U", "postgres", "-A", "trust", *more)
    with open(W / name / "postgresql.conf", "a") as f:
        f.write(f"port = {port}\nlisten_addresses = ''\nunix_socket_directories = '{S}'\n{conf}\n")
    ctl(programs, W / name, "start")
    return W / name


def clone(port, new, to, *more, programs=OURS):
    t = time.monotonic()
    r = run(W / "ingotsql-clone", f"host={S} port={port} user=postgres", new, "--port", to, *MORE, *more, ok=False)
    return r.returncode, r.stdout.strip(), time.monotonic() - t


class Client(threading.Thread):
    "Moves money between three tables in three places, and counts what the server has confirmed."
    def __init__(self, number):
        super().__init__(daemon=True)
        self.number, self.n, self.worst, self.random = number, 0, 0, random.Random(number)

    def run(self):
        while not STOP.is_set():
            p = subprocess.Popen([OURS / "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-h", S, "-p", "5450", "-U", "postgres", "postgres"], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            try:
                print(f"SELECT coalesce(max(n), 0) FROM done WHERE client = {self.number};", file=p.stdin, flush=True)
                n = int(p.stdout.readline())
                if n < self.n:
                    LOST.append(self.n - n)
                self.n = n
                while not STOP.is_set():
                    (a, i), (b, j) = sorted((self.random.randint(1, 3), self.random.randint(1, 30000)) for _ in "ab")
                    if (a, i) == (b, j):
                        continue
                    t, x = time.monotonic(), self.random.randint(1, 100)
                    print(f"BEGIN; UPDATE a{a} SET balance = balance - {x} WHERE id = {i}; UPDATE a{b} SET balance = balance + {x} WHERE id = {j}; "
                          f"INSERT INTO done VALUES ({self.number}, {n + 1}); COMMIT;\n\\echo ok", file=p.stdin, flush=True)
                    if p.stdout.readline() != "ok\n":
                        break
                    self.n = n = n + 1
                    self.worst = max(self.worst, time.monotonic() - t)
            except (ValueError, BrokenPipeError):
                time.sleep(0.2)
            finally:
                p.kill()
                p.wait()


def wrong(port, before):
    "What is not right in this server. before: what was confirmed for each client earlier."
    COUNT["compared"] += 1 + 2 * len(before)      # the money, and for each client its last transaction and how many there are
    money, done = sql(port, "SELECT (SELECT sum(balance) FROM a1) + (SELECT sum(balance) FROM a2) + (SELECT sum(balance) FROM a3), "
                            "(SELECT string_agg(client || ':' || m || ':' || c, ',') FROM (SELECT client, max(n) m, count(*) c FROM done GROUP BY 1) x)").split("|")
    done = {int(x): (int(y), int(z)) for x, y, z in (x.split(":") for x in done.split(","))}
    return ([] if int(money) == TOTAL else [f"money {money}"]) + [f"client {x}: {done.get(x)} of {y}" for x, y in before.items() if done.get(x, (0, 0))[0] < y or len(set(done[x])) > 1]


def bank():
    "The source: everything that could go wrong is in it."
    make(PLAIN, "p", 5451, "wal_level = logical")
    sql(5451, "CREATE TABLE feed (n int PRIMARY KEY); CREATE PUBLICATION feed FOR TABLE feed")
    make(SOURCE, "a", 5450, f"cluster_name = 'bank'\nmax_prepared_transactions = 10\nsynchronous_commit = local\nmax_wal_size = 256MB\nlog_directory = '{W}/a_logs'\nlogging_collector = on\n"
         f"external_pid_file = '{W}/a.pid'\ndata_directory = '{W}/a'\nshared_preload_libraries = 'pg_stat_statements'\ncron.nonsense = 'it''s \\\\ here'", "-X", OTHER / "a_wal")
    for x in ("archive_mode = on", f"archive_command = 'cp %p {W}/arch/%f'", "synchronous_standby_names = 'nobody'", "primary_conninfo = 'host=nowhere'", "primary_slot_name = 'mine'"):
        sql(5450, f"ALTER SYSTEM SET {x}")
    ctl(SOURCE, W / "a", "restart")
    for x in (W / "ts_same", OTHER / "ts_other"):
        x.mkdir()
        sql(5450, f"CREATE TABLESPACE {x.name} LOCATION '{x}'")
    sql(5450, "CREATE EXTENSION amcheck; CREATE EXTENSION pg_stat_statements; CREATE TABLE done (client int, n int, PRIMARY KEY (client, n)); CREATE TABLE feed (n int PRIMARY KEY); "
              + "".join(f"CREATE TABLE a{x} (id int PRIMARY KEY, balance bigint) {y}; INSERT INTO a{x} SELECT g, 1000 FROM generate_series(1, 30000) g; "
                        for x, y in ((1, ""), (2, "TABLESPACE ts_same"), (3, "TABLESPACE ts_other")))
              + f"CREATE TABLE filler AS SELECT g, repeat(md5(g::text), 8) t FROM generate_series(1, {450000 if MODE == 'share' else 50000}) g; "
              "CREATE UNLOGGED TABLE quick AS SELECT 1 x; CREATE TABLE doubt AS SELECT 'old' v")
    sql(5450, f"CREATE SUBSCRIPTION feed CONNECTION 'host={S} port=5451 user=postgres dbname=postgres' PUBLICATION feed")
    sql(5450, "BEGIN; UPDATE doubt SET v = 'new'; PREPARE TRANSACTION 'two''s'")


def places(path):
    "Where every block of 4 kB of a file lies on the disk, and how many of them the file system calls shared."
    found, shared, at = {}, 0, 0
    try:
        f = open(path, "rb")
    except FileNotFoundError:
        return found, shared
    with f:
        while True:
            b = bytearray(struct.pack("=QQLLLL", at, 2**63, 1, 0, 1000, 0) + bytes(56000))
            fcntl.ioctl(f, 0xC020660B, b)      # FIEMAP, which writes the file to the disk first
            n, flags = struct.unpack_from("=L", b, 20)[0], 1
            for i in range(n):
                at, disk, length, _, _, flags = struct.unpack_from("=QQQQQL", b, 32 + 56 * i)
                found.update(zip(range(at, at + length, 4096), range(disk, disk + length, 4096)))
                shared += length // 4096 if flags & 0x2000 else 0
                at += length
            if flags & 1:      # the last piece
                return found, shared


def together(old, new):
    "Compares where the files of two servers lie. Files of the new one, how many lie completely in the old one, and MB: all, at the same place, called shared."
    files = whole = blocks = same = shared = 0
    for top in "base", "global", "pg_tblspc":
        for at, _, names in os.walk(new / top, followlinks=True):
            for name in names:
                (here, n), there = places(Path(at, name)), places(old / Path(at, name).relative_to(new))[0]
                hits = sum(there.get(x) == y for x, y in here.items())
                files, whole, blocks, same, shared = files + 1, whole + (hits == len(here)), blocks + len(here), same + hits, shared + n
    return files, whole, blocks * 4096 / 1e6, same * 4096 / 1e6, shared * 4096 / 1e6


def shares(old, new, least):
    files, whole, size, same, shared = together(old, new)
    say(size and same >= least * size, f"{same:.1f} of {size:.1f} MB of the second server lie at the same place on the disk as in the source",
        f"({files} files, {whole} of them completely. The file system calls {shared:.1f} MB shared)")


def blocks():
    "the place of each block of 4 kB on the disk in both servers, the used space, all rows in both before and after writes on each side, the checksum of each page"
    make(SOURCE, "b", 5460)
    run(OURS / "pgbench", "-i", "-q", "-s", 10, "-h", S, "-p", 5460, "-U", "postgres", "postgres")
    sql(5460, "CHECKPOINT")
    data, before = int(sql(5460, "SELECT sum(pg_database_size(oid)) FROM pg_database")) / 1e6, used(W)
    code, text, t = clone(5460, W / "b_c", 5461)
    more = (used(W) - before) / 1e6
    print("   " + text.replace("\n", "\n   "))
    say(not code and text.startswith("Shared" if MODE == "share" else "Copied"), "the tool made a second server", f"exit {code}")
    if MODE == "share":
        shares(W / "b", W / "b_c", 0.9)
    say(more < data / 2 or MODE != "share", f"{more:.0f} MB more on the disk for {data:.0f} MB of data")

    def rows(port, which="true"):
        return sql(port, "SELECT " + ", ".join(f"(SELECT concat(count(*), ' rows ', sum(hashtextextended(t::text, 0))) FROM pgbench_{x} t WHERE {y})"
                                               for x, y in (("accounts", which), ("branches", "true"), ("tellers", "true"))))
    say(rows(5460) == rows(5461), "all rows are the same in both:", rows(5461))
    for port, rest, value in (5461, 0, 1), (5460, 5, 2):
        sql(port, f"UPDATE pgbench_accounts SET abalance = {value} WHERE aid % 10 = {rest}")
        sql(port, "CHECKPOINT")
    a, b = (sql(x, "SELECT count(*) FILTER (WHERE aid % 10 = 0 AND abalance = 1), count(*) FILTER (WHERE aid % 10 = 5 AND abalance = 2), sum(abalance), count(*) FROM pgbench_accounts")
            for x in (5460, 5461))
    say((a, b) == ("0|100000|200000|1000000", "100000|0|100000|1000000"), "100000 rows changed on each side, each server has only its own changes:", f"source {a}, clone {b}")
    rest = "aid % 10 NOT IN (0, 5)"
    say(rows(5460, rest) == rows(5461, rest), "the rows that nobody changed are the same in both:", rows(5461, rest))
    if MODE == "share":
        print("   after the writes {3:.1f} of {2:.1f} MB lie at the same place".format(*together(W / "b", W / "b_c")))
        sql(5460, "CREATE TABLE loaded WITH (autovacuum_enabled = off) AS SELECT g, repeat(md5(g::text), 8) t FROM generate_series(1, 200000) g")
        clone(5460, W / "b_d", 5462)
        table, rows = sql(5460, "SELECT pg_relation_filepath('loaded')"), "SELECT count(*), sum(hashtextextended(l::text, 0)) FROM loaded l"
        here, before = places(W / "b_d" / table)[0], places(W / "b" / table)[0]
        sql(5460, "VACUUM loaded")
        sql(5460, "CHECKPOINT")
        after = places(W / "b" / table)[0]
        same = [sum(x.get(k) == v for k, v in here.items()) * 4096 / 1e6 for x in (before, after)]
        size = len(here) * 4096 / 1e6
        say(same[0] > 0.9 * size and same[1] < 0.1 * size, f"the first VACUUM of a new table in the source writes it anew: {same[0]:.1f} of {size:.1f} MB at the same place before, {same[1]:.1f} after")
        say(sql(5460, rows) == sql(5462, rows), "and both servers have the same rows in it")
        ctl(SOURCE, W / "b_d", "stop")
    for x in "b", "b_c":
        ctl(SOURCE, W / x, "stop")
        r = run(OURS / "pg_checksums", "--check", "-D", W / x, ok=False).stdout
        n, broken = (int(re.search(rf"{y}:\s+(\d+)", r)[1]) for y in ("Blocks scanned", "Bad checksums"))
        say(n > 10000 and not broken, f"checksums of {x}: {n} pages, {broken} wrong")


def inside():
    "the answer of an unmodified PostgreSQL 19 with one session open and with none, the used space, and how many rows the second database has"
    make(PLAIN, "i", 5480, "file_copy_method = clone")
    sql(5480, "CREATE DATABASE shop")
    run(OURS / "pgbench", "-i", "-q", "-s", 10, "-h", S, "-p", 5480, "-U", "postgres", "shop")
    sql(5480, "CHECKPOINT")
    ask = [OURS / "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-h", S, "-p", "5480", "-U", "postgres", "postgres", "-c", "CREATE DATABASE second TEMPLATE shop STRATEGY file_copy"]
    guest = subprocess.Popen([OURS / "psql", "-XAtq", "-h", S, "-p", "5480", "-U", "postgres", "shop"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    print("SELECT 1;", file=guest.stdin, flush=True)
    guest.stdout.readline()
    r = run(*ask, ok=False)
    say(r.returncode and "is being accessed by other users" in r.stdout, "with one open session PostgreSQL 19 refuses:", " ".join(r.stdout.split()))
    guest.stdin.close()
    guest.wait()
    data, before = int(sql(5480, "SELECT pg_database_size('shop')")) / 1e6, used(W)
    r = run(*ask, ok=False)
    more = (used(W) - before) / 1e6
    say(not r.returncode and more < data / 4, f"with none it makes a second database in the same server: {more:.0f} MB more on the disk for {data:.0f} MB", r.stdout.strip())
    say(sql(5480, "SELECT count(*) FROM pgbench_accounts", "second") == "1000000", "the second database has all rows")
    ctl(PLAIN, W / "i", "stop")


def confirmed(clients):
    return {x.number: x.n for x in clients}


def watch(ended, seen):
    "What the source waits for while the first clone begins."
    while not ended.wait(0.2):
        for x in sql(5450, "SELECT concat_ws(' ', backend_type, wait_event_type, wait_event, substring(query, 'pg_backup_start|physical_replication_slot')) FROM pg_stat_activity "
                           "WHERE pid <> pg_backend_pid() AND (backend_type = 'checkpointer' OR query ~ 'SELECT pg_(backup_start|create_physical)')").split("\n"):
            seen[x] = seen.get(x, 0) + 1


def money():
    "in each clone all money, the last transaction and the number of them for 8 clients, 15 settings and objects, a write on each side, its own number; in 3 clones every table and index (pg_amcheck)"
    clients, times, lines, right = CLIENTS, [], [], 0
    time.sleep(4)
    calm, during = max(x.worst for x in clients), 0
    source = sql(5450, "SELECT system_identifier FROM pg_control_system()")
    numbers = {source}
    for k in range(CLONES):
        new, port, before = W / f"c{k}", 5500 + k, confirmed(clients)
        ended, seen = threading.Event(), {}
        if not k:
            threading.Thread(target=watch, args=(ended, seen), daemon=True).start()
        for x in clients:
            x.worst = 0
        code, text, t = clone(5450, new, port)
        during = max([during] + [x.worst for x in clients])
        ended.set()
        if seen:
            print("   the source waited (samples of 0.2 s):", sorted(seen.items(), key=lambda x: -x[1])[:5])
        if code:
            say(False, f"clone {k}", text)
            continue
        times.append(t)
        lines.append(text.split("\n")[0])
        bad = wrong(port, before)
        COUNT["compared"] += 18      # 15 settings and objects, and the writes in both directions
        if MODE == "share" and k in (0, CLONES - 1):      # no verdict: every block that the source has written since lies at a new place. "blocks" asks a source that rests
            print("   the source goes on writing: {3:.1f} of {2:.1f} MB of the clone still lie at the same place, {4:.1f} MB are shared with the source or another clone".format(*together(W / "a", new)))
        found = sql(port, "SELECT concat_ws(',', current_setting('archive_mode'), current_setting('synchronous_standby_names'), current_setting('primary_conninfo'), "
                          "current_setting('primary_slot_name'), current_setting('cluster_name'), current_setting('external_pid_file'), current_setting('data_directory'), "
                          "current_setting('log_directory'), current_setting('cron.nonsense'), (SELECT count(*) FROM pg_prepared_xacts), (SELECT v FROM doubt), (SELECT count(*) FROM quick), "
                          "(SELECT count(*) FROM pg_replication_slots), (SELECT concat(subenabled, subslotname) FROM pg_subscription), (SELECT count(*) > 0 FROM pg_stat_statements))")
        if found != (want := f"off,,,,clone_{port},,{new},log,it's \\ here,0,old,0,0,f,t"):
            bad.append(f"settings {found} instead of {want}")
        numbers.add(sql(port, "SELECT system_identifier FROM pg_control_system()"))
        here = sql(port, "SELECT count(*) FROM done")      # does a write get from one to the other?
        sql(port, "UPDATE a1 SET balance = balance + 1000000 WHERE id = 1; UPDATE a3 SET balance = 0; CREATE TABLE only_here (x int)")
        if sql(5450, "SELECT to_regclass('only_here') IS NULL") != "t" or wrong(5450, before):
            bad.append("a write in the clone is in the source")
        sql(5450, f"CREATE TABLE only_there{k} (x int); CHECKPOINT")
        if sql(port, f"SELECT to_regclass('only_there{k}') IS NULL, (SELECT count(*) FROM done)") != f"t|{here}":
            bad.append("a write in the source is in the clone")
        if k < 3:
            r = run(OURS / "pg_amcheck", "-h", S, "-p", port, "-U", "postgres", "--all", "--install-missing", "--heapallindexed", "--parent-check", ok=False)
            told = [x for x in r.stdout.split("\n") if x and "already exists, skipping" not in x]
            say(not r.returncode and not told, f"pg_amcheck in clone {k}: exit {r.returncode}", told[-3:] or "")
            ctl(SOURCE, new, "restart")
        if SOURCE == PLAIN and k == 2:      # the trial that costs nothing: IngotSQL opens the clone of an unmodified server
            ask = "SELECT " + ", ".join(f"(SELECT concat(count(*), ' rows ', sum(hashtextextended(t::text, 0))) FROM {x} t)" for x in ("a1", "a2", "a3", "done", "filler"))
            before = sql(port, ask)
            ctl(PLAIN, new, "stop")
            print("   pg_checksums --map:", run(OURS / "pg_checksums", "--map", "-D", new).stdout.strip().split("\n")[-1])
            ctl(OURS, new, "start")
            say(sql(port, ask) == before and sql(port, "SHOW integrity_map") == "on", "IngotSQL opens this clone, and every row is as before:", before)
        ctl(OURS, new, "stop")
        right += not bad
        if bad:
            say(False, f"clone {k}", "; ".join(bad))
    say(right == CLONES == len(numbers) - 1, f"{right} of {CLONES} clones right, {len(numbers) - 1} numbers of their own", f"fastest {min(times):.1f} s, slowest {max(times):.1f} s")
    print("  ", lines[0], "\n  ", lines[-1])
    print(f"   transactions {sum(x.n for x in clients)}, the slowest one {calm * 1000:.0f} ms before and {during * 1000:.0f} ms during the clones")
    print("   " + text.replace("\n", "\n   "))
    sql(5451, "INSERT INTO feed SELECT generate_series(1, 5)")
    time.sleep(2)
    left = sql(5450, "SELECT (SELECT count(*) FROM feed), (SELECT count(*) FROM pg_prepared_xacts), (SELECT count(*) FROM pg_replication_slots), (SELECT failed_count FROM pg_stat_archiver)")
    say(left == "5|1|0|0", "the source still gets its subscription, has its prepared transaction, no slot left, no archive error", left)
    code, text, t = clone(5451, W / "pc", 5452)
    say(not code and sql(5452, "SELECT count(*), (SELECT count(*) FROM pg_replication_slots) FROM feed") == "5|0", "clone of an unmodified PostgreSQL 19 with a slot in use", f"{t:.1f} s")
    ctl(PLAIN, W / "pc", "stop", ok=False)
    code, text, t = clone(5450, W / "inuse", 5451)
    say(code and "in use" in text, "port in use:", text)


def kill():
    "after each of 8 crashes of the source all its money, the last transaction and the number of them for 8 clients, and whether the half clone starts"
    code, text, t = clone(5450, W / "k", 5470)
    ctl(OURS, W / "k", "stop", ok=False)
    phase = float(re.search(r"files ([\d.]+), WAL", text)[1])
    for k in range(8):
        new = W / f"k{k}"
        p = subprocess.Popen([W / "ingotsql-clone", f"host={S} port=5450 user=postgres", new, "--port", str(5471 + k), *MORE], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        while p.poll() is None and not (new / "base").exists():      # the checkpoint takes most of the time. We want half a clone
            time.sleep(0.002)
        time.sleep(phase * k / 6)
        before, pid = confirmed(CLIENTS), int((W / "a/postmaster.pid").read_text().split("\n")[0])
        os.kill(pid, signal.SIGKILL)
        text = p.communicate()[0].strip().split("\n")
        for _ in range(20):
            time.sleep(0.5)
            if not ctl(SOURCE, W / "a", "start", ok=False).returncode:
                break
        bad = wrong(5450, before)
        if p.returncode and new.exists() and any(new.iterdir()):      # a half clone
            r = run(SOURCE / "pg_ctl", "-D", new, "-w", "-t", "20", "-l", f"{new}.log", "start", ok=False)
            half = "does not start: " + (Path(f"{new}.log").read_text().strip().split("\n")[-1][:110]) if r.returncode else f"starts, wrong: {wrong(5471 + k, {})}"
            bad += [half] if "wrong: [" in half and "wrong: []" not in half else []
        else:
            half = "not there" if p.returncode else f"whole, wrong: {wrong(5471 + k, {})}"
            bad += [half] if "wrong: [" in half and "wrong: []" not in half else []
        ctl(OURS, new, "stop", ok=False)
        say(not bad, f"source killed {phase * k / 6:.2f} s after the first file", f"{bad or ''} tool: {p.returncode} {text[0][:90]} | clone {half}")
    say(not LOST, "no confirmed transaction of the source is lost", LOST or "")


def flush():
    "in up to 10 clones, by turns from a copy of the tool that waits for the disk with every file and from the tool itself, all money and the last transaction for 8 clients; where recovery starts, also without the margin; whether a copy starts after the tool was killed 3 times between its first start and the flush"
    def slowest():
        time.sleep(1)      # a transaction counts when it has ended
        worst = max(x.worst for x in CLIENTS)
        for x in CLIENTS:
            x.worst = 0
        return worst * 1000
    count = min(CLONES, 10) // 2 * 2
    sql(5450, "CHECKPOINT")      # the first one of this source can wait 10 s for a standby that does not exist
    for k in range(count):
        new, port, now = W / f"f{k}", 5600 + k, k % 2
        slowest()
        time.sleep(8)
        calm, before, t = slowest(), confirmed(CLIENTS), time.monotonic()
        r = run(W / ("ingotsql-clone" if now else "each-file"), f"host={S} port=5450 user=postgres", new, "--port", port, *MORE,
                *(["--set", "crash_recovery_margin=0"] if k == count - 1 else []), ok=False)
        t, during = time.monotonic() - t, slowest()
        bad = [r.stdout.strip()[-300:]] if r.returncode else wrong(port, before)
        say(not bad, f"{'one flush' if now else 'each file'} {t:.1f} s, slowest transaction {calm:.0f} ms in 8 s before and {during:.0f} ms during the clone |", bad or re.search(r"Everything.*", r.stdout)[0])
        if now and not bad:
            log, label = (new / "server.log").read_text(), (new / "backup_label.old").read_text()
            said = re.search(r"redo LSN (\S+), checkpoint LSN ([^\s,]+)", log)
            wanted = re.search(r"START WAL LOCATION: (\S+)", label)[1], re.search(r"CHECKPOINT LOCATION: (\S+)", label)[1]
            say(said and said.groups() == wanted, f"recovery starts at the checkpoint of the backup, margin {sql(port, 'SHOW crash_recovery_margin')}", f"log {said and said.groups()}, label {wanted}")
            if k == 1:
                print("\n".join(f"   {x[11:23]} {x.partition('] ')[2][:130]}" for x in log.splitlines() if x[:2] == "20"))
        ctl(OURS, new, "stop", "-m", "immediate", ok=False)
    for k, wait in enumerate((0, 0.1, 0.3)):
        new, log = W / f"h{k}", W / f"h{k}/server.log"
        p = subprocess.Popen([W / "ingotsql-clone", f"host={S} port=5450 user=postgres", new, "--port", str(5620 + k), *MORE], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        while p.poll() is None and not (log.exists() and "system is shut down" in log.read_text()):
            time.sleep(0.001)
        time.sleep(wait)
        p.kill()
        p.communicate()
        time.sleep(0.5)      # its pg_ctl can still wait for the server
        state = re.search(r"cluster state: +(.*)", run(OURS / "pg_controldata", new).stdout)[1]
        half = "NOT COMPLETE" in (new / "postgresql.conf").read_text()
        codes = [ctl(OURS, new, x, ok=False).returncode for x in ("start", "restart")]
        text = Path(f"{new}.log").read_text()
        good = all(codes) and "NOT COMPLETE, delete this directory and run ingotsql-clone again" in text if half else not codes[1] and not wrong(5620 + k, {})      # whole: the second server can be on already, then start says no
        say(good, f"tool killed {wait} s after the first server had stopped, pg_control says '{state}':", f"{'half' if half else 'whole'}, start and restart end with {codes}")
        if half and not k:
            print("\n".join(f"   {x[:260]}" for x in text.splitlines()[:4]))
        ctl(OURS, new, "stop", "-m", "immediate", ok=False)
    bad = wrong(5450, confirmed(CLIENTS))
    say(not bad and not LOST, "the source has all its money and every transaction", bad or LOST or "")


def used(path):
    if MODE == "share":      # only in the virtual machine, elsewhere it would make every disk write
        os.sync()
    x = os.statvfs(path)
    return (x.f_blocks - x.f_bfree) * x.f_frsize


def size():
    "the place of each block on the disk, the number and two sums of all rows in both, used space and seconds beside pg_basebackup"
    for name, scale, port in ("small", 10, 5480), ("big", 340 if MODE == "share" else 12, 5483):
        make(OURS, name, port, "wal_level = minimal\nmax_wal_senders = 0\nmax_wal_size = 4GB\nshared_buffers = 1GB\nmaintenance_work_mem = 512MB")
        run(OURS / "pgbench", "-i", "-q", "-s", scale, "-h", S, "-p", port, "-U", "postgres", "postgres")
        with open(W / name / "postgresql.conf", "a") as f:
            f.write("wal_level = replica\nmax_wal_senders = 5\n")
        ctl(OURS, W / name, "restart")
        a = used(W)
        code, text, t = clone(port, W / f"{name}_c", port + 1)
        b = used(W)
        say(not code, f"{name}: {sql(port, 'SELECT pg_size_pretty(sum(pg_database_size(oid))) FROM pg_database')}, clone {t:.1f} s, {(b - a) / 1e6:.0f} MB more on the disk", text.split("\n")[0])
        if MODE == "share":
            shares(W / name, W / f"{name}_c", 0.9)
        rows = [sql(x, "SELECT count(*), sum(aid::bigint * (abalance + 7)), sum(bid) FROM pgbench_accounts") for x in (port, port + 1)]
        say(rows[0] == rows[1], "number and sums of all rows are the same in both:", rows[1])
        b = used(W)
        t = time.monotonic()
        run(OURS / "pg_basebackup", "-h", S, "-p", port, "-U", "postgres", "-c", "fast", "-D", W / f"{name}_b")
        t = time.monotonic() - t
        print(f"   pg_basebackup {t:.1f} s (without a start), {(used(W) - b) / 1e6:.0f} MB more on the disk")
        for x in (name, f"{name}_c"):
            ctl(OURS, W / x, "stop")


def debian():
    "rows that a job writes every second in the source and in the clone, 4 settings, the file with the process number, the version, the place of each block"
    N = W.name      # the package keeps its settings in /etc, and they name the data directory and a file for the process number
    run("pg_createcluster", "16", N, "-d", W / "deb16", "-p", "5490")
    with open(f"/etc/postgresql/16/{N}/conf.d/cron.conf", "w") as f:
        f.write("shared_preload_libraries = 'pg_cron, pg_stat_statements'\ncron.use_background_workers = on\n")
    run("pg_ctlcluster", "16", N, "start")
    H = "/var/run/postgresql"
    sql(5490, "CREATE EXTENSION pg_cron; CREATE TABLE ticks (at timestamptz DEFAULT now())", host=H)
    sql(5490, "SELECT cron.schedule('tick', '1 second', 'INSERT INTO ticks DEFAULT VALUES')", host=H)
    time.sleep(3)
    pid = Path(f"{H}/16-{N}.pid").read_text()
    r = run(W / "ingotsql-clone", f"host={H} port=5490", W / "deb16c", "--port", "5491", ok=False)
    print("   " + r.stdout.strip().replace("\n", "\n   "))
    ask = "SELECT count(*), current_setting('external_pid_file'), current_setting('config_file'), current_setting('hba_file'), current_setting('shared_preload_libraries') FROM ticks"
    a, b = sql(5491, ask, host=H), sql(5490, ask, host=H)
    time.sleep(4)
    c, d = sql(5491, ask, host=H), sql(5490, ask, host=H)
    say(a == c and b != d and Path(f"{H}/16-{N}.pid").read_text() == pid, "PostgreSQL 16 of Ubuntu: jobs of pg_cron run in the source only", f"\n   clone  {c}\n   source {d}")
    say("16" in sql(5491, "SHOW server_version", host=H), "version", sql(5491, "SHOW server_version", host=H))
    say(c.split("|")[1] == "" and c.split("|")[4] == "pg_stat_statements", "the clone names no process file and loads only pg_stat_statements")
    shares(W / "deb16", W / "deb16c", 0.8)
    run("pg_ctlcluster", "16", N, "stop")


def ext4():
    "the exit code of the tool, and that nothing is left where it refuses"
    H = "/var/run/postgresql"
    new = Path(f"/var/lib/postgresql/second_{W.name}")
    run("pg_ctlcluster", "16", "main", "start", ok=False)      # it is off after a power failure
    for name, source, to, more, text in (("ext4 to ext4", f"host={H} port=5432", new, [], "cannot share blocks"), ("XFS to ext4", f"host={S} port=5450 user=postgres", new, [], "is not on the same file system"),
                                         ("ext4 to ext4 with --copy", f"host={H} port=5432", new, ["--copy"], "Copied ")):
        r = run(W / "ingotsql-clone", source, to, "--port", "5495", *more, ok=False)
        say(bool(r.returncode) != bool(more) and (more or not new.exists()) and text in r.stdout, f"{name}: exit {r.returncode}", r.stdout.strip().split("\n")[0])
    say(sql(5495, "SELECT 1", host=H) == "1", "the full copy answers")
    run("/usr/lib/postgresql/16/bin/pg_ctl", "-D", new, "-m", "fast", "stop")


bad = 0
try:
    text = args.tool.read_text()
    (W / "ingotsql-clone").write_text(text)
    for x, y in EACH.items():
        if text.count(x) != 1:
            sys.exit(f"The tool has changed, so this test cannot make the copy without the flush. Not found: {x.strip()}")
        text = text.replace(x, y)
    (W / "each-file").write_text(text)
    for x in "ingotsql-clone", "each-file":
        (W / x).chmod(0o755)
    CLIENTS = [Client(x) for x in range(8)]
    for part in [x for x in PARTS if x != "plain"]:
        COUNT.update(dict.fromkeys(COUNT, 0))
        print(f"== {part}", flush=True)
        t = time.monotonic()
        try:
            if part in ("money", "kill", "ext4", "flush") and not CLIENTS[0].ident:
                bank()
                for x in CLIENTS:
                    x.start()
            if part in ("size", "debian") and CLIENTS[0].ident and not STOP.is_set():      # what they write would count as space of the clone
                STOP.set()
                for x in CLIENTS:
                    x.join(20)
                for x in "a", "p":
                    ctl(OURS, W / x, "stop", "-m", "immediate")
            globals()[part]()
        except Exception as x:
            say(False, part, f"{type(x).__name__} {x}")
        print(f"== {part}: {COUNT['PASS'] + COUNT['FAIL']} checks with {COUNT['compared']} comparisons, {COUNT['FAIL']} failed, {time.monotonic() - t:.0f} s. Compared: {globals()[part].__doc__}", flush=True)
        bad += COUNT["FAIL"]
finally:
    STOP.set()
    for x in W.glob("*/postmaster.pid"):
        ctl(OURS, x.parent, "stop", "-m", "immediate", ok=False)
print(f"== end, {bad} failed", flush=True)
sys.exit(bad > 0)
