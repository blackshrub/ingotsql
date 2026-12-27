#!/usr/bin/python3
"""Kills servers again and again in the middle of transactions and DDL, while nothing damages their files.

Every report of damage is then a false alarm. The test fails on a false alarm, on a confirmed transaction that is gone,
on money that appears or vanishes and on a standby that differs from its primary. At the end it zeroes pages, to prove
that the map still catches damage after all those crashes, and lets the standby heal them.
"""
import argparse, json, os, random, re, signal, struct, subprocess, sys, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run

CONF = """
shared_buffers = 4MB
max_wal_size = 64MB
min_wal_size = 32MB
checkpoint_timeout = 30s
bgwriter_delay = 10ms
autovacuum_naptime = 1s
allow_in_place_tablespaces = on
max_standby_streaming_delay = 200ms
max_standby_archive_delay = 200ms
shared_preload_libraries = 'pg_selfheal'
pg_selfheal.source = '{peer}'
"""
SETUP = """
CREATE EXTENSION pg_selfheal; CREATE EXTENSION pg_prewarm; CREATE EXTENSION amcheck;
CREATE TABLESPACE other LOCATION '';
CREATE TABLE account (id int PRIMARY KEY, balance bigint NOT NULL DEFAULT 0, pad text DEFAULT repeat('p', 100));
INSERT INTO account SELECT generate_series(1, 20000);
CREATE TABLE journal (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, run int, a int, b int, amount bigint);
"""
LEDGER = r"""
\set a random(1, 19000)
\set b :a + random(1, 1000)
\set amount random(1, 1000)
BEGIN;
UPDATE account SET balance = balance + CASE id WHEN :a THEN -:amount ELSE :amount END WHERE id IN (:a, :b);
INSERT INTO journal (run, a, b, amount) VALUES (:run, :a, :b, :amount);
COMMIT;
"""
CHURN = """
DROP TABLE IF EXISTS c_:client_id;
CREATE TABLE c_:client_id (id int, pad text);
INSERT INTO c_:client_id SELECT g, repeat('x', 200) FROM generate_series(1, 2000) g;
CREATE INDEX ON c_:client_id (id);
DELETE FROM c_:client_id WHERE id % 3 = 0 OR id > 500;
VACUUM c_:client_id;
INSERT INTO c_:client_id SELECT g, repeat('y', 300) FROM generate_series(1, 2000) g;
ALTER TABLE c_:client_id SET TABLESPACE other;
VACUUM FULL c_:client_id;
ALTER TABLE c_:client_id SET TABLESPACE pg_default;
REINDEX TABLE CONCURRENTLY c_:client_id;
TRUNCATE c_:client_id;
INSERT INTO c_:client_id SELECT g, repeat('z', 100) FROM generate_series(1, 1000) g;
"""
DATABASE = """
DROP DATABASE IF EXISTS d;
CREATE DATABASE d STRATEGY wal_log;
ALTER DATABASE d SET TABLESPACE other;
DROP DATABASE d;
CREATE DATABASE d STRATEGY file_copy;
"""
READ_ALL = """SELECT sum(pg_prewarm(c.oid, 'buffer', f)) FROM pg_class c, unnest('{main,vm}'::text[]) f
WHERE c.relkind IN ('r', 'i', 't', 'm', 'S') AND c.relpersistence = 'p' AND pg_relation_size(c.oid, f) > 0"""
CONTENT = """SELECT (SELECT sum(hashtextextended(t::text, 0)) FROM account t), (SELECT sum(hashtextextended(t::text, 0)) FROM journal t),
(SELECT count(*) FROM journal), (SELECT sum(balance) FROM account)"""
ALARM = re.compile(r"not the version|page verification failed|invalid page|could not repair|repaired block|integrity map|PANIC")
NEW_MAP = "starting a new integrity map"  # right once for the standby, because it starts as a copy


def pids(server):
    found = []
    for p in Path("/proc").iterdir():
        try:
            if p.name.isdigit() and os.readlink(p / "cwd") == str(server.data):
                found.append(int(p.name))
        except OSError:
            pass
    return found


def slay(server):
    """Kills all processes of the server at once, until none is left."""
    while found := pids(server):
        for pid in found:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        time.sleep(0.01)
    server.proc.wait(10)
    # A server killed between creating this file and writing it does not start again. PostgreSQL leaves that to its owner.
    lock = server.data / "postmaster.pid"
    if lock.exists() and not lock.stat().st_size:
        lock.unlink()


def map_id(server):
    """The map's id is in pg_control, behind the 312 bytes of PostgreSQL. A server without our patches writes zeroes there."""
    magic, _, number = struct.unpack("<IIQ", (server.data / "global/pg_control").read_bytes()[312:328])
    return number if magic >> 8 == 0x494E47 else None


def alarms(e):
    found = [line[:300] for name in ("primary", "standby") for line in (e.dir / f"{name}.log").read_text(errors="replace").splitlines()
             if ALARM.search(line)]
    first = next((i for i, line in enumerate(found) if NEW_MAP in line), None)
    return found if first is None else found[:first] + found[first + 1:]


def pair(n, a):
    rnd, name = random.Random(a.seed + n), f"pair{n}"
    e = run.Engine(name, a.engine, argparse.Namespace(client=a.client, work=a.work, conf=[f"{name}={CONF}" + ("fsync = off\n" if n else "")], sql=[], env=[]))
    p, s = run.Server(e, "primary", 5501), run.Server(e, "standby", 5502)
    # A killed process loses nothing the kernel already has, so fsync changes only the timing. One pair keeps it on.
    r = {"fsync": n == 0, "rounds": 0, "kills": Counter(), "confirmed": 0, "lost": 0, "problems": [], "pages_read": 0}

    def read_all(server):
        for _ in range(40):  # replay may cancel a query on the standby, that is normal
            pages = server.sql(READ_ALL, check=False)
            if pages is not None or "conflict with recovery" not in server.err:
                break
        if pages is None:
            r["problems"].append(f"reading everything on {server.data.name}: {server.err[-300:]}")
        r["pages_read"] += int(pages or 0)

    def caught_up():
        lsn, end = p.sql("SELECT pg_current_wal_flush_lsn()"), time.time() + 30
        while s.sql(f"SELECT pg_last_wal_replay_lsn() >= '{lsn}'") != "t":
            if time.time() > end:
                raise RuntimeError("the standby does not catch up")
            time.sleep(0.05)

    try:
        for file, text in (("ledger", LEDGER), ("churn", CHURN), ("database", DATABASE)):
            (e.dir / f"{file}.sql").write_text(text)
        e.cmd(e.bin / "initdb", "-D", p.data, "-U", "postgres", "-A", "trust", "-E", "UTF8", "--locale=C", "--no-sync")
        p.configure()
        p.start()
        p.sql(SETUP)
        e.cmd(e.bin / "pg_basebackup", "-h", e.dir / "s", "-p", "5501", "-U", "postgres", "-D", s.data, "-R", "-C", "-S", "standby", "-c", "fast", "--no-sync")
        s.configure()
        s.start()
        ids = map_id(p), map_id(s)
        end = time.time() + a.seconds
        while time.time() < end:
            r["rounds"] += 1
            nr = r["rounds"]
            bench = [e.client / "pgbench", "-n", "-h", e.dir / "s", "-p", "5501", "-U", "postgres", "-T", "60", "--continue-on-error", "-D", f"run={nr}"]
            jobs = [subprocess.Popen(bench + more + ["postgres"], cwd=e.dir, env=e.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for more in (
                ["-c", "5", "-j", "5", "-f", "ledger.sql@20", "-f", "churn.sql@1", "-l", "--log-prefix", f"ack{nr}"], ["-c", "1", "-f", "database.sql"])]
            time.sleep(rnd.uniform(0.2, 1.4))
            what = rnd.choice(["primary", "primary, then standby", "standby, then primary", "one process of the primary", "primary, twice during recovery"])
            r["kills"][what] += 1
            if what.startswith("standby"):
                slay(s)
                time.sleep(rnd.uniform(0, 0.3))
            if what.startswith("one"):
                os.kill(rnd.choice([x for x in pids(p) if x != p.proc.pid]), signal.SIGKILL)
            else:
                slay(p)
            if what.endswith("then standby"):
                slay(s)
            for j in jobs:
                j.wait(30)
            if "twice" in what:
                for _ in range(2):
                    p.launch()
                    time.sleep(rnd.uniform(0.02, 0.25))
                    slay(p)
            p.start() if p.proc.poll() is not None else p.wait_ready()
            if s.proc.poll() is not None:
                s.start()
            confirmed = 0
            for log in e.dir.glob(f"ack{nr}.*"):
                confirmed += sum(1 for line in log.read_text().splitlines() if line.split()[3] == "0" and line.split()[2] != "failed")
                log.unlink()
            there, total = map(int, p.sql(f"SELECT (SELECT count(*) FROM journal WHERE run = {nr}), (SELECT sum(balance) FROM account)").split("|"))
            r["confirmed"] += confirmed
            r["lost"] += max(0, confirmed - there)
            if total:
                r["problems"].append(f"round {nr}: the balances add up to {total}")
            if nr % 3 == 0:
                read_all(p)
                read_all(s)
        caught_up()
        for server in (p, s):
            server.stop()
        for server in (p, s):
            server.start()
            read_all(server)
            server.sql("SELECT count(*) FROM (SELECT bt_index_check(indexrelid, true) FROM pg_index WHERE indrelid IN ('account'::regclass, 'journal'::regclass)) x")
        content = p.sql(CONTENT)
        r["standby_same"] = content == s.sql(CONTENT)
        r["map_kept"] = ids == (map_id(p), map_id(s))
        r["false_alarms"] = alarms(e)

        # Now real damage, to see that the map still works.
        files = {t: p.data / p.sql(f"SELECT pg_relation_filepath('{t}')") for t in ("account", "journal", "account_pkey")}
        caught_up()
        p.stop()
        s.stop()
        used = [(t, b) for t, f in files.items() for b in range(1, f.stat().st_size // 8192) if any(f.read_bytes()[b * 8192:b * 8192 + 24])]
        hit = rnd.sample(used, 100)
        for t, b in hit:
            with open(files[t], "r+b") as f:
                f.seek(b * 8192)
                f.write(bytes(8192))
        p.start()
        read = lambda: sum(p.sql(f"SELECT pg_prewarm('{t}', 'buffer', 'main', {b}, {b})", check=False) is not None for t, b in hit)
        r["zeroed"], r["zeroed_served_alone"] = len(hit), read()
        s.start()
        r["zeroed_healed_with_standby"], r["content_back"] = read(), p.sql(CONTENT) == content
    except Exception as x:
        r["problems"].append(f"{type(x).__name__}: {x}")
        r.setdefault("false_alarms", alarms(e))
    finally:
        for server in (p, s):
            if server.proc:
                slay(server)
    r["passed"] = (not r["problems"] and not r["false_alarms"] and not r["lost"] and r["standby_same"] and r["map_kept"]
                   and r["zeroed_served_alone"] == 0 and r["zeroed_healed_with_standby"] == r["zeroed"] and r["content_back"])
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--engine", required=True, help="bin directory of the build to test")
    ap.add_argument("--client", required=True, help="bin directory with psql and pgbench")
    ap.add_argument("--pairs", type=int, default=6)
    ap.add_argument("--seconds", type=int, default=40)
    ap.add_argument("--seed", type=int, default=20261226)
    a = ap.parse_args()
    with ThreadPoolExecutor(a.pairs) as pool:
        results = list(pool.map(lambda n: pair(n, a), range(a.pairs)))
    (Path(a.work) / "crash.json").write_text(json.dumps({"seed": a.seed, "seconds": a.seconds, "pairs": results}, indent=1))
    for r in results:
        print({**r, "kills": dict(r["kills"]), "false_alarms": (len(r["false_alarms"]), r["false_alarms"][:6]), "problems": r["problems"][:3]})
    print("crashes", sum(sum(r["kills"].values()) for r in results), "confirmed", sum(r["confirmed"] for r in results), "lost", sum(r["lost"] for r in results),
          "false alarms", sum(len(r["false_alarms"]) for r in results), "PASS" if all(r["passed"] for r in results) else "FAIL")
    sys.exit(0 if all(r["passed"] for r in results) else 1)


if __name__ == "__main__":
    main()
