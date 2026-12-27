#!/usr/bin/python3
"""Do both servers compute their numbers for the same moment? While clients change three tables in every transaction, with savepoints, rollbacks and
transactions in two phases, compare runs again and again. A transaction that only one side counts would make the numbers different.
Passed: every comparison says equal, no client had to wait for one, and no client got an error.
--many: some transactions have 70 savepoints. PostgreSQL's list of running transactions is not complete then, so compare locks the tables for a moment.

moment.py --work DIR --vanilla BINDIR --ours BINDIR [--times 40] [--clients 32] [--many]"""
import argparse, json, re, signal, subprocess, sys, time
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
    "undone": (1, "UPDATE stock SET pieces = 0 WHERE id = :a; INSERT INTO history (a, b, n) VALUES (:a, 2, 0); ROLLBACK;")}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for o in ("--work", "--vanilla", "--ours"):
        ap.add_argument(o, required=True)
    ap.add_argument("--times", type=int, default=40)
    ap.add_argument("--clients", type=int, default=32)
    ap.add_argument("--many", action="store_true")
    a = ap.parse_args()
    work = Path(a.work)
    old, new = Place("old", a.vanilla, work, 5441), Place("new", a.ours, work, 5442)
    old.create("max_connections = 200\nmax_prepared_transactions = 200\nmax_wal_size = 4GB\ncheckpoint_timeout = 30s\nautovacuum_naptime = 1s\n")
    old.start()
    old.sql(f"""CREATE EXTENSION table_sum;
        CREATE TABLE account (id int PRIMARY KEY, balance bigint); INSERT INTO account SELECT i, 1000 FROM generate_series(1, {ROWS}) i;
        CREATE TABLE stock (id int PRIMARY KEY, pieces int); INSERT INTO stock SELECT i, 100 FROM generate_series(1, {ROWS}) i;
        CREATE TABLE history (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, a int, b int, n int); CREATE INDEX ON history (a)""")

    def tool(*arguments):
        return subprocess.run([sys.executable, "-I", TOOL, "--bin", a.ours, *map(str, arguments)], capture_output=True, text=True, env=old.env)
    joined = tool("join", old.at, new.data, "--port", new.port, "--socket", new.socket)
    if joined.returncode:
        sys.exit(joined.stdout + joined.stderr)
    scripts = []
    for name, (weight, text) in SCRIPTS.items():
        (work / f"{name}.sql").write_text(PICK + text.replace("; ", ";\n") + "\n")
        scripts += ["-f", f"{work / name}.sql@{weight + (a.many and name == 'many')}"]
    load = subprocess.Popen([f"{a.vanilla}/pgbench", "-n", "-h", old.socket, "-p", str(old.port), "-U", "postgres", "-c", str(a.clients), "-j", "4", "-T", "100000", *scripts, "postgres"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=old.env)
    time.sleep(1)
    wrong, waited, start = [], 0, time.monotonic()
    for _ in range(a.times):
        x = tool("compare", old.at, new.at)
        waited += "Nobody had to wait" not in x.stdout
        if x.returncode or not x.stdout.startswith("Equal: 3 tables"):
            wrong.append((x.stdout + x.stderr)[:400])
    seconds, alive = time.monotonic() - start, load.poll() is None
    if alive:
        load.send_signal(signal.SIGTERM)
    errors = load.communicate()[1]
    done = int(old.sql("SELECT xact_commit FROM pg_stat_database WHERE datname = 'postgres'"))
    cancelled = int(new.sql("SELECT confl_snapshot + confl_lock + confl_bufferpin + confl_deadlock FROM pg_stat_database_conflicts WHERE datname = 'postgres'"))
    r = {"comparisons": a.times, "equal": a.times - len(wrong), "comparisons_with_waiting_clients": waited, "seconds": round(seconds, 1), "clients": a.clients,
         "transactions_committed": done, "clients_without_an_error": alive, "queries_cancelled_on_the_new_server": cancelled, "wrong": wrong}
    r["passed"] = alive and not wrong and (a.many or not waited)
    (work / "moment.json").write_text(json.dumps(r, indent=1) + "\n")
    print(json.dumps(r, indent=1), errors[-500:] if not alive else "", "PASS" if r["passed"] else "FAIL", sep="\n")
    sys.exit(not r["passed"])


if __name__ == "__main__":
    main()
