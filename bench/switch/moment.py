#!/usr/bin/python3
"""Do both servers compute their numbers for the same moment? While clients change three tables in every transaction, with savepoints, rollbacks and
transactions in two phases, compare runs again and again. A transaction that only one side counts would make the numbers different.
Passed: every comparison says equal, clients committed during each of them, no client ever waited for one of its sessions, and no client got an error.
--many: some transactions have 70 savepoints. PostgreSQL's list of running transactions is not complete then, so compare has to wait for a better moment.
--old: the first server has version 15 to 18, and the new one follows it through logical replication. The role of compare there has REPLICATION and SELECT and
nothing else. A second database has clients too, some transactions stay open for a while with 100 savepoints and 2,000 rows, and in every third comparison a
lock on the new server holds up the changes. Then come a commit that hangs, one changed row that compare has to find, and a server that nobody uses any more.
--fault: the comparisons of --old with a mistake in a copy of the tool. Here they have to fail.

moment.py --work DIR (--vanilla BINDIR | --old BINDIR) --ours BINDIR [--times 40] [--clients 32] [--many] [--fault NAME] [--tool FILE]"""
import argparse, json, re, signal, subprocess, sys, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from switch import Place, TOOL

ROWS = 20000
PICK = f"\\set a random(1, {ROWS})\n\\set b random(1, {ROWS})\n\\set n random(1, 100)\nBEGIN;\n"
SCRIPTS = {      # how often of ten, and what the clients do
    "savepoints": (4, "UPDATE account SET balance = balance - :n WHERE id = :a; SAVEPOINT s; UPDATE stock SET pieces = pieces + 1 WHERE id = :b; ROLLBACK TO s; "
                      "SAVEPOINT t; INSERT INTO history (a, b, n) VALUES (:a, :b, :n); RELEASE t; UPDATE account SET balance = balance + :n WHERE id = :b; COMMIT;"),
    "deletes": (3, "INSERT INTO history (a, b, n) VALUES (:a, 0, :n); UPDATE stock SET pieces = pieces - :n WHERE id = :a; "
                   "DELETE FROM history WHERE id = (SELECT id FROM history WHERE a = :b ORDER BY id LIMIT 1); COMMIT;"),
    "two_phases": (2, "UPDATE stock SET pieces = pieces + :n WHERE id = :a; INSERT INTO history (a, b, n) VALUES (:a, 1, :n); PREPARE TRANSACTION 'p:client_id'; COMMIT PREPARED 'p:client_id';"),
    "many": (0, "SAVEPOINT s; INSERT INTO history (a, b, n) VALUES (:a, 3, :n); " * 70 + "COMMIT;"),
    "jobs": (1, "INSERT INTO job SELECT :client_id FROM generate_series(1, 2000); COMMIT; DELETE FROM job WHERE client = :client_id;"),      # autovacuum tries to cut off the empty end
    "undone": (1, "UPDATE stock SET pieces = 0 WHERE id = :a; INSERT INTO history (a, b, n) VALUES (:a, 2, 0); ROLLBACK;"),
    "long": (0, "SAVEPOINT s; INSERT INTO history (a, b, n) SELECT :a, 4, :n FROM generate_series(1, 20); RELEASE s; " * 100 + "\\sleep 700 ms\nCOMMIT;")}
TABLES = f"""CREATE EXTENSION table_sum;
    CREATE TABLE account (id int PRIMARY KEY, balance bigint); INSERT INTO account SELECT i, 1000 FROM generate_series(0, {ROWS}) i;      -- no client uses row 0
    CREATE TABLE stock (id int PRIMARY KEY, pieces int); INSERT INTO stock SELECT i, 100 FROM generate_series(1, {ROWS}) i;
    CREATE TABLE history (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, a int, b int, n int); CREATE INDEX ON history (a);
    CREATE TABLE job (client int);"""
FAULTS = {      # what --fault replaces in the tool
    "later": ("after = after or origin == node and number(lsn) > x", "after = False"),      # what arrived after the place in the log counts too
    "wait": ("lambda: mark()[3] >= x", "lambda: mark()"),      # the changes before that place are not waited for
    "ended": ("        if over & hidden:", "        hidden |= over\n        if False:"),      # commits that the log has already, but that still count as running, stay hidden
    "guard": ("        lines = head +", """        guard.ask("ROLLBACK")
        guard.ask("BEGIN ISOLATION LEVEL REPEATABLE READ")
        here = guard.one("SELECT pg_export_snapshot()")
        head = guard.ask(f"SELECT pg_read_file('pg_snapshots/{here}')")[:5]
        lines = head +""")}      # nothing keeps old rows on the new server until the snapshot is there

# Clients that wait for one of the tool's sessions, and how many sessions of the tool there are
WAITS = """SELECT count(*), clock_timestamp(), (SELECT count(*) FROM pg_stat_activity WHERE application_name = 'ingotsql-switch') FROM pg_stat_activity a WHERE wait_event_type = 'Lock'
    AND EXISTS (SELECT FROM pg_stat_activity b WHERE b.pid = ANY (pg_blocking_pids(a.pid)) AND b.application_name = 'ingotsql-switch')""".replace("\n", " ")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for o in ("--work", "--ours"):
        ap.add_argument(o, required=True)
    first = ap.add_mutually_exclusive_group(required=True)
    first.add_argument("--vanilla")
    first.add_argument("--old")
    ap.add_argument("--times", type=int, default=40)
    ap.add_argument("--clients", type=int, default=32)
    ap.add_argument("--many", action="store_true")
    ap.add_argument("--fault", choices=FAULTS)
    ap.add_argument("--tool", type=Path, default=TOOL)
    a = ap.parse_args()
    work, databases = Path(a.work), ["postgres", "other"] if a.old else ["postgres"]
    old, new = Place("old", a.old or a.vanilla, work, 5441), Place("new", a.ours, work, 5442)
    if a.fault:
        text, (right, mistake) = a.tool.read_text(), FAULTS[a.fault]
        if not a.old or text.count(right) != 1:
            sys.exit(f"--fault {a.fault} needs --old and a tool with this line: {right}")
        a.tool = work / "tool"
        a.tool.write_text(text.replace(right, mistake))
    old.create("max_connections = 200\nmax_prepared_transactions = 200\ncheckpoint_timeout = 30s\nautovacuum_naptime = 1s\n"
               + ("wal_level = logical\nlogical_decoding_work_mem = 64kB\nsynchronous_commit = local\nmax_wal_size = 400MB\n" if a.old else "max_wal_size = 4GB\nlog_recovery_conflict_waits = on\n"))
    old.start()
    source = old.at
    if a.old:
        old.sql("CREATE DATABASE other; ALTER DATABASE other SET synchronous_commit = off; CREATE ROLE reader LOGIN REPLICATION")
        source = old.at.replace("user=postgres", "user=reader")
    for d in databases:
        old.sql(TABLES + ("ALTER TABLE job REPLICA IDENTITY FULL; GRANT SELECT ON ALL TABLES IN SCHEMA public TO reader" if a.old else ""), d)

    def tool(*arguments):
        return subprocess.run([sys.executable, "-I", a.tool, "--bin", a.ours, *map(str, arguments)], capture_output=True, text=True, env=old.env)

    def compare():
        "What compare said when it did not say equal."
        begin, x = time.time(), tool("compare", source, new.at)
        spans.append((begin, time.time()))
        return "" if not x.returncode and x.stdout.startswith(f"Equal: {4 * len(databases)} tables") else (x.stdout + x.stderr)[:400] or "nothing"

    def background(server, *commands):
        return subprocess.Popen([server.bin / "psql", "-XAtq", server.at, *(y for x in commands for y in ("-c", x))], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=server.env)

    def load(database, clients, often):
        "Clients, whose pgbench writes down when each transaction was over."
        names, log = [x for x, n in often.items() if n], f"over-{database}-{clients}"
        for x in names:
            (work / f"{database}-{x}.sql").write_text(PICK + SCRIPTS[x][1].replace("; ", ";\n").replace("'p:", f"'{database}:") + "\n")
        return database, log, str(names.index("undone")) if "undone" in names else "", subprocess.Popen(
            [old.bin / "pgbench", "-n", "-h", old.socket, "-p", str(old.port), "-U", "postgres", "-c", str(clients), "-j", str(min(clients, 4)), "-T", "100000", "-l", f"--log-prefix={work / log}",
             *(y for x in names for y in ("-f", f"{work / database}-{x}.sql@{often[x]}")), database], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=old.env)
    joined = tool("join", old.at, new.data, "--port", new.port, "--socket", new.socket)
    if joined.returncode:
        sys.exit(joined.stdout + joined.stderr)
    often = {x: n + (a.many and x == "many") for x, (n, _) in SCRIPTS.items() if not (a.old and x == "jobs")}      # job has no key: the new server would read all of it for every deleted row
    loads = [load("postgres", a.clients, often)] + ([load("other", 4, often), load("postgres", 1, {"long": 1})] if a.old else [])
    time.sleep(1)
    watcher = subprocess.Popen([old.bin / "psql", "-XAtq", old.at], stdin=subprocess.PIPE, stdout=open(work / "looks.txt", "w"), text=True, env=old.env)
    print(f"{WAITS} \\watch 0.005", file=watcher.stdin, flush=True)
    wrong, spans, held, waited, more, start = [], [], 0, 0, {}, time.monotonic()
    for i in range(a.times):
        lock = a.old and i % 3 == 2 and background(new, "BEGIN; LOCK TABLE stock IN SHARE MODE; SELECT pg_sleep(3); ROLLBACK")
        if lock:
            time.sleep(0.2)
        said = compare()
        wrong += [said] if said else []
        if lock:
            held, waited = held + 1, waited + (lock.poll() is not None)
            lock.wait()
    seconds = time.monotonic() - start
    if a.old:
        more = {"held_up_by_a_lock": held, "waited_until_the_lock_was_gone": waited}
    if a.old and not a.fault:
        old.sql("ALTER SYSTEM SET synchronous_standby_names = 'nobody'; SELECT pg_reload_conf()")
        time.sleep(0.5)
        client = background(old, "SET synchronous_commit = on", "INSERT INTO history (a, b, n) VALUES (7, 7, 7)")      # the new server gets this row, but here its commit is not over
        time.sleep(0.5)
        hangs = "FROM pg_stat_activity WHERE wait_event = 'SyncRep'"
        more["commit_that_hung"] = {"hung": old.sql(f"SELECT count(*) {hangs}") == "1"}
        threading.Timer(2, old.sql, [f"SELECT pg_cancel_backend(pid) {hangs}"]).start()
        more["commit_that_hung"].update(equal=not compare(), compare_waited_for_it=client.poll() is not None)
        client.wait()
        old.sql("ALTER SYSTEM RESET synchronous_standby_names; SELECT pg_reload_conf()")
        change = "SET default_transaction_read_only = off; SET session_replication_role = replica; UPDATE account SET balance = balance {} 1 WHERE id = 0"
        new.sql(change.format("+"))
        said = compare()
        new.sql(change.format("-"))
        more["one_changed_row"] = {"found": said.startswith("DIFFERENT") and {x.split(" in ")[-1] for x in said.splitlines()[1:]} == {"public.account"}, "said": said.splitlines(),
                                   "equal_when_it_was_changed_back": not compare()}
    alive, busy = all(x.poll() is None for *_, x in loads), spans[:]
    planted = old.sql("SET application_name = 'ingotsql-switch'; SELECT clock_timestamp(); BEGIN; LOCK TABLE account IN SHARE MODE; SELECT pg_sleep(0.1); ROLLBACK").split("\n")[0]      # does the watcher see a wait?
    watcher.send_signal(signal.SIGINT)
    watcher.communicate()
    looks = [x.split("|") for x in (work / "looks.txt").read_text().splitlines() if x.count("|") == 2]
    seen, there = [n != "0" for n, at, _ in looks if at < planted], sum(x != "0" for _, at, x in looks if at < planted)
    errors, over = [], {d: [] for d in databases}      # over: when clients heard that a transaction is committed
    for d, log, undone, x in loads:
        if x.poll() is None:
            x.send_signal(signal.SIGTERM)
        errors += [y for y in x.communicate()[1].splitlines() if "aborted" in y]
        for line in (y for f in work.glob(f"{log}.*") for y in f.read_text().splitlines(True)):
            c = line.split()
            if line[-1] == "\n" and c[2] != "failed" and c[3] != undone:      # the last line is cut off, because pgbench was stopped
                over[d].append(int(c[4]) + int(c[5]) / 1e6)
    if a.old and not a.fault:
        time.sleep(0.5)
        for x in old.sql("SELECT database || ' ' || gid FROM pg_prepared_xacts").splitlines():      # of clients that were stopped between the two phases
            old.sql(f"ROLLBACK PREPARED '{x.split()[1]}'", x.split()[0])
        more["equal_after_the_clients_stopped"] = not compare()
        right = f"SELECT (SELECT count(*) = {ROWS + 1} AND sum(balance) = {(ROWS + 1) * 1000} FROM account) AND (SELECT count(*) = {ROWS} FROM stock)"
        more["balances_right_on_both"] = all(p.sql(right, d) == "t" for p in (old, new) for d in databases)
        more["transactions_sent_before_their_commit"] = int(old.sql("SELECT sum(stream_txns) FROM pg_stat_replication_slots"))
    if not a.old:
        more["queries_cancelled_on_the_new_server"] = int(new.sql("SELECT confl_snapshot + confl_lock + confl_bufferpin + confl_deadlock FROM pg_stat_database_conflicts WHERE datname = 'postgres'"))
    meanwhile = {d: [sum(begin < t < end for t in x) for begin, end in busy] for d, x in over.items()}
    if len(busy) > a.times:
        more["committed_during_the_three_comparisons_after_them"] = {d: x[a.times:] for d, x in meanwhile.items()}
    r = {"first_server": old.sql("SHOW server_version"), "comparisons": a.times, "equal": a.times - len(wrong), "looked_for_waiting_clients": len(seen), "saw_the_tool": there, "saw_waiting_clients": sum(seen),
         "saw_the_planted_wait": any(n != "0" for n, at, _ in looks if at >= planted), "seconds": round(seconds, 1), "clients": a.clients + 5 * bool(a.old),
         "transactions_committed": sum(map(len, over.values())), "clients_with_an_error": len(errors), **more,
         "seconds_of_each_comparison": [round(end - begin, 2) for begin, end in busy[:a.times]], "committed_during_each_comparison": {d: x[:a.times] for d, x in meanwhile.items()}, "wrong": wrong}
    good = lambda x: all(map(good, x.values())) if isinstance(x, dict) else x is not False
    r["passed"] = bool(alive and not errors and not wrong and there and not any(seen) and r["saw_the_planted_wait"] and all(min(x) for x in meanwhile.values()) and held == waited and good(more))
    text = re.sub(r"\[[\d.,\s]+\]", lambda x: " ".join(x[0].split()), json.dumps(r, indent=1))      # numbers on one line
    (work / "moment.json").write_text(text + "\n")
    print(text, "\n".join(errors[:5]), f"The mistake was noticed in {len(wrong)} of {a.times} comparisons" if a.fault else "PASS" if r["passed"] else "FAIL", sep="\n")
    sys.exit(not wrong if a.fault else not r["passed"])


if __name__ == "__main__":
    main()
