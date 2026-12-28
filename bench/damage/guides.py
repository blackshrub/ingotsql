"""Does on a plain PostgreSQL 19.0 what the guides of the website say about a damaged database, and prints every answer.

    sandbox.sh guides.py EMPTY_FOLDER --vanilla PROGRAMS_OF_POSTGRESQL_19 --older PROGRAMS_OF_POSTGRESQL_17 [--guides site/src/guides]

Needs 2 GB. IngotSQL is not used here. With --guides, a command, an answer or a row of the table in a guide that is not
from this test is a failure."""
import argparse, glob, os, re, shutil, subprocess, sys, time
p = argparse.ArgumentParser()
for name in "work", "vanilla", "older": p.add_argument("--" + name, required=True)
p.add_argument("--guides")
a = p.parse_args()
W, B, OLD, SIZE = a.work, a.vanilla, a.older, 8192
MAIN = "/var/lib/postgresql/19/main"       # how the guides call the folder of the data
COPY, PAGES = "/mnt/other-disk/damaged", "/mnt/other-disk/pages"   # the copy, and pages out of the WAL
HERE_COPY = "/var/lib/postgresql/19/copy"   # the copy as a server
EXPORT = "export PGDATABASE=shop"           # every program in the shell goes to the database that this line names
failed, done, heard = [], set(), set()
def env(programs): return {"LC_ALL": "C", "PATH": f"{programs}:/usr/bin:/bin", "HOME": W, "PGUSER": "postgres", "LD_LIBRARY_PATH": f"{programs}/../lib:{programs}/../lib/x86_64-linux-gnu"}
def norm(text): return re.sub(r"\s+", " ", text.replace("\\\n", " ")).strip()
def check(what, good, detail=""):
    print("pass" if good else "FAIL", what, detail, flush=True)
    if not good: failed.append(what)
def run(*cmd, programs=B, ok=(0,), **more):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env(programs), cwd=W, **more)
    if ok and r.returncode not in ok: sys.exit(f"{cmd}: {r.returncode}\n{r.stdout[-2500:]}")
    return r
def show(prompt, text, answer, most):
    lines = answer.rstrip().splitlines(); heard.update(map(norm, lines))
    print(f"{prompt} {text.strip()}\n" + "\n".join("    " + line for line in lines[:most]) + (f"\n    ({len(lines) - most} more lines)" if len(lines) > most else ""), flush=True)
def sh(text, most=14, programs=B, at=None, db="postgres", **names):
    """A command as the guide has it. The names of machines and folders become those of this test."""
    real = text.replace(MAIN, at.d) if at else text
    for name, value in {MAIN: f"{W}/p", "-h primary": f"-h {W}/at-p", "-h standby": f"-h {W}/at-s", "-h backup": f"-h {W}/at-k", COPY: f"{W}/copy", PAGES: f"{W}/pages", HERE_COPY: f"{W}/c", "pg_dumpall -f": f"pg_dumpall -h {W}/at-p -f", "pg_amcheck --": f"pg_amcheck -h {W}/at-p --", "pg_basebackup --": f"pg_basebackup -h {W}/at-p --", "initdb -D": "initdb -U postgres --no-locale -E UTF8 -D", **names}.items(): real = real.replace(name, value)
    r = run("/bin/bash", "-c", f"{EXPORT.replace('shop', db)}\n{real}", programs=programs, ok=None)
    for name, value in names.items(): r.stdout = r.stdout.replace(value, name)
    done.add(norm(text)); show("$", text, r.stdout.replace(f"{W}/p", MAIN), most)
    return r
class Server:
    def __init__(self, name): self.d, self.at = f"{W}/{name}", f"{W}/at-{name}"; os.makedirs(self.at, exist_ok=True)
    def start(self): run(B + "/pg_ctl", "-D", self.d, "-w", "-t", "120", "-l", self.d + ".log", "-o", f"-k {self.at} -c listen_addresses=", "start")
    def stop(self): run(B + "/pg_ctl", "-D", self.d, "-w", "-t", "120", "-m", "fast", "stop")
    def again(self): self.stop(); self.start()
    def sql(self, text, most=14, db="postgres"):          # as the guide has it, and shown
        r = run(B + "/psql", "-X", "-q", "-h", self.at, "-d", db, "-f", "-", ok=None, input=text)
        r.stdout = re.sub(r"(?m)^psql:<stdin>:\d+: ", "", r.stdout)
        done.add(norm(re.sub(r"(?<=relation\(1663, )\d+", "16384", text))); show("=>", text, r.stdout, most)
        return r.stdout
    def get(self, text, db="postgres"):    # for the test itself
        return run(B + "/psql", "-XAtq", "-h", self.at, "-d", db, "-c", text, ok=None).stdout.strip()
    def file(self, relation): return f"{self.d}/" + self.get(f"SELECT pg_relation_filepath('{relation}')")
def page(path, block):
    with open(path, "rb") as f: f.seek(block * SIZE); return f.read(SIZE)
def put(path, block, content):
    assert len(content) == SIZE
    with open(path, "r+b") as f: f.seek(block * SIZE); f.write(content)
def flip(content, at): return content[:at] + bytes([content[at] ^ 1]) + content[at + 1:]
def fresh(name, of):
    shutil.rmtree(f"{W}/{name}", ignore_errors=True); run("/bin/cp", "-a", f"{W}/{of}", f"{W}/{name}")
def title(text): print(f"\n== {text}", flush=True)

P, S, K, C = Server("p"), Server("s"), Server("k"), Server("c")      # the primary, its standby, a server from the backup, and the copy as a server
title(run(B + "/postgres", "--version").stdout.strip())
run(B + "/initdb", "-D", P.d, "-U", "postgres", "--no-locale", "-E", "UTF8", "-N")
with open(P.d + "/postgresql.conf", "a") as f: f.write("shared_buffers = 64MB\nfsync = off\nautovacuum = off\nmax_wal_size = 4GB\nwal_keep_size = 2GB\nwal_level = logical\n")
P.start()
P.get("CREATE TABLE accounts (id int PRIMARY KEY, owner text NOT NULL, balance int NOT NULL) WITH (fillfactor = 90)")
P.get("INSERT INTO accounts SELECT 2 * i, 'customer ' || 2 * i, 1000 FROM generate_series(1, 100000) i")
P.get("CREATE TABLE other (id int PRIMARY KEY, owner text NOT NULL, balance int NOT NULL) WITH (fillfactor = 90)")
P.get("INSERT INTO other SELECT 1000000 + 2 * i, 'supplier ' || 2 * i, 5 FROM generate_series(1, 100000) i")
P.get("CREATE DATABASE long"); P.get("CREATE TABLE accounts (id int PRIMARY KEY, body text NOT NULL)", "long")
P.get("INSERT INTO accounts SELECT i, (SELECT string_agg(md5(i * 1000 + k || ''), '') FROM generate_series(1, 200) k) FROM generate_series(1, 300) i", "long"); P.get("VACUUM (FREEZE, ANALYZE)", "long")
P.get("CREATE DATABASE wide")
P.get("CREATE TABLE accounts (id int PRIMARY KEY, owner text NOT NULL)", "wide"); P.get("INSERT INTO accounts SELECT i, repeat('x', 600) FROM generate_series(1, 20000) i", "wide"); P.get("VACUUM (FREEZE, ANALYZE)", "wide")
P.get("CREATE EXTENSION pageinspect"); P.get("VACUUM (FREEZE, ANALYZE)"); P.get("CHECKPOINT")
run(B + "/pg_basebackup", "-h", P.at, "-D", S.d, "-R", "-c", "fast", "-N"); S.start()
FILE, KEY = P.file("accounts"), P.file("accounts_pkey"); path = FILE.removeprefix(P.d + "/")
in_page = int(P.get("SELECT count(*) FROM accounts WHERE ctid >= '(5,0)' AND ctid < '(6,0)'"))
print(f"accounts: 100000 rows, {os.path.getsize(FILE) // SIZE} pages, {in_page} rows in page 5, file {path}; a standby follows")
P.stop(); fresh("good", "p"); fresh("k", "p"); K.start()

title("One bit of page 5 of the table is wrong")
before = page(FILE, 5); at = before.rindex(b"customer"); put(FILE, 5, flip(before, at)); P.start()
said = P.sql("SELECT count(*) FROM accounts;")
check("the query ends with the error", f'invalid page in block 5 of relation "{path}"' in said)
number = path.split("/")[-1]
P.sql("SELECT datname, checksum_failures, checksum_last_failure FROM pg_stat_database\nWHERE checksum_failures > 0;")
check("the server counts it", P.get("SELECT datname FROM pg_stat_database WHERE checksum_failures > 0") == "postgres")
said = P.sql(f"SELECT oid::regclass AS name, relkind FROM pg_class\nWHERE oid = pg_filenode_relation(1663, {number});")
check("the number in the error leads to the table", re.search(r"accounts\s*\|\s*r", said))
said = P.sql("SELECT datname FROM pg_database WHERE oid = 5;"); check("the number before it to the database", "postgres" in said); sh(EXPORT)
title("A copy of everything, the damaged page too")
r = sh("pg_basebackup --no-verify-checksums --format=tar -D /mnt/other-disk/damaged"); check("the copy is made while the server runs", r.returncode == 0)
kept = subprocess.run(["tar", "-xOf", f"{W}/copy/base.tar", path], stdout=subprocess.PIPE).stdout
check("the damaged page is in it as it is", kept[5 * SIZE:6 * SIZE] == page(FILE, 5))
def unpack(folder, to):
    shutil.rmtree(f"{W}/{to}", ignore_errors=True); return f"mkdir -m 700 {HERE_COPY}\ntar -xf {folder}/base.tar -C {HERE_COPY}\ntar -xf {folder}/pg_wal.tar -C {HERE_COPY}/pg_wal"
r = run("/bin/bash", "-c", f"pg_basebackup -h {P.at} --format=tar -D {W}/strict", ok=None); check("without the option it ends with an error", r.returncode != 0 and "checksum" in r.stdout, r.stdout.strip().splitlines()[-1])
run("/bin/bash", "-c", unpack(COPY, "c").replace(COPY, f"{W}/strict").replace(HERE_COPY, C.d), ok=None)
r = run(B + "/pg_ctl", "-D", C.d, "-w", "-l", C.d + ".log", "-o", f"-k {C.at} -c listen_addresses=", "start", ok=None); check("and the copy that it leaves does not start", r.returncode != 0, next(line for line in open(C.d + ".log") if "FATAL" in line or "PANIC" in line).split("] ")[-1].strip()); shutil.rmtree(f"{W}/strict")
r = sh("pg_basebackup --target=blackhole -X none"); check("the look at every page names page 5 and nothing else", r.returncode != 0 and re.findall(r'in file "\./(\S+)", block (\d+)', r.stdout) == [(path, "5")])

title("Which rows can still be read, and which are missing")
READ = """CREATE UNLOGGED TABLE known_rows AS SELECT id FROM accounts WITH NO DATA;

CREATE FUNCTION readable_rows() RETURNS SETOF known_rows LANGUAGE plpgsql AS $$
BEGIN
  FOR p IN 0 .. pg_relation_size('accounts') / 8192 - 1 LOOP
    BEGIN
      RETURN QUERY SELECT id FROM accounts
        WHERE ctid >= format('(%s,0)', p)::tid AND ctid < format('(%s,0)', p + 1)::tid;
    EXCEPTION WHEN data_corrupted OR io_error THEN
      RAISE NOTICE 'page %: %', p, SQLERRM;
    END;
  END LOOP;
END $$;"""
LIST = """BEGIN ISOLATION LEVEL REPEATABLE READ;
INSERT INTO known_rows SELECT * FROM readable_rows();
COMMIT;"""
FOUND = "CREATE UNLOGGED TABLE found_rows (LIKE accounts);"
def pages(said): return [int(n) for n in re.findall(r"NOTICE:\s+page (\d+):", said)]
def numbers(said): return re.findall(r"\d+", said.split("---")[-1])
P.sql(READ); said = P.sql(LIST); left = 100000 - in_page
check("it names page 5 and no other, and reads all other rows", pages(said) == [5] and P.get("SELECT count(*) FROM known_rows") == str(left))
MISSING = """BEGIN;
SET LOCAL enable_seqscan = off;
SET LOCAL enable_bitmapscan = off;
CREATE UNLOGGED TABLE missing_rows AS
  SELECT id FROM accounts EXCEPT SELECT id FROM known_rows;
COMMIT;"""
WHICH = "SELECT count(*), min(id), max(id) FROM missing_rows;"
P.sql(MISSING); P.sql("SELECT count(*) FROM missing_rows;"); said = P.sql(WHICH)
truth = S.get("SELECT count(*), min(id), max(id) FROM accounts WHERE ctid >= '(5,0)' AND ctid < '(6,0)'").split("|")
check("the primary key still knows which rows are missing", numbers(said)[:3] == truth, str(truth))
P.get("UPDATE accounts SET balance = 500 WHERE id = 100000"); P.get("INSERT INTO accounts VALUES (200002, 'customer 200002', 7)"); P.get("DELETE FROM accounts WHERE id = 150000")
print("(meanwhile somebody changes a row, adds one and deletes one)")

title("The missing rows from the standby, or from the backup")
def caught_up(primary, standby):
    primary.get("SELECT pg_logical_emit_message(true, 'test', '')"); want = primary.get("SELECT pg_current_wal_lsn()")
    for _ in range(60):
        if standby.get(f"SELECT pg_last_wal_replay_lsn() >= '{want}'") == "t": return True
        time.sleep(0.5)
    return False
caught_up(P, S); said = P.sql("SELECT state, pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn) AS bytes_behind\nFROM pg_stat_replication;")
check("the standby streams and has replayed everything", re.search(r"streaming\s*\|\s*0\s*$", said, re.M))
P.sql(FOUND)
sh("""psql -h standby -c "COPY (SELECT * FROM accounts
    WHERE ctid >= '(5,0)' AND ctid < '(6,0)') TO STDOUT" |
  psql -h primary -c "COPY found_rows FROM STDIN\"""")
SUM = "SELECT count(*), sum(hashtextextended(t::text, 0)) FROM {} t"; there = P.get(SUM.format("found_rows"))
check("the standby gives all rows of the page", there.startswith(f"{in_page}|"), there); P.get("TRUNCATE found_rows")
SEND = "pg_dump -h primary -t missing_rows | psql -q -h backup"
FETCH = """psql -h backup -c "COPY (SELECT * FROM accounts
    WHERE (id) IN (SELECT id FROM missing_rows)) TO STDOUT" |
  psql -h primary -c "COPY found_rows FROM STDIN\""""
sh(SEND); sh(FETCH); check("the backup gives the same rows", P.get(SUM.format("found_rows")) == there)

title("Clear the damaged page and put the rows back")
BACK = """BEGIN;
SET LOCAL zero_damaged_pages = on;
CLUSTER accounts USING accounts_pkey;
INSERT INTO accounts OVERRIDING SYSTEM VALUE
  SELECT * FROM found_rows ON CONFLICT DO NOTHING;
COMMIT;"""
AROUND = """CREATE ROLE teller; GRANT SELECT (id, balance) ON accounts TO teller; ALTER TABLE accounts ENABLE ROW LEVEL SECURITY; CREATE POLICY p ON accounts USING (balance > 0); CREATE VIEW v AS SELECT * FROM accounts;
CREATE TABLE payments (account int REFERENCES accounts); INSERT INTO payments VALUES (2); CREATE TABLE fired (id int); CREATE FUNCTION t() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN INSERT INTO fired VALUES (NEW.id); RETURN NEW; END'; CREATE TRIGGER t BEFORE INSERT ON accounts FOR EACH ROW EXECUTE FUNCTION t(); CREATE PUBLICATION pub FOR TABLE accounts"""
P.get(AROUND); P.get("SELECT pg_create_logical_replication_slot('subscriber', 'pgoutput')")
def told():   # how many new rows a subscriber gets
    return P.get("SELECT count(*) FILTER (WHERE get_byte(data, 0) = ascii('I')) FROM pg_logical_slot_get_binary_changes('subscriber', NULL, NULL, 'proto_version', '1', 'publication_names', 'pub')")
BELONGS = """SELECT (SELECT (relrowsecurity, relacl, relowner, reloptions, relhastriggers)::text FROM pg_class WHERE oid = 'accounts'::regclass), (SELECT string_agg(attacl::text, ' ') FROM pg_attribute WHERE attrelid = 'accounts'::regclass),
(SELECT count(*) FROM pg_policy WHERE polrelid = 'accounts'::regclass), (SELECT count(*) FROM pg_trigger WHERE tgrelid = 'accounts'::regclass), (SELECT count(*) FROM pg_constraint WHERE confrelid = 'accounts'::regclass), (SELECT count(*) FROM pg_publication_rel WHERE prrelid = 'accounts'::regclass)"""
had = P.get(BELONGS); said = P.sql(BACK); check("it says which page it leaves out, and the rows are back", "zeroing out page" in said and "ERROR" not in said and P.get("SELECT count(*) FROM accounts") == "100000")
has = P.get(BELONGS); check("policies, permissions, triggers, foreign keys, the view and the publication are as before", had == has and has.startswith("(t,") and P.get("SELECT count(*) FROM v") == "100000", has)
def same(table, other): return P.get(SUM.format(table)) == other.get(SUM.format(table))
check("the changes made meanwhile are there too", P.get("SELECT string_agg(id || ' ' || balance, ', ' ORDER BY id) FROM accounts WHERE id IN (100000, 150000, 200002)") == "100000 500, 200002 7")
said = P.sql("SELECT id FROM missing_rows EXCEPT SELECT id FROM accounts;"); check("no row is missing any more", "(0 rows)" in said)
check("the trigger ran for these rows, and a subscriber gets them a second time", P.get("SELECT count(*) FROM fired") == str(in_page) and told() == str(in_page))
DROP = "DROP FUNCTION IF EXISTS readable_rows;\nDROP TABLE IF EXISTS missing_rows, known_rows, found_rows;"
said = P.sql(DROP); check("the helpers are gone", "ERROR" not in said)
r = run(B + "/pg_basebackup", "-h", P.at, "-D", f"{W}/strict", ok=None); check("a backup that checks every page ends without an error", r.returncode == 0, r.stdout.strip()); shutil.rmtree(f"{W}/strict", ignore_errors=True)
r = run(B + "/pg_dump", "-h", P.at, "-f", "/dev/null", ok=None); check("and so does pg_dump", r.returncode == 0, r.stdout.strip())
P.stop(); r = sh(f"pg_checksums --check -D {MAIN}"); check("no page of the server is damaged", r.returncode == 0 and re.search(r"Bad checksums:\s+0", r.stdout)); P.start()
P.get("CREATE TABLE a (i int GENERATED ALWAYS AS IDENTITY PRIMARY KEY, n int, twice int GENERATED ALWAYS AS (2 * n) STORED); INSERT INTO a (n) VALUES (1), (2), (3); CREATE TABLE f (LIKE a); INSERT INTO f SELECT * FROM a WHERE i = 2; DELETE FROM a WHERE i = 2")
said = P.get("INSERT INTO a OVERRIDING SYSTEM VALUE SELECT * FROM f"); check("a generated column needs a list of the others", "cannot insert a non-DEFAULT value" in said, said.splitlines()[0])
P.get("INSERT INTO a (i, n) OVERRIDING SYSTEM VALUE SELECT i, n FROM f"); said = P.get("SELECT string_agg(i || ' ' || twice, ', ' ORDER BY i) FROM a"); check("and then goes in, with its identity", said == "1 2, 2 4, 3 6", said)

SAME_PLACE = f"""pg_controldata -D {MAIN} | grep 'Latest checkpoint location'
psql -h standby -c "SELECT pg_last_wal_replay_lsn()\""""
def nothing_left():
    first, second = (int(a, 16) << 32 | int(b, 16) for a, b in re.findall(r"([0-9A-F]+)/([0-9A-F]+)", sh(SAME_PLACE).stdout)); return second >= first
title("Instead of a repair: move to a standby, here one that was made from the backup and all WAL since then")
P.stop(); S.stop(); fresh("p", "good"); put(FILE, 5, flip(before, at)); shutil.rmtree(S.d); fresh("s", "good")
with open(S.d + "/postgresql.auto.conf", "a") as f: f.write(f"primary_conninfo = 'host={P.at} user=postgres'\nrestore_command = 'cp {P.d}/pg_wal/%f %p'\n")
open(S.d + "/standby.signal", "w").close(); P.start(); S.start(); P.get("UPDATE accounts SET balance = 1 WHERE id = 7000"); caught_up(P, S)
r = sh("pg_dump -h standby -t accounts -f /dev/null"); check("the standby reads the whole table without an error", r.returncode == 0 and not r.stdout, r.stdout)
r = run(B + "/pg_dump", "-h", P.at, "-t", "accounts", "-f", "/dev/null", ok=None); check("the primary cannot do that", r.returncode != 0 and "invalid page in block 5" in r.stdout)
P.stop(); check("the standby has received everything when the primary has stopped", nothing_left()); S.sql("SELECT pg_promote();")
check("it has all rows, the last change too, and takes new ones", S.get("SELECT count(*) FROM accounts") == "100000" and S.get("SELECT balance FROM accounts WHERE id = 7000") == "1" and "ERROR" not in S.get("INSERT INTO accounts VALUES (1, 'new', 1)"))
S.stop()

title("The damaged page itself, in the copy")
P.start(); HERE = "SELECT * FROM accounts WHERE ctid >= '(5,0)' AND ctid < '(6,0)';"; LOOK = "SET ignore_checksum_failure = on;\n" + HERE
def rows_in(said): return set(re.findall(r"^\s*(\d+ \| .+?)\s*$", re.sub(r" +", " ", said), re.M))
shutil.rmtree(f"{W}/copy"); sh(f"pg_basebackup --no-verify-checksums --format=tar -D {COPY}"); sh(unpack(COPY, "c")); C.start()
said = C.sql(LOOK, 6); mine, theirs = rows_in(said), {" | ".join(line.split("|")) for line in K.get(HERE).splitlines()}
check("ignore_checksum_failure gives all rows of the page, and one of them is wrong", len(mine) == in_page and len(mine - theirs) == 1, f"{mine - theirs} instead of {theirs - mine}")
C.stop(); P.stop(); fresh("p", "good"); P.start(); P.get("UPDATE accounts SET balance = 7 WHERE id = 1500"); P.get("CHECKPOINT"); newest = P.get("SELECT pg_walfile_name(pg_current_wal_lsn())"); theirs = {" | ".join(line.split("|")) for line in P.get(HERE).splitlines()}
P.stop(); put(FILE, 5, flip(page(FILE, 5), 7000)); P.start(); shutil.rmtree(f"{W}/copy"); run("/bin/bash", "-c", f"pg_basebackup -h {P.at} --no-verify-checksums --format=tar -D {W}/copy; " + unpack(COPY, "c").replace(COPY, f"{W}/copy").replace(HERE_COPY, C.d))
r = sh(f"""pg_waldump --quiet --save-fullpage={PAGES} \\
  --relation=1663/5/16384 --block=5 --path={MAIN}/pg_wal \\
  000000010000000000000001 000000010000000000000003""", at=P, **{"000000010000000000000003": newest}); saved = sorted(os.listdir(f"{W}/pages")); check("the WAL has whole pages of the table", any(name.endswith(".5_main") for name in saved), str(saved))
C.start(); check("the copy has the damaged page", "invalid page in block 5" in C.get(HERE)); C.stop()
sh(f"""dd if="$(ls {PAGES}/*_main | tail -n 1)" bs=8192 seek=5 conv=notrunc \\
  of={HERE_COPY}/base/5/16384"""); C.start(); said = C.sql(LOOK, 4); check("with the page from the WAL every row is right, the last change too", rows_in(said) == theirs and "1500 | customer 1500 | 7" in theirs, f"{len(rows_in(said))} rows"); C.stop()

title("The two settings that read a damaged page")
P.stop(); fresh("p", "good"); put(FILE, 5, flip(before, at)); P.start(); P.sql(LOOK, 3)
other = P.get("SELECT count(*) FROM accounts")
check("then every other session reads the damaged page without an error", other == "100000", other)
P.again(); check("until a restart", "invalid page in block 5" in P.get("SELECT count(*) FROM accounts"))
said = P.sql("SET zero_damaged_pages = on;\nSELECT count(*) FROM accounts;")
check("zero_damaged_pages leaves the rows of the page out", str(left) in said and "zeroing out page" in said)
other = P.get("SELECT count(*) FROM accounts")
check("then every other session gets the smaller number without an error", other == str(left), other)
said = P.sql("SELECT balance FROM accounts WHERE id = 1412;"); check("a question for a lost row finds nothing, also without an error", "(0 rows)" in said)
P.again(); check("until a restart", "invalid page in block 5" in P.get("SELECT count(*) FROM accounts")); P.get(READ); P.get(LIST); P.get(MISSING)
said = P.get("SELECT count(*), count(*) FILTER (WHERE id = 1412) FROM missing_rows"); check("but the index has forgotten the row that was asked for", said == f"{in_page - 1}|0", said)
P.stop(); put(FILE, 5, before[:12] + b"\xff\xff" + before[14:]); P.start()
said = P.get("SET ignore_checksum_failure = on; " + HERE); check("with a broken header ignore_checksum_failure does not help", "invalid page in block 5" in said, said)

title("Three damaged pages in a table with a trigger and a subscriber")
P.stop(); fresh("p", "good"); P.start(); P.get(AROUND); P.get("SELECT pg_create_logical_replication_slot('subscriber', 'pgoutput')"); P.get("CHECKPOINT"); P.stop()
for b in 40, 41, 43: put(FILE, b, flip(page(FILE, b), 7000))
seen = os.path.getsize(P.d + ".log"); P.start(); said = P.sql("SELECT count(*) FROM accounts;"); log = open(P.d + ".log").read()[seen:]
check("one error can stand for several pages", "3 invalid pages among blocks" in said); check("and the log names each of them", all(f"block {b} " in log for b in (40, 41, 43)))
P.sql(READ); said = P.sql(LIST); check("the function names all three", pages(said) == [40, 41, 43])
P.sql(MISSING); lost = P.get("SELECT count(*) FROM missing_rows"); P.sql(FOUND)
run("/bin/bash", "-c", f"""psql -h {K.at} -d postgres -c "COPY (SELECT * FROM accounts WHERE ctid >= '(30,0)' AND ctid < '(46,0)') TO STDOUT" | psql -h {P.at} -d postgres -c "COPY found_rows FROM STDIN\"""")
fetched = P.get("SELECT count(*) FROM found_rows"); check("a range of pages has the missing rows and others", int(fetched) > int(lost) > 2 * in_page, f"{fetched} rows, {lost} are missing")
said = P.sql(BACK.replace("INSERT INTO", "SET LOCAL session_replication_role = replica;\nALTER PUBLICATION pub DROP TABLE accounts;\nINSERT INTO").replace("COMMIT;", "ALTER PUBLICATION pub ADD TABLE accounts;\nCOMMIT;"))
check("the same box repairs all of them", "ERROR" not in said and same("accounts", K)); check("no trigger ran, and the subscriber gets nothing", P.get("SELECT count(*) FROM fired") == "0" and told() == "0")
P.get("INSERT INTO accounts VALUES (1, 'later', 1)"); check("after it both work as before", P.get("SELECT count(*) FROM fired") == "1" and told() == "1"); K.get("DROP TABLE missing_rows")

title("The box breaks off, and is run again")
P.stop(); fresh("p", "good"); put(FILE, 5, flip(before, at)); P.start(); P.sql(READ); P.sql(LIST); P.sql(MISSING)
said = P.sql(BACK); check("without found_rows it ends with an error", 'relation "found_rows" does not exist' in said)
said = P.get("SELECT count(*) FROM accounts"); check("the server then takes the page for an empty one", said == str(left), said)
P.again(); check("until a restart", "invalid page in block 5" in P.get("SELECT count(*) FROM accounts"))
P.get("ALTER TABLE missing_rows RENAME TO first_list"); P.get(MISSING); again = P.get("SELECT count(*) FROM missing_rows"); check("but the index has forgotten the lost rows, so a second list is empty", again == "0", again)
P.get("DROP TABLE missing_rows"); P.get("ALTER TABLE first_list RENAME TO missing_rows"); P.sql(FOUND); sh(SEND); sh(FETCH); said = P.sql(BACK); check("with the first list the second try brings all rows back", "ERROR" not in said and same("accounts", K)); K.get("DROP TABLE missing_rows")

title("The list while others write")
P.stop(); fresh("p", "good"); P.start(); slowly = READ.replace("    BEGIN\n      RETURN", "    BEGIN\n      PERFORM pg_sleep(0.002);\n      RETURN"); assert slowly != READ
for how, statement, want in ("in one view of the table it has every row", LIST, True), ("without the first line of the box it does not", LIST.splitlines()[1], False):
    P.get(DROP); P.get(slowly); other = subprocess.Popen([B + "/psql", "-Xq", "-h", P.at, "-d", "postgres", "-c", "SELECT pg_sleep(0.3)", "-c", "UPDATE accounts SET balance = balance + 1 WHERE id > 190000"], env=env(B), stdout=subprocess.DEVNULL)
    P.get(statement); other.wait(); there = P.get("SELECT count(*) FROM known_rows"); check(how, (there == "100000") == want, f"{there} of 100000")

title("The page was changed after the last VACUUM")
P.stop(); fresh("p", "good"); P.start(); P.get("UPDATE accounts SET balance = 1 WHERE id = 1500"); P.get("DELETE FROM accounts WHERE id = 90000"); P.stop()
put(FILE, 5, flip(page(FILE, 5), 7000)); P.start(); P.sql(READ); P.sql(LIST)
said = P.sql(MISSING); check("the list of the missing rows ends with the same error", "invalid page in block 5" in said)
P.sql(FOUND)
sh("""pg_dump -h primary -t known_rows | psql -q -h backup
psql -h backup -c "CREATE UNLOGGED TABLE missing_rows AS
    SELECT id FROM accounts EXCEPT SELECT id FROM known_rows\"""")
sh(FETCH)
said = P.get("SELECT count(*), count(*) FILTER (WHERE id = 1500 AND balance = 1000), count(*) FILTER (WHERE id = 90000) FROM found_rows")
check("the backup gives the rows as they were then, and the deleted one", said == f"{in_page + 1}|1|1", said); K.get("DROP TABLE known_rows, missing_rows"); P.stop()

title("A page of a TOAST table, in a table with long values")
fresh("p", "good"); P.start(); TOAST = f"{P.d}/" + P.get("SELECT pg_relation_filepath(reltoastrelid) FROM pg_class WHERE relname = 'accounts'", "long")
P.stop(); put(TOAST, 20, flip(page(TOAST, 20), 7000)); P.start(); number = TOAST.split("/")[-1]
said = P.sql(f"SELECT oid::regclass AS name, relkind FROM pg_class\nWHERE oid = pg_filenode_relation(1663, {number});", db="long"); check("it is a TOAST table", re.search(r"pg_toast_\d+\s*\|\s*t", said))
said = P.sql(f"SELECT oid::regclass AS name FROM pg_class\nWHERE reltoastrelid = pg_filenode_relation(1663, {number});", db="long"); check("it belongs to the table accounts", re.search(r"^\s*accounts\s*$", said, re.M))
P.sql("""CREATE UNLOGGED TABLE missing_rows AS SELECT id FROM accounts WITH NO DATA;
DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT ctid, id FROM accounts LOOP
    BEGIN
      PERFORM length(a::text) FROM accounts a WHERE a.ctid = r.ctid;
    EXCEPTION WHEN data_corrupted OR io_error THEN
      INSERT INTO missing_rows SELECT id FROM accounts a WHERE a.ctid = r.ctid;
    END;
  END LOOP;
END $$;""", db="long")
said = P.sql(WHICH, db="long"); lost = numbers(said)[0]; check("a few rows have a value that cannot be read", 1 <= int(lost) <= 3, lost)
P.sql(FOUND, db="long"); sh(SEND, db="long"); sh(FETCH, db="long")
VALUES = """SET zero_damaged_pages = on;
UPDATE accounts a SET body = f.body FROM found_rows f WHERE (a.id) = (f.id);
VACUUM FULL accounts;
RESET zero_damaged_pages;"""
one = P.get("DELETE FROM found_rows WHERE id = (SELECT min(id) FROM found_rows) RETURNING id", "long"); print(f"(the backup does not have row {one})")
said = P.sql(VALUES, db="long"); check("a value that the backup does not have stops it", "missing chunk number" in said)
P.sql("UPDATE accounts SET body = '(lost)' WHERE (id) IN\n  (SELECT id FROM missing_rows EXCEPT SELECT id FROM found_rows);", db="long"); said = P.sql(VALUES, db="long"); ALL_BUT = SUM.format("accounts") + f" WHERE id <> {one}"
check("with something in its place the others are right again", "ERROR" not in said and P.get(ALL_BUT, "long") == K.get(ALL_BUT, "long") and P.get(f"SELECT body FROM accounts WHERE id = {one}", "long") == "(lost)", said)
said = P.sql(DROP, db="long"); check("the helpers are gone there too", "ERROR" not in said)
P.stop(); r = run(B + "/pg_checksums", "--check", "-D", P.d, ok=(0, 1)); check("no page of the server is damaged", r.returncode == 0)

title("One bit of a page of the index is wrong")
fresh("p", "good"); P.start()
key = P.get("SELECT id FROM accounts WHERE ctid = (SELECT htid FROM bt_page_items('accounts_pkey', 6) ORDER BY itemoffset OFFSET 100 LIMIT 1)")
P.stop(); put(KEY, 6, flip(page(KEY, 6), 5000)); P.start()
said = P.sql(f"SELECT balance FROM accounts WHERE id = {key};"); number = KEY.split("/")[-1]
check("the query ends with the same error", "invalid page in block 6 of relation" in said)
said = P.sql(f"SELECT oid::regclass AS name, relkind FROM pg_class\nWHERE oid = pg_filenode_relation(1663, {number});")
check("this time the number leads to an index", re.search(r"accounts_pkey\s*\|\s*i", said))
P.sql("REINDEX INDEX CONCURRENTLY accounts_pkey;")
check("the new index is good and no row is lost", P.get(f"SELECT balance FROM accounts WHERE id = {key}") == "1000" and P.get("SELECT count(*) FROM accounts") == "100000")
P.stop()

title("The last 10 pages of the table are missing in the file")
fresh("p", "good"); os.truncate(FILE, os.path.getsize(FILE) - 10 * SIZE); P.start()
said = P.sql("SELECT count(*) FROM accounts;"); short = re.findall(r"\d+", said)[0]
check("the table counts fewer rows and gives no error", "ERROR" not in said and int(short) < 100000, short)
said = P.sql("SELECT balance FROM accounts WHERE id = 200000;")
check("asked for by its key, a missing row gives the error", "could not read block" in said)
P.stop(); r = sh(f"pg_checksums --check -D {MAIN}"); check("pg_checksums finds nothing", r.returncode == 0 and re.search(r"Bad checksums:\s+0", r.stdout)); P.start()
P.sql(READ); P.sql(LIST); P.sql(MISSING); said = P.sql(WHICH); check("the primary key knows which rows are missing", numbers(said)[0] == str(100000 - int(short)))
P.sql(FOUND); sh(SEND); sh(FETCH); said = P.sql(BACK); check("the box stops at an index that leads to pages that are gone", "could not read block" in said); P.sql("REINDEX TABLE accounts;"); said = P.sql(BACK); check("after a REINDEX it brings the rows back", "ERROR" not in said and same("accounts", K))
P.stop(); fresh("p", "good"); os.truncate(FILE, os.path.getsize(FILE) - 10 * SIZE); P.start(); P.get("INSERT INTO accounts SELECT 300000 + i, 'new customer', 5 FROM generate_series(1, 2000) i")
said = P.sql("SELECT * FROM accounts WHERE id = 200000;"); check("after new rows the question for a lost one is answered with a new one", "new customer" in said)
P.stop(); fresh("p", "good"); P.start(); P.get("CREATE TABLE payments (account int REFERENCES accounts); INSERT INTO payments VALUES (200000), (2)"); P.stop(); os.truncate(FILE, os.path.getsize(FILE) - 10 * SIZE); P.start(); P.sql("REINDEX TABLE accounts;")
said = P.sql("SELECT balance FROM accounts WHERE id = 200000;"); check("after REINDEX the error is gone, and so is the row", "ERROR" not in said and "(0 rows)" in said)
P.sql(READ); P.sql(LIST); P.sql(MISSING); said = P.sql(WHICH); check("and nothing knows any more that rows are missing", numbers(said)[0] == "0")
said = P.sql("SELECT * FROM payments p\nWHERE NOT EXISTS (SELECT FROM accounts a WHERE (a.id) = (p.account));"); check("a row of another table still refers to a lost one", re.search(r"^\s*200000\s*$", said, re.M) and "(1 row)" in said)
P.get("CREATE DATABASE restored"); r = run("/bin/bash", "-c", f"pg_dump -h {P.at} postgres | psql -Xq -v ON_ERROR_STOP=1 -h {P.at} restored", ok=None); check("and a restore of a pg_dump fails there", r.returncode != 0 and "violates foreign key constraint" in r.stdout, r.stdout.strip().splitlines()[0][:200])
WIDE = f"{P.d}/" + P.get("SELECT pg_relation_filepath('accounts')", "wide"); P.stop(); os.truncate(WIDE, os.path.getsize(WIDE) - 10 * SIZE); P.start()
said = P.sql("SELECT count(*) FROM accounts;", db="wide"); check("with wide rows a plain count looks right, because it reads the index", "20000" in said)
P.sql(READ, db="wide"); P.sql(LIST, db="wide"); P.sql(MISSING, db="wide"); said = P.sql(WHICH, db="wide"); check("the list of the missing rows is right there too", int(numbers(said)[0]) > 50, numbers(said)[0])
P.stop(); K.stop()

title("Which program finds which damage: ten pages of a table and ten pages of its index for each kind")
fresh("p", "good"); P.start(); blocks = list(range(5, 505, 50))
keys = [int(P.get(f"SELECT id FROM accounts WHERE ctid = '({b},1)'")) for b in blocks]; new = [2 * k + 1 for k in range(4000, 94000, 9000)]
P.get(f"UPDATE accounts SET balance = 2000 WHERE id IN ({','.join(map(str, keys))})")
P.get(f"INSERT INTO accounts SELECT i, 'new customer', 2000 FROM unnest(ARRAY[{','.join(map(str, new))}]) i"); P.get("CHECKPOINT"); P.stop(); fresh("after", "p")
def good(live): return live.replace(P.d + "/", f"{W}/good/")
changed = [b for b in range(1, os.path.getsize(good(KEY)) // SIZE) if page(good(KEY), b) != page(KEY, b)]
assert len(changed) == 10 and all(page(good(FILE), b) != page(FILE, b) for b in blocks), changed
P.start()
for how in "", " --parent-check": r = sh("pg_amcheck --all --install-missing --heapallindexed" + how); check("nothing is wrong before the damage", r.returncode == 0 and all("already exists" in line for line in r.stdout.splitlines()))
OTHER = {"table": P.file("other"), "index": P.file("other_pkey")}; P.stop()
def torn(now, old):
    return next(now[:cut] + old[cut:] for cut in range(512, SIZE, 512) if now[:cut] != old[:cut] and now[cut:] != old[cut:])
kinds = {"a page with one wrong bit": lambda f, b, o: flip(page(f, b), 7000), "a page of which only a part was written": lambda f, b, o: torn(page(f, b), page(good(f), b)),
         "another page of the same file": lambda f, b, o: page(f, b + 1), "a page of another file": lambda f, b, o: page(o, b),
         "only zeros": lambda f, b, o: bytes(SIZE), "the page from before the last write": lambda f, b, o: page(good(f), b)}
table, alike = [], []
for target, live, where, ask in ("table", FILE, blocks, keys), ("index", KEY, changed, new):
    for kind, make in kinds.items():
        fresh("p", "after"); bad = {b: make(live, b, OTHER[target]) for b in where}
        for b, content in bad.items(): assert content != page(live, b); put(live, b, content)
        r = run(B + "/pg_checksums", "--check", "-D", P.d, ok=(0, 1)); offline = len(set(re.findall(re.escape(live) + r'", block (\d+)', r.stdout)))
        P.start(); answers = [P.get(f"SET enable_seqscan = off; SELECT balance FROM accounts WHERE id = {k}") for k in ask]
        count = {"right": sum(x == "2000" for x in answers), "error": sum("ERROR" in x for x in answers)}; count["wrong"] = 10 - sum(count.values())
        r, strict = (run(B + "/pg_amcheck", "-h", P.at, "--install-missing", "--heapallindexed", *more, "-t", "accounts", "postgres", ok=None) for more in ([], ["--parent-check"]))
        named = sorted({m[1] for m in re.finditer(r"block (\d+)", r.stdout)}, key=int); first = next((x.strip() for x in r.stdout.splitlines() if "ERROR" in x or "block" in x), "")
        table.append((target, kind, offline, count, r.returncode, first)); P.stop(); alike.append(bool(r.returncode) == bool(strict.returncode))
        print(f"{target:5} | {kind:39} | pg_checksums names {offline:2} of 10 | asked by key: {count['right']} right, {count['error']} errors, {count['wrong']} wrong | pg_amcheck: {'finds it' if r.returncode else 'finds nothing'} {first[:170]}", flush=True)
rows = []
for (_, kind, offline, count, found, _), (_, _, also, _, inside, _) in zip(table[:6], table[6:]):
    assert offline == also; answer = ", ".join(f"{count[k]} {name}" for k, name in (("error", "errors"), ("wrong", "wrong answers"), ("right", "right answers")) if count[k])
    rows.append(f"| {kind[0].upper() + kind[1:]} | {offline} of 10 | {'finds it' if found else 'finds nothing'} | {'finds it' if inside else 'finds nothing'} | {answer} |")
print("\n".join(rows))
check("pg_amcheck with --parent-check finds the same kinds", all(alike), str(alike))
check("pg_checksums finds the first three kinds and none of the last three", [t[2] for t in table] == [10, 10, 10, 0, 0, 0] * 2)

title("Turning checksums on writes a fitting checksum on a damaged page too")
fresh("p", "good"); sh(f"pg_checksums --disable -D {MAIN}"); put(FILE, 5, flip(before, at))
r = sh(f"pg_checksums --enable -D {MAIN}"); check("it reports no damage", r.returncode == 0 and "Checksums enabled" in r.stdout)
r = sh(f"pg_checksums --check -D {MAIN}"); check("and finds none afterwards", r.returncode == 0 and re.search(r"Bad checksums:\s+0", r.stdout)); P.start()
said = P.get("SELECT owner FROM accounts WHERE ctid >= '(5,0)' AND ctid < '(6,0)' AND owner NOT LIKE 'customer%'"); check("the wrong value is read without an error", said.startswith("bustomer"), said)
r = sh("pg_dumpall -f /dev/null\npg_amcheck --all --install-missing --heapallindexed"); check("a changed letter is found by neither of them", r.returncode == 0); P.stop()

title("Checksums at the standby first, then a change of roles")
fresh("p", "good"); sh(f"pg_checksums --disable -D {MAIN}"); shutil.rmtree(S.d); fresh("s", "p")
def follow(server, of, slot=""):
    with open(server.d + "/postgresql.auto.conf", "a") as f: f.write(f"primary_conninfo = 'host={of.at} user=postgres'\nprimary_slot_name = '{slot}'\n")
follow(S, P); open(S.d + "/standby.signal", "w").close(); P.start(); S.start(); caught_up(P, S); S.stop()
r = sh(f"pg_checksums --enable -D {MAIN}", at=S); check("the standby gets its checksums while the primary works", r.returncode == 0 and "Checksums enabled" in r.stdout)
P.get("UPDATE accounts SET balance = 3 WHERE id % 1000 = 0"); S.start(); check("it takes what it has missed", caught_up(P, S) and S.get("SELECT count(*) FROM accounts WHERE balance = 3") == "200")
P.stop(); check("nothing is left behind", nothing_left()); S.sql("SELECT pg_promote();"); S.sql("SELECT pg_create_physical_replication_slot('old_primary');"); S.get("UPDATE accounts SET balance = 4 WHERE id % 1000 = 0")
r = sh(f"pg_checksums --enable -D {MAIN}\ntouch {MAIN}/standby.signal"); follow(P, S, "old_primary"); P.start()
check("the old primary follows the new one", caught_up(S, P) and P.get("SELECT count(*) FROM accounts WHERE balance = 4") == "200" and [x.get("SHOW data_checksums") for x in (P, S)] == ["on", "on"])
P.stop(); S.stop(); r = [run(B + "/pg_checksums", "--check", "-D", x.d, ok=None) for x in (P, S)]; check("no page of either has a wrong checksum", all(x.returncode == 0 and re.search(r"Bad checksums:\s+0", x.stdout) for x in r))

title("How much WAL the first look at new rows writes")
wrote = {}
for state in "with", "without":
    fresh("p", "good")
    if state == "without": run(B + "/pg_checksums", "--disable", "-D", P.d)
    P.start(); P.get("CREATE TABLE loaded AS SELECT * FROM accounts"); P.get("CHECKPOINT"); begin = P.get("SELECT pg_current_wal_lsn()"); P.get("SELECT count(*) FROM loaded")
    wrote[state] = int(P.get(f"SELECT pg_current_wal_lsn() - '{begin}'").split(".")[0]); size = P.get("SELECT pg_relation_size('loaded')"); print(f"{state} checksums: {wrote[state]} bytes of WAL for a table of {size} bytes", flush=True); P.stop()
check("checksums make the WAL larger", wrote["with"] > 10 * max(wrote["without"], 1), str(wrote))

title("Turning checksums on")
fresh("p", "good")
P.start(); P.sql("SHOW data_checksums;"); r = sh(f"pg_checksums --check -D {MAIN}"); check("not while the server runs", r.returncode == 1)
said = P.sql("SELECT pg_enable_data_checksums();"); check("PostgreSQL 19.0 has no function for it", "does not exist" in said); P.stop()
older = run(OLD + "/postgres", "--version", programs=OLD).stdout.strip()
run(OLD + "/initdb", "-D", f"{W}/old", "-U", "postgres", "--no-locale", "-E", "UTF8", "-N", programs=OLD)
names = {"/usr/lib/postgresql/17/bin": OLD, "/usr/lib/postgresql/19/bin": B, "/var/lib/postgresql/17/main": f"{W}/old", MAIN: f"{W}/new"}
def upgrade():
    shutil.rmtree(f"{W}/new", ignore_errors=True); r = sh("/usr/lib/postgresql/19/bin/initdb -D " + MAIN + extra, 0, **names); assert r.returncode == 0, r.stdout
    return sh("""/usr/lib/postgresql/19/bin/pg_upgrade --check \\
  -b /usr/lib/postgresql/17/bin -B /usr/lib/postgresql/19/bin \\
  -d /var/lib/postgresql/17/main -D /var/lib/postgresql/19/main""", 30, **names)
print("the old server:", older); extra = ""
r = upgrade(); check("pg_upgrade refuses a cluster without checksums", r.returncode != 0 and "checksums" in r.stdout)
extra = " --no-data-checksums"; r = upgrade(); check("it accepts a new cluster without checksums", r.returncode == 0 and "Clusters are compatible" in r.stdout)
r = sh(f"pg_checksums --enable -D {MAIN}", 20, **names); check("and turns them on later", r.returncode == 0 and "Checksums enabled" in r.stdout)
r = sh("/usr/lib/postgresql/17/bin/pg_checksums --enable -D /var/lib/postgresql/17/main", 20, programs=OLD, **names); check("checksums are on in the old cluster", r.returncode == 0)
extra = ""; r = upgrade(); check("now a new cluster with checksums fits", r.returncode == 0 and "Clusters are compatible" in r.stdout)

if a.guides:
    title("Every command, answer and row in the guides is from the test above")
    for path in sorted(glob.glob(a.guides + "/*.md")):
        text = open(path).read(); blocks = re.findall(r"```(sql|sh)\n(.*?)```", text, re.S); missing = [b for _, b in blocks if norm(b) not in done]
        missing += [line for quote in re.findall(r"```text\n(.*?)```", text, re.S) for line in quote.strip().splitlines() if norm(line) not in heard]
        missing += [line for line in text.splitlines() if re.match(r"\| (A|Only|Another|The page) ", line) and line not in rows]
        check(os.path.basename(path), blocks and not missing, f"{len(blocks)} commands" + "".join("\nNOT FROM THIS TEST: " + m for m in missing))
    check("the table of the guide is complete", all(row in text_of for row in rows) if (text_of := open(a.guides + "/data-checksums.md").read()) else False)
print(f"\n{'ALL GOOD' if not failed else 'FAILED: ' + '; '.join(failed)}"); sys.exit(bool(failed))
