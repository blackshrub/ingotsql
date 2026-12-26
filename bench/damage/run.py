#!/usr/bin/env python3
"""Damage test: break table pages on disk, then ask the database for the rows on them.

There is one table for each kind of damage. The pages are damaged while the server is stopped. After a restart
the same questions are asked as before the damage, in the three ways a page can be reached:

  by_key       every row of the page through the primary key, the way an application reads an account
  total        the sum of all balances in the table, a sequential scan
  by_position  the rows of the page through a ctid range, the way maintenance tools read

An answer is correct, an error, wrong (different rows and no error, so nobody would notice) or a crash (the whole
server went down). There are three passes: alone (the standby is off, which shows what is detected), with_standby
(a healthy standby is running, which shows what is repaired) and alone_again (after a restart with the standby off,
which shows whether the repair was permanent). At the end pg_checksums reads every page of the stopped server.

Standard library only. Run it through sandbox.sh.
"""
import argparse
import json
import os
import platform
import random
import shutil
import signal
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

PAGE = 8192
KINDS = ["control", "bitflip", "torn", "misplaced_same_table", "misplaced_other_table", "zeroed", "lost_write"]
OUTCOMES = ["correct", "error", "wrong", "crash", "not_asked"]
CRASH_LIMIT = 3     # after this many crashes for one question the remaining pages are not asked
GONE = ("server closed the connection", "terminating connection", "recovery mode", "connection to server",
        "not yet accepting", "starting up", "timed out")

CONF = """
listen_addresses = ''
unix_socket_directories = '{sock}'
port = {port}
shared_buffers = 128MB
fsync = on
full_page_writes = on
wal_level = replica
max_wal_senders = 4
hot_standby = on
wal_retrieve_retry_interval = 200ms
max_wal_size = 4GB
checkpoint_timeout = 30min
autovacuum = off
enable_seqscan = on
"""

TABLE = """
CREATE TABLE acc_{t} (id bigint, ver int, balance bigint, body text) WITH (fillfactor = 45);
INSERT INTO acc_{t} SELECT g * 10 + {k}, 1, 1000 + {k} * 1000 + g % 977, repeat(md5((g * 10 + {k})::text), 4)
  FROM generate_series(1, {rows}) g;
ALTER TABLE acc_{t} ADD PRIMARY KEY (id);
"""
UPDATE = "UPDATE acc_{t} SET ver = 2, balance = balance + 250, body = repeat(md5(id::text || 'v2'), 4);"
SETTLE = "".join(f"SELECT count(*) FROM acc_{t};" for t in KINDS) + "CHECKPOINT;"
QUESTIONS = r"""
CREATE FUNCTION by_key(t text, ids bigint[]) RETURNS text LANGUAGE plpgsql AS $f$
DECLARE i bigint; b bigint; r text; total bigint := 0; seen text := '';
BEGIN
  FOREACH i IN ARRAY ids LOOP
    EXECUTE format($q$SELECT balance, id || ':' || ver || ':' || balance || ':' || body FROM %I WHERE id = $1$q$, t)
      INTO b, r USING i;
    total := total + coalesce(b, 0);
    seen := seen || i || '=' || coalesce(r, 'no row') || ';';
  END LOOP;
  RETURN 'ok|' || total || '|' || md5(seen);
EXCEPTION WHEN others THEN
  RETURN 'error|' || SQLSTATE || '|' || replace(SQLERRM, chr(10), ' ');
END $f$;
CREATE FUNCTION by_position(t text, p int) RETURNS text LANGUAGE plpgsql AS $f$
DECLARE r text;
BEGIN
  EXECUTE format($q$SELECT 'ok|' || coalesce(sum(balance), 0) || '|' || count(*) || '|' || coalesce(sum(id), 0)
    FROM %I WHERE ctid >= '(%s,0)' AND ctid < '(%s,0)'$q$, t, p, p + 1) INTO r;
  RETURN r;
EXCEPTION WHEN others THEN
  RETURN 'error|' || SQLSTATE || '|' || replace(SQLERRM, chr(10), ' ');
END $f$;
"""


class Engine:
    def __init__(self, name, bindir, a):
        self.name, self.bin, self.client = name, Path(bindir), Path(a.client)
        self.dir = Path(a.work) / name
        shutil.rmtree(self.dir, ignore_errors=True)
        (self.dir / "s").mkdir(parents=True)
        mine = lambda items: [i.split("=", 1)[1] for i in items if i.split("=", 1)[0] == name]
        self.conf, self.setup = "\n".join(mine(a.conf)) + "\n", "".join(f"{q};" for q in mine(a.sql))
        self.env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": str(self.dir), "TMPDIR": str(self.dir)}
        self.env.update(kv.split("=", 1) for kv in mine(a.env))

    def cmd(self, *args, timeout=60):
        r = subprocess.run(args, capture_output=True, text=True, env=self.env, timeout=timeout)
        if r.returncode:
            raise RuntimeError(f"{Path(args[0]).name}: {(r.stderr or r.stdout)[-800:]}")


class Server:
    def __init__(self, engine, name, port):
        self.e, self.data, self.port, self.proc, self.err = engine, engine.dir / name, port, None, ""

    def configure(self):
        with open(self.data / "postgresql.conf", "a") as f:
            peer = f"host={self.e.dir / 's'} port={5501 if self.port == 5502 else 5502} user=postgres dbname=postgres"
            f.write(CONF.format(sock=self.e.dir / "s", port=self.port) + self.e.conf.replace("{peer}", peer))

    def launch(self):
        with open(self.e.dir / f"{self.data.name}.log", "ab") as log:
            self.proc = subprocess.Popen([self.e.bin / "postgres", "-D", self.data], stdout=log, stderr=log, env=self.e.env)

    def start(self):
        self.launch()
        self.wait_ready()

    def wait_ready(self, limit=30):
        end = time.time() + limit
        while time.time() < end:
            if self.proc.poll() is not None:
                raise RuntimeError(f"{self.data.name} exited with code {self.proc.returncode}, see its log")
            if self.sql("SELECT 1", check=False, timeout=5) == "1":
                return
            time.sleep(0.05)
        raise RuntimeError(f"{self.data.name} did not accept connections within {limit} s")

    def stop(self):
        if self.proc is None or self.proc.poll() is not None:
            return
        self.proc.send_signal(signal.SIGINT)
        try:
            self.proc.wait(30)
        except subprocess.TimeoutExpired:
            self.proc.send_signal(signal.SIGQUIT)
            self.proc.wait(10)

    def sql(self, text, check=True, timeout=60):
        """Output of the statements, or None after a failure, with the reason in self.err."""
        try:
            r = subprocess.run(
                [self.e.client / "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-h", self.e.dir / "s", "-p", str(self.port),
                 "-U", "postgres", "-d", "postgres", "-f", "-"],
                input=text, capture_output=True, text=True, env=self.e.env, timeout=timeout)
            self.err = r.stderr.strip() if r.returncode else ""
        except subprocess.TimeoutExpired:
            self.err = f"timed out after {timeout} s"
        if self.err and check:
            raise RuntimeError(f"SQL failed: {self.err[-800:]}")
        return None if self.err else r.stdout.strip()

    def failure(self):
        return "crash" if any(g in self.err for g in GONE) else f"error|client|{self.err[-300:]}"

    def ask(self, statement, pages):
        out = self.sql(statement(pages), check=False)
        if out is not None:
            return {int(p): v for p, v in (line.split(" ", 1) for line in out.splitlines())}
        # The batch was lost, so ask page by page. One crash must not hide the other answers.
        self.wait_ready()
        got, crashes = {}, 0
        for p in pages:
            if crashes == CRASH_LIMIT:
                got[p] = "not_asked"
                continue
            out = self.sql(statement([p]), check=False, timeout=20)
            got[p] = out.split(" ", 1)[1] if out else self.failure()
            if got[p] == "crash":
                crashes += 1
                self.wait_ready()
        return got

    def interview(self, picked, rows_on, only=None):
        got = {}
        for t, pages in picked.items():
            by_key = lambda ps, t=t: (
                "SET enable_seqscan = off; SET enable_bitmapscan = off;" + f"SELECT p || ' ' || by_key('acc_{t}', ids) FROM (VALUES "
                + ",".join(f"({p}, ARRAY[{','.join(map(str, rows_on[t][p]))}]::bigint[])" for p in ps) + ") v(p, ids);")
            by_position = lambda ps, t=t: f"SELECT p || ' ' || by_position('acc_{t}', p) FROM unnest(ARRAY[{','.join(map(str, ps))}]) p;"
            got[t] = {"by_key": self.ask(by_key, pages)}
            if only:
                continue
            total = self.sql(f"SELECT 'ok|' || sum(balance) || '|' || count(*) FROM acc_{t};", check=False) or self.failure()
            if total == "crash":
                self.wait_ready()
            got[t]["total"] = {0: total}
            got[t]["by_position"] = self.ask(by_position, pages)
        return got


def page_of(data, block):
    return data[block * PAGE:(block + 1) * PAGE]


def broken(kind, block, new, old, other_table, rnd, healthy):
    page = bytearray(page_of(new, block))
    if kind == "bitflip":
        bit = rnd.randrange(PAGE * 8)
        page[bit // 8] ^= 1 << (bit % 8)
    elif kind == "torn":
        page[PAGE // 2:] = page_of(old, block)[PAGE // 2:]
    elif kind == "misplaced_same_table":
        page[:] = page_of(new, rnd.choice(healthy))
    elif kind == "misplaced_other_table":
        page[:] = page_of(other_table, block)
    elif kind == "zeroed":
        page[:] = bytes(PAGE)
    elif kind == "lost_write":
        page[:] = page_of(old, block)
    return bytes(page)


def judge(truth, got):
    out = {}
    for t, questions in got.items():
        out[t] = {}
        for q, answers in questions.items():
            counts, off, sample = dict.fromkeys(OUTCOMES, 0), 0, None
            for p, answer in answers.items():
                right = truth[t][q][p]
                if answer in ("crash", "not_asked"):
                    verdict = answer
                elif answer.startswith("error|"):
                    verdict, sample = "error", sample or answer
                else:
                    verdict = "correct" if answer == right else "wrong"
                counts[verdict] += 1
                if verdict == "wrong":
                    off += abs(int(answer.split("|")[1]) - int(right.split("|")[1]))
            out[t][q] = {**{o: n for o, n in counts.items() if n}, "balance_off_without_error": off, "first_error": sample}
    return out


def run_engine(name, bindir, a):
    t0, rnd, res = time.time(), random.Random(a.seed), {"engine": name, "timing_s": {}}
    mark = lambda label: res["timing_s"].update({label: round(time.time() - t0, 1)})
    try:
        e = Engine(name, bindir, a)
        p, s = Server(e, "primary", 5501), Server(e, "standby", 5502)
    except OSError as x:
        return {**res, "failed": str(x), "seconds": 0}
    try:
        e.cmd(e.bin / "initdb", "-D", p.data, "--no-locale", "--encoding", "UTF8", "-U", "postgres", "--data-checksums")
        p.configure()
        p.start()
        res["version"], res["data_checksums"] = p.sql("SELECT version()"), p.sql("SHOW data_checksums")
        p.sql("".join(TABLE.format(t=t, k=k, rows=a.rows) for k, t in enumerate(KINDS)) + QUESTIONS + e.setup + SETTLE)
        path = {t: p.data / p.sql(f"SELECT pg_relation_filepath('acc_{t}')") for t in KINDS}
        old = {t: f.read_bytes() for t, f in path.items()}
        p.sql("".join(UPDATE.format(t=t) for t in KINDS) + SETTLE)
        res["plan_by_key"] = p.sql("SET enable_seqscan = off; SET enable_bitmapscan = off;"
                                   "EXPLAIN (COSTS OFF) SELECT balance FROM acc_control WHERE id = 10")
        mark("loaded")

        try:
            e.cmd(e.client / "pg_basebackup", "-D", s.data, "-h", e.dir / "s", "-p", "5501", "-U", "postgres", "-R",
                  "-X", "stream", "-c", "fast")
            s.configure()
            s.start()
            res["standby"] = "running"
        except (RuntimeError, subprocess.TimeoutExpired) as x:
            res["standby"] = f"not available: {str(x)[-400:]}"

        rows_on = {t: {} for t in KINDS}
        for t in KINDS:
            for line in p.sql(f"SELECT id, ctid FROM acc_{t}").splitlines():
                row, tid = line.split("|")
                rows_on[t].setdefault(int(tid[1:].split(",")[0]), []).append(int(row))
        picked = {t: rnd.sample(range(min(len(old[t]) // PAGE, len(rows_on[t])) - 1), a.pages) for t in KINDS}
        truth = p.interview(picked, rows_on)
        if any(not v.startswith("ok|") for qs in truth.values() for q in qs.values() for v in q.values()):
            raise RuntimeError("a page was unreadable before any damage")
        p.stop()
        s.stop()
        mark("ready_to_damage")

        new = {t: f.read_bytes() for t, f in path.items()}
        for t in KINDS[1:]:
            healthy = [b for b in rows_on[t] if b not in set(picked[t])]
            with open(path[t], "r+b") as f:
                for b in picked[t]:
                    bad = broken(t, b, new[t], old[t], new["control"], rnd, healthy)
                    if bad == page_of(new[t], b):
                        raise RuntimeError(f"{t} did not change page {b}")
                    f.seek(b * PAGE)
                    f.write(bad)
                f.flush()
                os.fsync(f.fileno())

        def run(label, server=p, **kw):
            res[label] = judge(truth, server.interview(picked, rows_on, **kw))
            mark(label)

        p.start()
        run("alone")
        if res["standby"] == "running":
            s.start()
            run("standby_copy", s, only="by_key")
            run("with_standby")
        p.stop()
        s.stop()
        p.start()
        run("alone_again")
        p.stop()
        r = subprocess.run([e.client / "pg_checksums", "--check", "-D", p.data], capture_output=True, text=True, env=e.env)
        bad = [l.split(":")[1].strip() for l in r.stdout.splitlines() if l.startswith("Bad checksums")]
        res["pg_checksums_bad_pages"] = int(bad[0]) if bad else f"not available: {r.stderr.strip()[-200:]}"
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as x:
        res["failed"] = f"{type(x).__name__}: {str(x)[-1200:]}"
    finally:
        p.stop()
        s.stop()
        res["seconds"] = round(time.time() - t0, 1)
    return res


def table(results, run, question):
    lines = [f"| {question}, {run} | " + " | ".join(r["engine"] for r in results) + " |", "| --- |" + " --- |" * len(results)]
    for t in KINDS:
        cells = []
        for r in results:
            got = r.get(run, {}).get(t, {}).get(question, {})
            cells.append(", ".join(f"{got[o]} {o}" for o in OUTCOMES if got.get(o)) or "no result")
        lines.append(f"| {t} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", required=True, help="scratch directory, one subdirectory per engine is recreated in it")
    ap.add_argument("--client", required=True, help="bin directory with psql and pg_basebackup")
    ap.add_argument("--engine", action="append", required=True, metavar="NAME=BINDIR")
    ap.add_argument("--conf", action="append", default=[], metavar="NAME=SETTING")
    ap.add_argument("--env", action="append", default=[], metavar="NAME=VARIABLE=VALUE")
    ap.add_argument("--sql", action="append", default=[], metavar="NAME=STATEMENT", help="{peer} in --conf is the other server")
    ap.add_argument("--rows", type=int, default=20_000, help="rows in each of the seven tables")
    ap.add_argument("--pages", type=int, default=100, help="damaged pages for each kind of damage")
    ap.add_argument("--seed", type=int, default=20261226)
    a = ap.parse_args()

    engines = [x.split("=", 1) for x in a.engine]
    cpu = next((l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")), "unknown")
    report = {"test": "damage", "date": time.strftime("%Y-%m-%d"), "cpu": cpu, "kernel": ".".join(platform.release().split(".")[:2]),
              "rows_per_table": a.rows, "pages_per_kind": a.pages, "seed": a.seed, "results": []}
    order = [n for n, _ in engines]
    with ThreadPoolExecutor(len(engines)) as pool:
        for done in as_completed([pool.submit(run_engine, n, b, a) for n, b in engines]):
            report["results"] = sorted(report["results"] + [done.result()], key=lambda r: order.index(r["engine"]))
            (Path(a.work) / "damage.json").write_text(json.dumps(report, indent=1) + "\n")

    results = report["results"]
    for run, question in (("alone", "by_key"), ("with_standby", "by_key"), ("alone_again", "by_key"), ("alone", "total"),
                          ("with_standby", "total"), ("alone", "by_position"), ("with_standby", "by_position")):
        print(table(results, run, question), end="\n\n")
    for r in results:
        print(f"{r['engine']}: {r.get('version', '')[:60]} | checksums {r.get('data_checksums')} | standby "
              f"{r.get('standby', '-')[:200]} | {r.get('plan_by_key')!r} | {r['timing_s']} | {r['seconds']} s | bad pages by pg_checksums {r.get('pg_checksums_bad_pages')}")
        if "failed" in r:
            print("  FAILED:", r["failed"])
        for t, qs in r.get("alone", {}).items():
            for q, k in qs.items():
                if k["first_error"] or k["balance_off_without_error"]:
                    print(f"  {t} {q}: balance off without error {k['balance_off_without_error']}; {str(k['first_error'])[:150]}")


if __name__ == "__main__":
    main()
