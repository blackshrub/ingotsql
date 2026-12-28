#!/usr/bin/env python3
"""Puts five obstacles in the way of ingotsql-switch compare, with an old server of version 15 to 18, while clients write all the time.

  obstacles.py --work DIR --old BIN --ours BIN

1. The role of compare has no REPLICATION.
2. The new server has a second subscription, to a third server whose log positions are far ahead of those of the old one.
3. A table is still being copied.
4. The old server has no free replication slot.
5. A prepared transaction on the old server stays open.
In case 2 compare has to say equal 5 times out of 5, and a copy of the tool that takes positions of the third server for those of the old one has to be noticed.
In the others it has to stop and say why. Both servers have to be as they were after each comparison, and when the obstacle is gone compare has to say equal.
Both builds need the extension table_sum. Run it through ../damage/sandbox.sh.
"""
import argparse, json, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from older import OWN, TOOL, Place, check, results

FAR = "CREATE TABLE far (id int PRIMARY KEY, n int); INSERT INTO far SELECT i, i FROM generate_series(1, 100) i;"
LATE = "CREATE TABLE late (id int PRIMARY KEY, n int);"
TABLES = f"""CREATE EXTENSION table_sum; {FAR}
    CREATE TABLE account (id int PRIMARY KEY, balance bigint); INSERT INTO account SELECT i, 1000 FROM generate_series(1, 10000) i;
    CREATE TABLE history (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, a int);
    CREATE ROLE reader LOGIN; GRANT SELECT ON ALL TABLES IN SCHEMA public TO reader"""
WRITE = "\\set a random(1, 10000)\nBEGIN;\nUPDATE account SET balance = balance + 1 WHERE id = :a;\nINSERT INTO history (a) VALUES (:a);\nCOMMIT;\n"
RIGHT, MISTAKE = "origin == node and", "origin and"      # what the tool has, and what its copy in case 2 has instead
OPEN = "SET default_transaction_read_only = off; "      # until take-over the new server is read-only
LOCK = "SELECT count(*) = 1 FROM pg_locks WHERE relation = 'late'::regclass AND mode = '{}' AND {}"
SESSIONS = "SELECT count(*) FROM pg_stat_activity WHERE application_name = 'ingotsql-switch'"
STATE = f"""{OWN}, ({SESSIONS}), (SELECT string_agg(x, ' ' ORDER BY x COLLATE "C") FROM (SELECT slot_name FROM pg_replication_slots UNION ALL SELECT pubname FROM pg_publication
    UNION ALL SELECT subname FROM pg_subscription UNION ALL SELECT extname FROM pg_extension UNION ALL SELECT rolname FROM pg_roles UNION ALL SELECT gid FROM pg_prepared_xacts) y (x))"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--old", required=True, help="folder with the programs of version 15 to 18")
    ap.add_argument("--ours", required=True, help="folder with the programs of IngotSQL")
    a = ap.parse_args()
    start, old, new, third = time.monotonic(), Place("old", a.old, a.work, 5441), Place("new", a.ours, a.work, 5442), Place("third", a.old, a.work, 5443)
    versions, loads, said = [x.do("postgres", "--version") for x in (old, new)], [], []
    print(" -> ".join(versions), flush=True)

    def tool(*arguments, program=TOOL):
        return subprocess.run([sys.executable, "-I", program, "--bin", a.ours, *map(str, arguments)], capture_output=True, text=True, env=old.env)

    def load(server, name, script, clients, rate):
        "Clients that run this script until the end of the test."
        (a.work / name).write_text(script)
        loads.append(subprocess.Popen([server.bin / "pgbench", "-n", "-h", server.socket, "-p", str(server.port), "-U", "postgres", "-c", str(clients), "-R", str(rate), "-T", "100000", "-f", a.work / name, "postgres"],
                                      stdout=subprocess.DEVNULL, stderr=(a.work / f"{name}.log").open("w"), env=server.env))

    def until(server, question):
        "An obstacle has to be there before compare starts, and gone before the next one."
        end = time.monotonic() + 30
        while server.sql(question) != "t":
            if time.monotonic() > end:
                raise RuntimeError(f"not true within 30 seconds on the server {server.dir.name}: {question}")
            time.sleep(0.05)

    def compare(case, program=TOOL):
        committed = lambda: int(old.sql("SELECT max(id) FROM history"))
        before, begin = committed(), time.monotonic()
        x = tool("compare", old.at.replace("user=postgres", "user=reader"), new.at, program=program)
        seconds, text = time.monotonic() - begin, x.stdout + x.stderr
        said.append({"case": case, "exit": x.returncode, "seconds": round(seconds, 1), "committed_meanwhile": committed() - before, "said": text.replace(str(a.work), "WORK").splitlines()})
        return x.returncode, text, seconds

    def compares(case, says, after=0):
        "compare has to say this, and to leave both servers as they were."
        state = lambda: [x.sql(STATE) for x in (old, new)]
        before = state()
        code, text, seconds = compare(case)
        check(f"{case}: {says}" + f", after {after} seconds" * bool(after), says in text and (code == 0) == says.startswith("Equal") and seconds >= after, f"exit {code} after {seconds:.1f} s: {text}")
        end = time.monotonic() + 5      # a server notices a moment later that a session is gone
        while (now := state()) != before and time.monotonic() < end:
            time.sleep(0.05)
        check(f"{case}: nothing of compare is left, and slots, publications, subscriptions, extensions and roles are the same", now == before and all(x.startswith("0|0|0|0|") for x in now), f"before {before}, now {now}")

    try:
        old.create("wal_level = logical\nfsync = off\nmax_prepared_transactions = 5\nmax_wal_size = 400MB\n")
        old.sql(TABLES)
        joined = tool("join", old.at, new.data, "--port", new.port, "--socket", new.socket)
        if joined.returncode:
            raise RuntimeError(f"join: {joined.stdout}{joined.stderr}")
        load(old, "write.sql", WRITE, 4, 500)
        until(old, "SELECT count(*) > 100 FROM history")

        compares("a role without REPLICATION", "compare needs a replication connection to the first server")
        old.sql("ALTER ROLE reader REPLICATION")
        compares("the role has it now", "Equal: 3 tables")

        third.create("wal_level = logical\nfsync = off\nmax_wal_size = 400MB\n")
        third.do("pg_ctl", "stop", "-w", "-s", "-D", third.data)
        third.do("pg_resetwal", "-l", "0000000100000F0000000001", third.data)
        third.start()
        third.sql(FAR + "CREATE PUBLICATION far FOR TABLE far")
        new.sql(f"{OPEN}CREATE SUBSCRIPTION far CONNECTION '{third.at}' PUBLICATION far WITH (copy_data = false)")
        load(third, "far.sql", "UPDATE far SET n = n;\n", 1, 200)
        until(new, "SELECT count(*) = 1 FROM pg_replication_origin_status WHERE remote_lsn > 'F00/0'")
        for i in range(5):
            compares(f"a second subscription, {i + 1} of 5", "Equal: 3 tables")
        text, copy = TOOL.read_text(), a.work / "tool"
        if text.count(RIGHT) != 1:
            raise RuntimeError(f"the tool does not have this exactly once: {RIGHT}")
        copy.write_text(text.replace(RIGHT, MISTAKE))
        noticed = [x for x in (compare("a planted mistake", copy) for _ in range(5)) if x[0]]
        check(f"a planted mistake, positions of the third server count like those of the first: noticed {len(noticed)} times out of 5", bool(noticed))
        print("".join(f"      {x.splitlines()[0][:200]}\n" for _, x, _ in noticed), end="", flush=True)
        for x in (old, new):
            until(x, f"SELECT ({SESSIONS}) = 0")
        new.sql(f"{OPEN}DROP SUBSCRIPTION far")
        loads.pop().kill()
        third.stop()
        compares("the second subscription is gone", "Equal: 3 tables")

        new.sql(OPEN + LATE)      # here first: a change for a table that does not exist would stop the subscription
        place = old.sql(f"{LATE} GRANT SELECT ON late TO reader; ALTER PUBLICATION ingotsql_switch ADD TABLE late; INSERT INTO late SELECT i, i FROM generate_series(1, 10000) i; SELECT pg_current_wal_insert_lsn()")
        until(new, f"SELECT count(*) = 1 FROM pg_replication_origin_status WHERE remote_lsn > '{place}'")      # or the lock would hold up the other changes too
        holder = subprocess.Popen([new.bin / "psql", "-XAtq", new.at], stdin=subprocess.PIPE, text=True, env=new.env)
        print("BEGIN; LOCK TABLE late IN SHARE MODE;", file=holder.stdin, flush=True)
        until(new, LOCK.format("ShareLock", "granted"))
        new.sql(f"{OPEN}ALTER SUBSCRIPTION ingotsql_switch REFRESH PUBLICATION")
        until(new, LOCK.format("RowExclusiveLock", "NOT granted"))      # the copy waits for that session
        compares("a table that is still being copied", "1 tables in database postgres are still being copied, public.late")
        holder.communicate()
        until(new, "SELECT srsubstate = 'r' FROM pg_subscription_rel WHERE srrelid = 'late'::regclass")
        until(old, "SELECT count(*) = 1 FROM pg_replication_slots")      # the copy had a slot of its own
        compares("the table is copied", "Equal: 4 tables")

        old.sql("SELECT pg_create_physical_replication_slot('full_' || i) FROM generate_series(1, current_setting('max_replication_slots')::int - (SELECT count(*)::int FROM pg_replication_slots)) i")
        compares("no free slot", "the first server has no free replication slot for compare")
        old.sql("SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name LIKE 'full_%'")
        compares("slots are free again", "Equal: 4 tables")

        old.sql("BEGIN; INSERT INTO history (a) VALUES (0); PREPARE TRANSACTION 'left alone'")
        compares("a prepared transaction", "prepared transaction 'left alone' in database postgres", after=60)
        old.sql("ROLLBACK PREPARED 'left alone'")
        compares("the prepared transaction is gone", "Equal: 4 tables")
        idle, errors = [x["case"] for x in said if not x["committed_meanwhile"]], (a.work / "write.sql.log").read_text()
        check("the clients committed during each comparison, and none of them got an error", not idle and not errors and loads[0].poll() is None, f"{idle} {errors}")
    except RuntimeError as x:
        check("the test comes to its end", False, x)
    finally:
        for x in loads:
            x.kill()
        for x in (old, new, third):
            x.stop()
    (a.work / "obstacles.json").write_text(json.dumps({"servers": versions, "checks": len(results), "passed": sum(results), "comparisons": said}, indent=1) + "\n")
    print(f"{sum(results)} of {len(results)} checks in {time.monotonic() - start:.0f} s", "PASS" if all(results) else "FAIL", sep="\n")
    sys.exit(not all(results))


if __name__ == "__main__":
    main()
