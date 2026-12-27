#!/usr/bin/python3
"""Damages pages of a standby at bad moments and looks at what its users find:

  repaired          the standby has the right content again, in memory and on disk
  lost, reported    the page is gone, every query that needs it says so, and the server goes on
  standby stopped   the standby does not run any more
  other             anything else, in words. "wrong" means that a query got wrong rows and nobody was told

The primary is ahead of its standby, so the only page that it can give comes from the future. Most cases look for the
moments where somebody could notice that. Run it through sandbox.sh.
"""
import random, re, subprocess, sys, threading, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import recovery
from recovery import CONTENT, ENV, PAGE, case, lsn

recovery.CASES.clear()
MORE = """; CREATE EXTENSION pg_buffercache; CREATE EXTENSION amcheck; CREATE SEQUENCE seq;
CREATE TABLE account (id int PRIMARY KEY, balance bigint NOT NULL DEFAULT 0, pad text DEFAULT repeat('p', 400)) WITH (fillfactor = 50);
INSERT INTO account SELECT generate_series(1, 2000); VACUUM (FREEZE, ANALYZE)"""
TRANSFER = r"""
\set a random(1, 1000)
\set b :a + random(1, 1000)
UPDATE account SET balance = balance + CASE id WHEN :a THEN -1 ELSE 1 END WHERE id IN (:a, :b);
"""
FIRST = "SELECT md5(string_agg(pad, '' ORDER BY g)) FROM t WHERE ctid < '(1,0)'"


class Pair(recovery.Pair):
    """Both servers have the same settings, as servers do that can change their roles."""

    def __init__(self, a, name):
        super().__init__(a, name)
        self.both = f"host={self.dir},{self.dir} port=5432,5433 user=postgres dbname=postgres"
        for node, other in ((self.p, self.s), (self.s, self.p)):
            node.options = {"shared_preload_libraries": "pg_selfheal", "pg_selfheal.source": self.both, "max_standby_streaming_delay": "2s"}
            node.configure(primary_conninfo=f"host={self.dir} port={other.port} user=postgres")

    def failure(self, error):
        return "standby stopped" if self.s.proc and self.s.proc.poll() is not None else super().failure(error)

    def begin(self, **settings):
        self.p.start(**settings), self.s.start(**settings)
        if not (self.p.ready() and self.s.ready()):
            raise RuntimeError("the servers did not start")
        self.caught_up()

    def until(self, true, limit=20):
        end = time.time() + limit
        while not true():
            if time.time() > end:
                return False
            time.sleep(0.02)
        return True

    def caught_up(self, limit=20):
        """Has the standby replayed all that the primary has confirmed?"""
        at = lsn(self.p.sql("SELECT pg_current_wal_flush_lsn()"))

        def there():
            said = self.s.psql("SELECT pg_last_wal_replay_lsn()").stdout.strip()
            return self.s.proc.poll() is not None or said and lsn(said) >= at
        return self.until(there, limit) and self.s.proc.poll() is None

    def pause(self):
        self.s.sql("SELECT pg_wal_replay_pause()")
        if not self.until(lambda: self.s.sql("SELECT pg_get_wal_replay_pause_state()") == "paused"):
            raise RuntimeError("replay was not paused")

    def resume(self):
        self.s.sql("SELECT pg_wal_replay_resume()")

    def change_first(self):
        """The first change of a page after a checkpoint sends the whole page. After this one the next change of page 0 does not."""
        self.p.sql("UPDATE t SET pad = 'first' WHERE ctid < '(1,0)'")
        self.caught_up()

    def cut_off(self):
        """The standby gets no more WAL, but it can still ask the primary for a page."""
        self.s.configure(primary_conninfo=f"host={self.dir} port=1 user=postgres")
        self.s.reload()
        if not self.until(lambda: not self.s.sql("SELECT pid FROM pg_stat_wal_receiver")):
            raise RuntimeError("the standby still gets WAL")

    def file(self, node, relation="t", fork=""):
        return Path(f"{node.data / node.sql(f'''SELECT pg_relation_filepath('{relation}')''')}{fork}")

    def page(self, node, relation="t", block=0, fork=""):
        """What is on disk, after the server has written what it has in memory."""
        node.sql(f"SELECT pg_buffercache_evict_relation('{relation}')")
        with open(self.file(node, relation, fork), "rb") as f:
            f.seek(block * PAGE)
            return f.read(PAGE)

    def damage(self, relation="t", block=0, version=None, node=None, fork=""):
        """The disk changes a page that is not in memory, or goes back to an old version."""
        node = node or self.s
        good = self.page(node, relation, block, fork)
        with open(self.file(node, relation, fork), "r+b") as f:
            f.seek(block * PAGE)
            f.write(version or good[:3000] + bytes(100) + b"damaged" * 20 + good[3240:])
        return good

    def query(self, text, node=None):
        """The answer, or None after an error that names damage. Other errors are failures of the test."""
        r = (node or self.s).psql(text)
        if r.returncode == 0:
            return r.stdout.strip()
        if re.search("invalid page|not the version|could not read blocks", r.stderr):
            return None
        return "error: " + r.stderr.strip()[-200:]

    def outcome(self, limit=20):
        """The standby has to be the same as the primary, from memory and from disk."""
        if not self.caught_up(limit):
            return "standby stopped" if self.s.proc.poll() is not None else "replay hangs"
        for _ in range(2):
            for text in (CONTENT, "SELECT count(*), sum(hashtext(a::text)) FROM account a"):
                there, here = self.query(text), self.query(text, self.p)
                if there is None:
                    return "lost, reported"
                if there != here:
                    return f"wrong: {there} instead of {here}" if not there.startswith("error") else there
            self.s.sql("SELECT pg_buffercache_evict_relation('t'), pg_buffercache_evict_relation('account')")
        return "repaired" if self.s.said("repaired block") else "right, but nothing was repaired"

    def repairs(self):
        return len(re.findall("repaired block", self.s.log.read_text(errors="replace")))


@case("repaired")
def damaged_page(x):
    """The simplest case: nothing else happens, and a query reads the page."""
    x.begin()
    x.damage()
    return x.outcome()


@case("repaired")
def lost_write(x):
    """The page is a good one, but an old one."""
    x.begin()
    old = x.page(x.s)
    x.p.sql("UPDATE t SET pad = 'new' WHERE g = 1")
    x.caught_up()
    x.damage(version=old)
    return x.outcome()


@case("repaired")
def page_from_the_future(x):
    """The primary has changed the page since. A query that began before must see the rows as they were."""
    x.begin()
    x.change_first()
    x.pause()
    before = x.query(FIRST)
    x.p.sql("UPDATE t SET pad = 'new' WHERE ctid < '(1,0)'")
    x.damage()
    threading.Timer(1, x.resume).start()
    if (found := x.query(FIRST)) != before:
        return "lost, reported" if found is None else "wrong: a query saw what happened later"
    return x.outcome()


@case("repaired")
def replay_comes_too_late(x):
    """Replay stands still. The query gives up, and the next one gets the page."""
    x.begin(**{"pg_selfheal.timeout": "1s"})
    x.change_first()
    x.pause()
    x.p.sql("UPDATE t SET pad = 'new' WHERE ctid < '(1,0)'")
    x.damage()
    began, found = time.time(), x.query(FIRST)
    if found is not None or time.time() - began > 5:
        return "wrong: a query saw what happened later" if found else "the query did not give up"
    x.resume()
    return x.outcome()


@case("repaired")
def page_that_recovery_needs(x):
    """Recovery finds the damage when it wants to change the page."""
    x.begin()
    x.p.sql("UPDATE t SET pad = 'one' WHERE g = 1")     # so that the next record has no image of the page
    x.caught_up()
    x.damage()
    x.p.sql("UPDATE t SET pad = 'two' WHERE g = 2")
    x.p.sql("UPDATE t SET pad = 'three' WHERE g = 3")
    return x.outcome()


@case("repaired")
def index_page_that_recovery_needs(x):
    """The same with an index."""
    x.begin()
    x.p.sql("INSERT INTO account VALUES (3001)")
    x.caught_up()
    last = int(x.p.sql("SELECT pg_relation_size('account_pkey') / 8192")) - 1
    x.damage("account_pkey", last)
    x.p.sql("INSERT INTO account SELECT generate_series(3002, 6000)")
    found = x.outcome()
    x.s.sql("SELECT bt_index_check('account_pkey', true)")
    return found


@case("repaired")
def primary_comes_back(x):
    """Recovery needs a page while the primary is down."""
    x.begin()
    x.p.sql("UPDATE t SET pad = 'one' WHERE g = 1")
    x.caught_up()
    x.pause()
    x.p.sql("UPDATE t SET pad = 'two' WHERE g = 2")
    x.until(lambda: x.s.sql("SELECT pg_last_wal_receive_lsn()") == x.p.sql("SELECT pg_current_wal_flush_lsn()"))
    x.damage()
    x.p.kill()
    x.resume()
    if not x.until(lambda: x.s.said("recovery is waiting for a copy") or x.s.proc.poll() is not None, 10):
        return "recovery did not wait"
    if x.s.proc.poll() is not None:
        return "standby stopped"
    x.p.start().ready()
    return x.outcome()


@case("lost, reported")
def promoted_while_it_waits(x):
    """Recovery needs a page, and the primary never comes back. The standby has to take over without that page."""
    x.begin()
    x.p.sql("UPDATE t SET pad = 'one' WHERE g = 1")
    x.caught_up()
    x.pause()
    x.p.sql("UPDATE t SET pad = 'two' WHERE g IN (2, 15000)")
    x.until(lambda: x.s.sql("SELECT pg_last_wal_receive_lsn()") == x.p.sql("SELECT pg_current_wal_flush_lsn()"))
    x.damage()
    x.p.kill()
    x.resume()
    x.until(lambda: x.s.said("recovery is waiting for a copy") or x.s.proc.poll() is not None, 10)
    if x.s.proc.poll() is not None:
        return "standby stopped"
    began = time.time()
    x.s.promote()
    if time.time() - began > 5:
        return "the promotion took too long"
    if x.s.sql("SELECT pad FROM t WHERE ctid > '(1,0)' AND g = 15000") != "two":
        return "wrong: another page is not right"
    return "lost, reported" if x.query(FIRST) is None else "wrong: an old page"


@case("lost, reported")
def promoted_before_the_commit(x):
    """The primary has committed a transaction and says so in the page, but the standby never gets the commit. As a
    new primary it must not have half of the transaction."""
    x.begin()
    x.p.sql("BEGIN; UPDATE t SET pad = 'half' WHERE g IN (1, 15000); PREPARE TRANSACTION 'x'")
    x.caught_up()
    x.cut_off()
    x.p.sql("COMMIT PREPARED 'x'")
    x.p.sql(CONTENT)                                    # leaves the hint in the page
    x.damage()
    found = x.query("SELECT count(*) FROM t WHERE pad = 'half' AND ctid < '(1,0)' OR g = 1 AND pad = 'half'")
    if found not in (None, "0"):
        return "wrong: a query saw what happened later"
    x.p.kill()
    x.s.promote()
    x.s.sql("ROLLBACK PREPARED 'x'")
    found = x.query("SELECT count(*) FROM t WHERE pad = 'half'")
    return {None: "lost, reported", "0": "repaired"}.get(found, "wrong: half of a transaction")


@case("no value twice")
def sequence_gives_values_without_wal(x):
    """nextval() writes WAL for 32 values in advance. The page of the primary does not show those."""
    x.begin()
    x.p.sql("SELECT nextval('seq')")
    x.caught_up()
    x.damage("seq")
    x.query("SELECT last_value FROM seq")
    given = int(x.p.sql("SELECT max(nextval('seq')) FROM generate_series(1, 20)"))
    x.caught_up()
    x.p.kill()
    x.s.promote()
    found = x.query("SELECT nextval('seq')")
    return "no value twice" if found is None or int(found) > given else f"wrong: {found} was given out twice"


@case("repaired")
def sequence_after_a_checkpoint(x):
    """After a checkpoint of the primary its page can be used."""
    x.begin()
    x.p.sql("SELECT nextval('seq')")
    x.caught_up()
    x.damage("seq")
    x.p.sql("CHECKPOINT")
    x.caught_up()
    return "repaired" if x.query("SELECT last_value FROM seq") == "1" and x.s.said("repaired block") else "not repaired"


def goes_away(change):
    def run(x):
        x.begin()
        x.p.sql("UPDATE t SET pad = 'one' WHERE g = 20000")
        x.caught_up()
        last = int(x.p.sql("SELECT pg_relation_size('t') / 8192")) - 1
        x.pause()
        x.p.sql("UPDATE t SET pad = 'two' WHERE g = 20000")
        x.p.sql(change)
        x.damage(block=last)
        x.resume()
        if not x.caught_up():
            return "standby stopped" if x.s.proc.poll() is not None else "replay hangs"
        same = "SELECT count(*) FROM pg_class WHERE relname = 't'"
        if x.query(same) != x.p.sql(same) or x.p.sql(same) == "1" and x.query(CONTENT) != x.p.sql(CONTENT):
            return "wrong: the standby differs"
        return "goes on" if x.s.said("recovery goes on without block") else "recovery did not need the page"
    run.__doc__ = f"Recovery needs a page that the primary does not have any more: {change.split(';')[-1].strip()}"
    return run


for name, change in {"table_dropped": "DROP TABLE t", "table_truncated": "TRUNCATE t", "table_rewritten": "VACUUM FULL t",
                     "end_of_table_removed": "DELETE FROM t WHERE g > 10000; VACUUM t"}.items():
    goes = goes_away(change)
    goes.__name__ = name
    case("goes on")(goes)


@case("repaired")
def standby_killed_while_it_waits(x):
    """The standby dies after recovery went on without a page. It must find the damage again."""
    x.s.options["recovery_min_apply_delay"] = "4s"
    x.begin(full_page_writes="off")
    x.p.sql("CHECKPOINT")
    x.damage()
    x.p.sql("UPDATE t SET pad = 'one' WHERE g = 1")
    if not x.until(lambda: x.s.said("recovery goes on without block") or x.s.proc.poll() is not None, 10):
        return "recovery did not need the page"
    if x.s.proc.poll() is not None:
        return "standby stopped"
    x.s.kill()
    x.s.start().ready()
    return x.outcome()


@case("repaired")
def visibility_map(x):
    """A page of the visibility map. Without it, queries are slower and vacuum has more to do."""
    x.begin()
    x.change_first()
    good = x.damage(fork="_vm")
    if x.query("SELECT count(*) FROM t") != "20000":
        return "wrong"
    x.p.sql("UPDATE t SET pad = 'one' WHERE g = 5000")       # in another block, whose mark goes away without an image of the map
    x.caught_up()
    if x.page(x.s, fork="_vm")[24:] == bytes(PAGE - 24):
        return "the map is empty"
    return x.outcome() if x.page(x.s, fork="_vm") != good else "wrong: a page with a change is still marked"


@case("lost, reported")
def damaged_on_both(x):
    """The primary has the same damage."""
    x.begin()
    x.damage()
    x.damage(node=x.p)
    return "lost, reported" if x.query(FIRST) is None and x.query("SELECT 1") == "1" else "wrong"


@case("repaired")
def after_a_failover(x):
    """The old primary is the standby now, on a new timeline."""
    x.begin()
    x.change_first()        # shows that the standby gets WAL, so it also gets the end of it when the primary stops
    x.p.stop()
    said = subprocess.run([x.bin / "pg_controldata", x.p.data], env=ENV, capture_output=True, text=True).stdout
    last = lsn(re.search(r"Latest checkpoint location: +(\S+)", said)[1])
    if not x.until(lambda: lsn(x.s.sql("SELECT pg_last_wal_replay_lsn()")) > last):
        return "the standby did not get the end of the WAL"
    x.s.promote()
    x.p, x.s = x.s, x.p
    (x.s.data / "standby.signal").touch()
    x.s.start().ready()
    x.p.sql("UPDATE t SET pad = 'one' WHERE g = 1")
    if not x.caught_up():
        return "the old primary does not follow"
    x.damage()
    x.damage("account", 3)
    x.p.sql("UPDATE t SET pad = 'two' WHERE g = 2")
    return x.outcome()


def busy(x, seconds=12, **settings):
    """Many clients change the same few pages, the disk of the standby damages one after the other, and queries on the
    standby check that no money appears or vanishes."""
    x.begin(**settings)
    script = x.dir / "transfer.sql"
    script.write_text(TRANSFER)
    work = subprocess.Popen([x.bin / "pgbench", "-n", "-c", "8", "-j", "4", "-T", str(seconds), "-f", script, "-h", x.dir, "-p", "5432", "-U", "postgres", "postgres"],
                            env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    found, damaged = [], 0

    def ask():
        while work.poll() is None:
            found.append(x.query("SET statement_timeout = '20s'; SELECT sum(balance) FROM account"))
    readers = [threading.Thread(target=ask) for _ in range(3)]
    for r in readers:
        r.start()
    blocks = {r: int(x.p.sql(f"SELECT pg_relation_size('{r}') / 8192")) for r in ("account", "account_pkey")}
    while work.poll() is None and x.s.proc.poll() is None:
        relation = random.choice([*blocks, "account"])
        try:
            x.damage(relation, random.randrange(blocks[relation]))
        except RuntimeError:
            continue
        damaged += 1
        time.sleep(0.05)
    for r in readers:
        r.join()
    wrong = [f for f in found if f is not None and f != "0" and not f.startswith("error")]
    if wrong:
        return f"wrong: money appeared or vanished, {wrong[0]}"
    result = x.outcome(60)
    if x.s.proc.poll() is None:
        x.s.sql("SELECT bt_index_check('account_pkey', true)")
    errors = [f for f in found if f != "0"]
    print(f"     {damaged} pages damaged, {x.repairs()} repaired, {len(found)} queries, {len(errors)} errors" + (f", such as {errors[0]}" if errors else ""))
    # most pages come back whole, with the first change after a checkpoint or because they are still in memory
    return result if x.repairs() >= 3 or result != "repaired" else f"only {x.repairs()} repairs after {damaged} times damage"


@case("repaired")
def busy_pages(x):
    return busy(x)


@case("repaired")
def busy_pages_without_images(x):
    return busy(x, full_page_writes="off")


@case("repaired")
def busy_pages_compared_after_every_record(x):
    return busy(x, wal_consistency_checking="all")


for f in (busy_pages, busy_pages_without_images, busy_pages_compared_after_every_record):
    f.__doc__ = busy.__doc__

if __name__ == "__main__":
    recovery.main(__doc__, Pair, MORE, "standby.json")
