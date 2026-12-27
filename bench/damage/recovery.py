#!/usr/bin/python3
"""Staged power failures. Every case stops a primary with a synchronous standby, changes files the way a disk leaves them
that forgot its last writes, starts the servers again and looks at what a user finds:

  right          the server runs, has every confirmed row, and the standby follows it
  refused        the server does not start, and does not start at the second try either
  loss accepted  the server was told to start without the missing rows, and says that they are missing
  loss reported  nobody that the server can ask has the missing rows, and it says so
  other          anything else, in words. "wrong" means that rows are missing and nobody was told

The power cut test (powercut.py) finds out what a disk really does. This script repeats single situations in seconds, also
rare ones, so each has an expected result. Run it through sandbox.sh.
"""
import argparse, json, re, shutil, socket, struct, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from crash import slay

SEGMENT, PAGE = 16 << 20, 8192
EXTRA = slice(312, 496)     # what our build keeps in pg_control behind the data of PostgreSQL
ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
# Files are changed here after the server is dead, so there is nothing that fsync could save. Without it a busy disk does not matter.
OPTIONS = dict(fsync="off", listen_addresses="", max_wal_size="64MB", min_wal_size="32MB", wal_retrieve_retry_interval="200ms", wal_level="logical",
               allow_in_place_tablespaces="on", max_prepared_transactions="5", checkpoint_timeout="1h", autovacuum="off", wal_keep_size="1GB")
CONTENT = "SELECT count(*), sum(hashtext(t::text)) FROM t"
CASES = {}


def case(want):
    def add(f):
        CASES[f.__name__] = (want, f)
        return f
    return add


def crc32c(data):
    c = 0xFFFFFFFF
    for x in data:
        c ^= x
        for _ in range(8):
            c = c >> 1 ^ 0x82F63B78 * (c & 1)
    return c ^ 0xFFFFFFFF


def lsn(text):
    high, low = text.split("/")
    return int(high, 16) << 32 | int(low, 16)


class Node:
    def __init__(self, pair, name, port, options):
        self.x, self.name, self.data, self.port, self.options, self.proc = pair, name, pair.dir / name, port, options, None
        self.log, self.tli = pair.dir / f"{name}.log", 1

    def settings(self, **more):
        """Without those that PostgreSQL does not know, if this is one."""
        return {k: v for k, v in {**OPTIONS, **self.options, **more}.items() if self.x.ours or "selfheal" not in k + str(v) and k not in ("crash_recovery_margin", "ignore_missing_wal")}

    def configure(self, **settings):
        with open(self.data / "postgresql.conf", "a") as f:
            f.writelines(f"{k} = '{v}'\n" for k, v in settings.items())

    def reload(self):
        self.proc.send_signal(1)

    def start(self, **more):
        with open(self.log, "ab") as log:
            self.proc = subprocess.Popen([self.x.bin / "postgres", "-D", self.data, "-k", self.x.dir, "-p", str(self.port), *(y for k, v in self.settings(**more).items() for y in ("-c", f"{k}={v}"))],
                                         env=ENV, stdout=log, stderr=log)
        return self

    def psql(self, text, db="postgres", timeout=60):
        return subprocess.run([self.x.bin / "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-h", self.x.dir, "-p", str(self.port), "-U", "postgres", "-d", db, "-f", "-"],
                              input=text, capture_output=True, text=True, env=ENV, timeout=timeout)

    def sql(self, text, db="postgres"):
        r = self.psql(text, db)
        if r.returncode:
            raise RuntimeError(f"{self.name}: {r.stderr.strip()[-300:]}")
        return r.stdout.strip()

    def answers(self):
        """Does a new connection get as far as "ready for query"? Much cheaper than psql, many cases wait at the same time."""
        packet = struct.pack(">I", 196608) + b"user\0postgres\0database\0postgres\0\0"
        with socket.socket(socket.AF_UNIX) as door:
            door.settimeout(2)
            try:
                door.connect(str(self.x.dir / f".s.PGSQL.{self.port}"))
                door.sendall(struct.pack(">I", len(packet) + 4) + packet)
                answer = b""
                while not answer.endswith(b"Z\0\0\0\5I"):
                    part = door.recv(8192)
                    if not part or answer[:1] == b"E":
                        return False
                    answer += part
                door.sendall(b"X\0\0\0\4")
                return True
            except OSError:
                return False

    def ready(self, limit=20):
        """True when the server accepts connections, False when it has ended, None when neither happens."""
        end = time.time() + limit
        while time.time() < end:
            if self.answers():
                return True
            if self.proc.poll() is not None:
                return False
            time.sleep(0.05)

    def recovered(self, limit=20):
        """Like ready(), but recovery has to be over too. A server that recovers from an archive answers before it has read all of it."""
        end = time.time() + limit
        while (answers := self.ready(limit)) and self.psql("SELECT pg_is_in_recovery()").stdout.strip() != "f":
            if time.time() > end:
                return None
            time.sleep(0.05)
        return answers

    def stop(self):
        self.proc.send_signal(2)
        self.proc.wait(60)

    def stop_when(self, pattern):
        end = time.time() + 20
        while self.proc.poll() is None and not self.said(pattern) and time.time() < end:
            time.sleep(0.05)
        if self.proc.poll() is None:
            self.stop()

    def kill(self):
        slay(self)
        self.proc.wait()

    def said(self, pattern):
        return re.search(pattern, self.log.read_text(errors="replace")) is not None

    def content(self):
        return self.sql(CONTENT)

    def promote(self):
        """Asks again when replay has canceled the query."""
        for _ in range(400):
            if self.psql("SELECT pg_is_in_recovery()").stdout.strip() == "f":
                return
            self.psql("SELECT pg_promote(false)")
            time.sleep(0.05)
        raise RuntimeError(f"{self.name} was not promoted")

    def checkpoint(self):
        """Returns where recovery from this checkpoint begins."""
        return lsn(self.sql("CHECKPOINT; SELECT redo_lsn FROM pg_control_checkpoint()"))

    # What happens to the files while the server is down

    def list(self):
        raw = (self.data / "global/pg_control").read_bytes()[EXTRA]
        n, start = struct.unpack("<HH", raw[36:40])
        return dict(n=n, start=start, redo=struct.unpack("<8Q", raw[40:104])[:n], checkpoint=struct.unpack("<8Q", raw[104:168])[:n])

    def has_older_start(self):
        if self.x.ours and self.list()["start"] == self.list()["n"] - 1:
            raise RuntimeError("too slow for this test, the last checkpoint is older than the margin")

    def machine_restarted(self):
        if self.x.ours:
            f = self.data / "global/pg_control"
            raw = bytearray(f.read_bytes())
            extra = raw[EXTRA]
            extra[16:32] = bytes(16)
            extra[4:8] = struct.pack("<I", crc32c(extra[8:]))
            raw[EXTRA] = extra
            f.write_bytes(raw)
        return self

    def wal(self, at):
        return self.data / "pg_wal" / f"{self.tli:08X}{at // SEGMENT >> 8:08X}{at // SEGMENT & 255:08X}", at % SEGMENT

    def last_checkpoint(self):
        said = subprocess.run([self.x.bin / "pg_controldata", self.data], capture_output=True, text=True, env=ENV).stdout
        return lsn(re.search("Latest checkpoint location: +([0-9A-F/]+)", said)[1])

    def next_record(self, at):
        """Where the record behind the one at this place begins."""
        said = subprocess.run([self.x.bin / "pg_waldump", "-p", self.data / "pg_wal", "-t", str(self.tli), "-s", f"0/{at:X}", "-n", "2"], capture_output=True, text=True, env=ENV).stdout
        return lsn(re.findall("lsn: ([0-9A-F/]+)", said)[1])

    def lose_wal(self, at):
        f, offset = self.wal(at)
        f.write_bytes(f.read_bytes()[:offset] + bytes(SEGMENT - offset))
        for newer in f.parent.glob(f"{self.tli:08X}*"):
            if newer.name > f.name:
                newer.unlink()

    def remove_wal_before(self, at):
        """As somebody does who runs out of space."""
        needed = self.wal(at)[0]
        for f in needed.parent.glob(f"{self.tli:08X}*"):
            if f.name < needed.name:
                f.unlink()

    def lose_content(self, name):
        (self.data / name).write_bytes(b"")


class Pair:
    def __init__(self, a, name):
        self.bin, self.ours, self.dir, self.before, self.pages = Path(a.engine), a.ours, Path(a.work) / name, None, []
        self.dir.mkdir()
        self.p = Node(self, "p", 5432, {"shared_preload_libraries": "pg_selfheal", "crash_recovery_margin": 2, "synchronous_standby_names": "*",
                                        "pg_selfheal.source": f"host={self.dir} port=5433 user=postgres dbname=postgres"})
        self.s = Node(self, "s", 5433, {"shared_preload_libraries": "pg_selfheal", "crash_recovery_margin": 2, "primary_conninfo": f"host={self.dir} port=5432 user=postgres"})
        for node in (self.p, self.s):
            subprocess.run(["cp", "-a", Path(a.work) / "template", node.data], check=True)
        (self.s.data / "standby.signal").touch()

    def failure(self, error):
        """What a case found that could not go on."""
        return f"failed: {error}".replace(str(self.dir), "")

    def up(self):
        self.p.start(), self.s.start()
        if not (self.p.ready() and self.s.ready()):
            raise RuntimeError("the servers did not start")
        self.p.sql("INSERT INTO t VALUES (0, 'first')")     # returns when the standby is synchronous

    def settle(self):
        """Wait until recovery would start at the last checkpoint, also after a power failure."""
        while self.ours and not (0 < self.p.list()["start"] == self.p.list()["n"] - 1):
            time.sleep(0.02)

    def step(self, change):
        self.p.sql(change)
        self.last = self.p.checkpoint()
        self.pages.append((self.last, self.table.read_bytes()))

    def work(self):
        """One checkpoint that is old enough to start from, two newer ones, and a row after them."""
        if self.p.proc is None:
            self.up()
        self.table = self.p.data / self.p.sql("SELECT pg_relation_filepath('t')")
        self.step("UPDATE t SET pad = 'a' WHERE g % 3 = 0")
        self.old = self.last
        self.settle()
        self.step("UPDATE t SET pad = 'b' WHERE g % 5 = 0")
        self.step("UPDATE t SET pad = 'c' WHERE g % 7 = 0")
        self.p.sql("INSERT INTO t VALUES (0, 'last')")
        self.before = self.p.content()

    def lose(self, at=None):
        """The disk of the primary forgets WAL, and the pages that were written after the checkpoint to start from."""
        start = self.old
        if self.ours:
            known = self.p.list()
            start = known["redo"][known["start"]]
            if start > (at or self.last):
                raise RuntimeError("too slow for this test, the disk would lose more than the margin covers")
        self.table.write_bytes([pages for redo, pages in self.pages if redo <= max(start, self.old)][-1])
        self.p.lose_wal(at or self.last)
        self.p.machine_restarted()

    def standby_after_a_while(self):
        """Start the primary alone. The standby comes long after the time that the primary waits if nobody was promised anything."""
        if self.p.start(**{"pg_selfheal.startup_wait": 1}).ready(3):
            return self.outcome()
        if self.ours and self.p.proc.poll() is not None:
            return "gave up"
        self.s.start()
        if not self.ours:
            self.p.start()
        return self.outcome()

    def outcome(self, limit=20, **options):
        """What a user finds. The server has just been started."""
        ready = self.p.ready(limit)
        if ready is False:
            second = self.p.start(**options).ready(limit)
            return "refused" if second is False else f"refused, then {'started' if second else 'hangs'}"
        if ready is None:
            return "hangs"
        if self.p.content() != self.before:
            return "wrong"
        self.p.sql("SET synchronous_commit = local; INSERT INTO t VALUES (-1, 'after')")
        return "right" if self.same() else "right, but the standby differs"

    def same(self, limit=10):
        end = time.time() + limit
        while time.time() < end:
            if self.s.proc.poll() is None and self.s.psql(CONTENT).stdout == self.p.psql(CONTENT).stdout:
                return True
            time.sleep(0.1)
        return False

    def close(self):
        for node in (self.p, self.s):
            if node.proc is not None and node.proc.poll() is None:
                node.kill()


@case("right")
def server_killed(x):
    """Only the server was killed. The kernel still has every write, so recovery starts at the last checkpoint."""
    x.work()
    x.p.kill()
    x.p.start()
    result = x.outcome()
    return "right, but recovery began too early" if x.p.said("at an older checkpoint") else result


@case("right")
def wal_and_pages_lost(x):
    """The disk forgot the pages of two checkpoints and the end of the WAL."""
    x.work()
    x.p.kill()
    x.lose()
    x.p.start()
    return x.outcome()


@case("right")
def standby_comes_later(x):
    """Both machines were down, and the standby needs three seconds longer."""
    x.work()
    x.p.kill(), x.s.kill()
    x.lose()
    x.s.machine_restarted()
    x.p.start()
    time.sleep(3)
    x.s.start()
    return x.outcome()


@case("right")
def old_checkpoint_lost(x):
    """The WAL of the checkpoint to start from is gone too, so recovery has to go back further."""
    x.p.options["crash_recovery_margin"] = 6
    x.work()
    x.p.kill()
    x.lose(x.old)
    x.p.start()
    return x.outcome()


@case("right")
def pg_control_lost(x):
    """The disk forgot every write of pg_control since the last shutdown, which says that there was a proper one."""
    x.up()
    x.p.stop()
    old = (x.p.data / "global/pg_control").read_bytes()
    x.p.start().ready()
    x.work()
    x.p.kill()
    x.lose()
    (x.p.data / "global/pg_control").write_bytes(old)
    x.p.machine_restarted().start()
    return x.outcome()


@case("right")
def standby_comes_much_later(x):
    """The primary must not start before the standby is there, and then without help."""
    x.work()
    x.p.kill(), x.s.kill()
    x.lose()
    return x.standby_after_a_while()


@case("right")
def start_interrupted(x):
    """Somebody kills the server while it waits for the standby, and starts it again."""
    x.work()
    x.p.kill(), x.s.kill()
    x.lose()
    x.p.start()
    time.sleep(1.5)
    x.p.kill()
    x.s.start()
    x.p.start()
    return x.outcome()


@case("right")
def stopped_while_waiting(x):
    """Somebody stops the server properly while it waits for the standby. That was no proper end of recovery."""
    x.work()
    x.p.kill(), x.s.kill()
    known = x.p.list() if x.ours else {"checkpoint": [x.last], "start": 0}
    x.lose(x.p.next_record(known["checkpoint"][known["start"]]))
    x.p.start()
    x.p.stop_when("waiting for the standby")
    return x.standby_after_a_while()


@case("loss accepted")
def loss_accepted(x):
    """The owner decides to go on without the lost transactions. After that the next power failure is a normal one."""
    x.work()
    x.p.kill(), x.s.kill()
    x.lose()
    wait = {"pg_selfheal.startup_wait": 0}
    if x.p.start(**wait).ready(3):
        return "started without being told to"
    if x.ours:
        x.p.stop()
    if not x.p.start(ignore_missing_wal="on", **wait).ready():
        return "refused"
    if not x.p.said("WARNING:  the end of the WAL is missing"):
        return "started without a warning"
    x.p.kill()
    return "loss accepted" if x.p.machine_restarted().start(synchronous_standby_names="", **wait).ready() else "refused again"


@case("right")
def last_transaction_lost(x):
    """The disk forgot only what came after the last checkpoint, and the standby is off. Nothing on this server shows the loss."""
    x.work()
    x.p.kill(), x.s.kill()
    x.p.lose_wal(x.p.next_record(x.p.last_checkpoint()))
    x.p.machine_restarted()
    return x.standby_after_a_while()


@case("loss accepted")
def started_without_asking(x):
    """The same, but the standby will not come back. The owner tells the waiting server to go on."""
    x.work()
    x.p.kill(), x.s.kill()
    x.p.lose_wal(x.p.next_record(x.p.last_checkpoint()))
    if x.p.machine_restarted().start().ready(3):
        return "started without being told to"
    x.p.configure(**{"pg_selfheal.fetch_wal": "off"})
    x.p.reload()
    return "loss accepted" if x.p.ready() and x.p.said("WARNING:  not asking the standby") else "does not start"


@case("refused")
def fetched_wal_lost_again(x):
    """The power fails a second time, right after the standby has sent the missing WAL. Now the standby is gone."""
    x.work()
    x.p.kill()
    x.lose()
    x.p.start()
    if (first := x.outcome()) != "right":
        return first
    x.p.kill(), x.s.kill()
    x.p.lose_wal(x.last)
    x.p.machine_restarted()
    alone = {"pg_selfheal.startup_wait": 0, "synchronous_standby_names": ""}
    x.p.start(**alone)
    return x.outcome(**alone)


@case("right")
def standby_far_behind(x):
    """The standby has received 200 MB of WAL that it has not replayed yet."""
    x.p.options["max_wal_size"] = "1GB"     # no checkpoint in the middle of the 200 MB
    x.up()
    # A standby that restarts with a commit it has not replayed yet waits an hour for it, and PostgreSQL does not ask for new WAL before that.
    x.p.sql("SET synchronous_commit = remote_apply; INSERT INTO t VALUES (0, 'replayed')")
    x.s.stop()
    x.s.start(recovery_min_apply_delay="1h").ready()
    x.work()
    x.p.sql("SELECT count(pg_logical_emit_message(false, 'x', repeat('x', 1000000))) FROM generate_series(1, 200); INSERT INTO t VALUES (0, 'very last')")
    x.before = x.p.content()
    x.p.kill()
    x.lose()
    if not x.p.start(**{"pg_selfheal.timeout": 300}).ready(30):
        return "does not get the WAL"
    x.s.stop()
    x.s.start()
    return x.outcome()


@case("right")
def old_wal_removed_by_hand(x):
    """Somebody has removed all WAL from before the last checkpoint, and then the machine was restarted."""
    x.up()
    x.table = x.p.data / x.p.sql("SELECT pg_relation_filepath('t')")
    for n, letter in enumerate("abc"):
        x.step(f"UPDATE t SET pad = '{letter}' WHERE g % {n + 3} = 0; SELECT pg_switch_wal()")
        if n == 0:
            x.settle()
    x.p.sql("INSERT INTO t VALUES (0, 'last')")
    x.before = x.p.content()
    x.p.kill()
    x.p.has_older_start()
    x.p.remove_wal_before(x.last)
    x.p.machine_restarted().start()
    if x.ours and x.p.ready() is not False:
        return "started without asking"
    if x.ours and not x.p.said("set \"crash_recovery_margin\" to 0"):
        return "gave no way out"
    margin = {"crash_recovery_margin": 0}
    x.p.start(**margin)
    return x.outcome(**margin)


@case("refused")
def standby_was_promoted(x):
    """The standby has become the primary. A second one would accept different transactions."""
    x.work()
    x.p.kill()
    x.s.promote()
    x.lose()
    x.p.start()
    return x.outcome()


@case("refused")
def standby_removed_the_wal(x):
    """The standby is there, but the missing WAL is not."""
    x.work()
    x.p.kill()
    x.lose()
    x.s.wal(x.last)[0].rename(x.dir / "removed")
    x.p.start()
    return x.outcome()


@case("refused")
def checkpoint_without_the_standby(x):
    """The last checkpoint ran while the standby was away, so pages can have changes that no WAL has any more."""
    x.work()
    x.s.kill()
    end = lsn(x.p.sql("SELECT pg_current_wal_lsn()"))
    x.p.sql("SET synchronous_commit = local; UPDATE t SET pad = 'd' WHERE g % 11 = 0")
    x.p.checkpoint()
    x.p.kill()
    x.p.lose_wal(end)
    x.p.machine_restarted()
    x.s.start()
    x.p.start()
    return x.outcome()


@case("right, with a warning")
def one_of_several_standbys(x):
    """Any of two standbys can confirm a commit, but only one is asked for the missing WAL."""
    x.p.options["synchronous_standby_names"] = "ANY 1 (walreceiver, another)"
    x.work()
    x.p.kill()
    x.lose()
    x.p.start()
    return x.outcome() + (", with a warning" if x.p.said("WARNING:  another standby may have") else "")


@case("right")
def second_power_failure(x):
    """The power fails again right after recovery. The disk forgets the last checkpoint, but pg_control knows it."""
    x.work()
    x.p.kill()
    x.lose()
    x.p.start().ready()
    x.s.kill()
    if x.ours:
        x.p.sql("SELECT 1")
    x.p.kill()
    x.p.lose_wal(lsn(subprocess.run([x.bin / "pg_controldata", x.p.data], capture_output=True, text=True, env=ENV).stdout.split("REDO location:")[1].split()[0]))
    x.p.machine_restarted()
    x.s.start()
    x.p.start()
    return x.outcome()


@case("right")
def old_primary_becomes_standby(x):
    """The standby was promoted. The old primary has lost WAL and becomes its standby."""
    x.work()
    x.p.kill()
    x.s.promote()
    x.s.sql("INSERT INTO t VALUES (1, 'by the new primary')")
    x.lose()
    (x.p.data / "standby.signal").touch()
    x.p.start(primary_conninfo=f"host={x.dir} port=5433 user=postgres", synchronous_standby_names="")
    return "right" if x.p.ready() and x.same() else "does not follow"


@case("right")
def pg_control_lost_then_becomes_standby(x):
    """pg_control still shows an older shutdown, the standby was promoted, and the old primary follows it. It must not show
    its data before replay has passed every change that is on its disk."""
    x.up()
    x.p.stop()
    old = (x.p.data / "global/pg_control").read_bytes()
    x.p.start().ready()
    x.work()
    x.p.kill()
    x.lose()
    (x.p.data / "global/pg_control").write_bytes(old)
    x.s.promote()
    x.s.sql("INSERT INTO t VALUES (1, 'by the new primary')")
    (x.p.machine_restarted().data / "standby.signal").touch()
    x.p.start(primary_conninfo=f"host={x.dir} port=5433 user=postgres", synchronous_standby_names="")
    if not (x.p.ready() and x.same()):
        return "does not follow"
    reached = re.findall("consistent recovery state reached at ([0-9A-F/]+)", x.p.log.read_text(errors="replace"))
    return "right" if lsn(reached[-1]) >= x.old else "shows its data too early"


@case("right")
def standby_lost_state_file(x):
    """The disk of the standby has lost the progress of replication origins. The standby starts, is killed, and starts again."""
    x.up()
    x.p.sql("SELECT pg_replication_origin_create('o'); SELECT pg_replication_origin_advance('o', '0/ABCDEF')")
    x.work()
    x.s.sql("CHECKPOINT")
    x.s.kill()
    x.s.lose_content("pg_logical/replorigin_checkpoint")
    x.s.machine_restarted().start()
    if not x.s.ready():
        return "refused"
    x.p.sql("CREATE TABLE gone (); DROP TABLE gone; INSERT INTO t VALUES (0, 'after')")   # the DROP makes it write pg_control
    if not x.same():
        return "does not follow"
    x.s.kill()
    x.s.start()
    return "right" if x.s.ready() and x.same() else "refused at the second start"


@case("right")
def planned_switchover(x):
    """The primary was stopped properly and the standby promoted. After a restart of its machine the old primary follows."""
    x.work()
    x.p.stop()
    x.s.promote()
    x.s.sql("INSERT INTO t VALUES (1, 'by the new primary')")
    (x.p.machine_restarted().data / "standby.signal").touch()
    x.p.start(primary_conninfo=f"host={x.dir} port=5433 user=postgres", synchronous_standby_names="")
    return "right" if x.p.ready() and x.same() else "does not follow"


@case("right")
def stopped_then_becomes_standby(x):
    """The old primary was stopped while it waited for the standby. The standby was promoted, and the old primary follows it."""
    x.work()
    x.p.kill(), x.s.kill()
    x.lose()
    x.p.start()
    x.p.stop_when("waiting for the standby")
    x.s.start().ready()
    x.s.promote()
    x.s.sql("INSERT INTO t VALUES (1, 'by the new primary')")
    (x.p.data / "standby.signal").touch()
    x.p.start(primary_conninfo=f"host={x.dir} port=5433 user=postgres", synchronous_standby_names="")
    return "right" if x.p.ready() and x.same() else "does not follow"


@case("refused")
def old_primary_went_another_way(x):
    """The same, but the old primary wrote pages after the point where the new one was promoted."""
    x.work()
    x.s.kill()
    end = lsn(x.p.sql("SELECT pg_current_wal_lsn()"))
    x.p.sql("SET synchronous_commit = local; UPDATE t SET pad = 'd' WHERE g % 11 = 0")
    x.p.checkpoint()
    x.p.kill()
    x.s.start().ready()
    x.s.promote()
    x.s.sql("INSERT INTO t VALUES (1, 'by the new primary')")
    x.p.lose_wal(end)
    x.p.machine_restarted()
    (x.p.data / "standby.signal").touch()
    follow = dict(primary_conninfo=f"host={x.dir} port=5433 user=postgres", synchronous_standby_names="")
    x.p.start(**follow)
    ready = x.p.ready(8)
    if ready:
        return "right" if x.same() else "wrong"
    if ready is None:
        return "refused"        # waits for WAL that nobody has, and accepts no connections
    return "refused" if not x.p.start(**follow).ready(8) else "refused, then started"


@case("refused")
def prepared_transaction_lost_at_shutdown(x):
    """After a proper shutdown no WAL is read, so nothing can replace the damaged file of a prepared transaction."""
    x.up()
    x.p.sql("BEGIN; INSERT INTO t VALUES (-5, 'x'); PREPARE TRANSACTION 'x'")
    x.p.stop()
    x.p.lose_content(next((x.p.data / "pg_twophase").iterdir()).relative_to(x.p.data))
    x.p.machine_restarted().start()
    return x.outcome()


@case("refused")
def prepared_transaction_lost_long_ago(x):
    """The damaged file is older than the WAL that recovery reads."""
    x.up()
    x.p.sql("BEGIN; INSERT INTO t VALUES (-5, 'x'); PREPARE TRANSACTION 'x'")
    x.work()
    x.p.kill()
    x.p.lose_content(next((x.p.data / "pg_twophase").iterdir()).relative_to(x.p.data))
    x.p.machine_restarted().start()
    return x.outcome()


@case("refused")
def replication_progress_lost_at_shutdown(x):
    """The same for the file with the progress of replication origins."""
    x.up()
    x.p.sql("SELECT pg_replication_origin_create('o'); SELECT pg_replication_origin_advance('o', '0/ABC')")
    x.p.stop()
    x.p.lose_content("pg_logical/replorigin_checkpoint")
    x.p.machine_restarted().start()
    return x.outcome()


PROGRESS = "SELECT string_agg(pg_replication_origin_progress(roname, false)::text, ' ' ORDER BY roname) FROM pg_replication_origin"


@case("right")
def replication_progress_lost_after_start(x):
    """The first checkpoint after a start replaces that file, and the disk forgets the new content."""
    x.up()
    x.p.sql("SELECT pg_replication_origin_create('o'), pg_replication_origin_create('quiet'); SELECT pg_replication_origin_advance('o', '0/ABC'), pg_replication_origin_advance('quiet', '0/77')")
    x.p.stop()
    x.p.start().ready()
    x.p.sql("SELECT pg_replication_origin_advance('o', '0/DEF')")
    x.before = x.p.content()
    x.p.kill()
    x.p.lose_content("pg_logical/replorigin_checkpoint")
    x.p.machine_restarted().start()
    result = x.outcome()
    return result if result != "right" or x.p.sql(PROGRESS) == "0/00000DEF 0/00000077" else "wrong progress"


@case("right")
def state_files_lost(x):
    """Files of a prepared transaction, of two slots and of the origins are empty. The commit status, WAL and pages are lost too."""
    p = x.p
    state = lambda: (p.sql(PROGRESS), p.sql("SELECT slot_name, restart_lsn IS NOT NULL FROM pg_replication_slots ORDER BY 1"), p.sql("SELECT gid FROM pg_prepared_xacts ORDER BY 1"))
    x.up()
    p.sql("SELECT pg_replication_origin_create('o'), pg_replication_origin_create('quiet'); SELECT pg_replication_origin_advance('o', '0/ABC'), pg_replication_origin_advance('quiet', '0/77')")
    p.sql("SELECT pg_create_physical_replication_slot('ps', true); SELECT pg_create_logical_replication_slot('ls', 'test_decoding')")
    p.sql("BEGIN; INSERT INTO t VALUES (-5, 'g1'); PREPARE TRANSACTION 'g1'")
    x.work()
    for n in ("DEF", "F00"):
        p.sql(f"SELECT pg_replication_origin_advance('o', '0/{n}'); INSERT INTO t VALUES (-7, '{n}'); SELECT pg_replication_slot_advance('ps', pg_current_wal_lsn()); SELECT count(*) FROM pg_logical_slot_get_changes('ls', NULL, NULL)")
        if n == "F00":      # 33,000 transaction ids later, so that their status is on the second page of pg_xact
            p.sql("CREATE TABLE many (i int); DO $$BEGIN FOR i IN 1..33000 LOOP BEGIN INSERT INTO many VALUES (i); EXCEPTION WHEN division_by_zero THEN END; END LOOP; END$$")
            p.sql("BEGIN; INSERT INTO t VALUES (-6, 'g2'); PREPARE TRANSACTION 'g2'")
            p.sql("BEGIN; INSERT INTO t VALUES (-8, 'g3'); PREPARE TRANSACTION 'g3'")
        x.step("SELECT 1")
    x.before, known = p.content(), state()
    p.kill()
    x.lose()
    newest = max((p.data / "pg_twophase").iterdir()).relative_to(p.data)
    for name in ("pg_logical/replorigin_checkpoint", "pg_replslot/ps/state", "pg_replslot/ls/state", newest):
        p.lose_content(name)
    status = p.data / "pg_xact/0000"
    status.write_bytes(status.read_bytes()[:PAGE])
    p.start()
    result = x.outcome()
    if result != "right":
        return result
    if state() != known:
        return f"state differs: {known} {state()}"
    for gid in ("g1", "g2", "g3"):
        p.sql(f"COMMIT PREPARED '{gid}'")
    return "right" if p.sql("SELECT count(*) FROM t WHERE g IN (-5, -6, -8)") == "3" else "a prepared transaction differs"


@case("right")
def old_records_in_a_recycled_file(x):
    """Behind the end of the WAL the standby has old bytes that look like a record. The primary comes back after a planned stop."""
    x.work()
    x.p.stop()
    x.s.sql("SELECT 1")
    end = lsn(x.s.sql("SELECT pg_last_wal_receive_lsn()"))
    x.s.kill()
    dump = subprocess.run([x.bin / "pg_waldump", "-p", x.s.data / "pg_wal", "-s", f"{x.old >> 32:X}/{x.old & 0xFFFFFFFF:X}"], capture_output=True, text=True, env=ENV).stdout
    room = PAGE - end % PAGE
    for size, at in re.findall(r"len \(rec/tot\): +\d+/ +(\d+),.*?lsn: ([0-9A-F]+/[0-9A-F]+)", dump):
        size, at = int(size), lsn(at)
        if size <= room and at % PAGE + size <= PAGE and at % PAGE > 40:
            f, offset = x.s.wal(at)
            record = f.read_bytes()[offset:offset + size]
            f, offset = x.s.wal(end)
            raw = bytearray(f.read_bytes())
            raw[offset:offset + size] = record
            f.write_bytes(raw)
            break
    else:
        raise RuntimeError("found no record that fits")
    x.s.start().ready()
    x.p.machine_restarted().start()
    return x.outcome()


@case("right")
def standby_lost_its_wal(x):
    """The machine of the standby failed, and its disk forgot the WAL of every checkpoint that it could start from."""
    x.work()
    x.s.sql("CHECKPOINT")
    x.s.kill()
    x.s.lose_wal(x.s.list()["redo"][0] if x.ours else x.last)
    x.s.machine_restarted().start()
    return x.outcome()


@case("right")
def old_copy_started(x):
    """A copy of the data directory is started to look at its content, while the original goes on. The owner has to say so."""
    x.work()
    x.p.kill()
    copy = Node(x, "copy", 5434, dict(x.p.options))
    subprocess.run(["cp", "-a", x.p.data, copy.data], check=True)
    x.p.start().ready()
    x.p.sql("INSERT INTO t VALUES (2, 'after the copy')")
    copy.machine_restarted()
    if x.ours and copy.start().ready() is not False:
        return "started without asking"
    if not copy.start(**{"pg_selfheal.fetch_wal": "off"}).ready():
        return "refused"
    found = copy.content()
    copy.kill()
    return "right" if found == x.before else "the copy ran past its end"


@case("right")
def moved_to_another_disk(x):
    """After the power failure somebody copies what is left to a new disk and starts it there. The owner has to say so."""
    x.work()
    x.p.kill()
    x.lose()
    subprocess.run(["cp", "-a", x.p.data, x.dir / "new"], check=True)
    shutil.rmtree(x.p.data)
    (x.dir / "new").rename(x.p.data)
    if x.ours and x.p.start().ready() is not False:
        return "started without asking"
    x.p.start(**{"pg_selfheal.fetch_wal": "on"})
    return x.outcome(**{"pg_selfheal.fetch_wal": "on"})


@case("right")
def backup_with_checkpoints(x):
    """A base backup during which checkpoints ran. The power fails after the first restartpoint of the new standby."""
    x.up()
    new = Node(x, "new", 5434, {k: v for k, v in x.s.options.items()})
    new.options["max_wal_size"] = "32MB"
    much = "SET synchronous_commit = local; SELECT count(pg_logical_emit_message(false, 'x', repeat('x', 1000000))) FROM generate_series(1, 120);"
    label = x.p.sql(f"""SELECT pg_backup_start('b', true) \\g /dev/null
\\! cp -a {x.p.data} {new.data}
UPDATE t SET pad = 'a' WHERE g % 3 = 0; CHECKPOINT; {much} UPDATE t SET pad = 'b' WHERE g % 5 = 0; {much} CHECKPOINT; UPDATE t SET pad = 'c' WHERE g % 7 = 0;
\\! cp {x.p.data}/global/pg_control {new.data}/global/pg_control
SELECT '@' || labelfile FROM pg_backup_stop(false)""").split("@")[1]
    (new.data / "backup_label").write_text(label)
    (new.data / "standby.signal").touch()
    (new.data / "postmaster.pid").unlink()
    new.start()
    while new.proc.poll() is None and not new.said("recovery restart point at"):
        time.sleep(0.002)
    new.kill()
    new.machine_restarted().start()
    if not new.ready(30):
        return "refused"
    end = time.time() + 10
    while time.time() < end and new.content() != x.p.content():
        time.sleep(0.1)
    result = "right" if new.content() == x.p.content() else "wrong"
    new.kill()
    return result


def database(x):
    """A database that ALTER DATABASE can move. Returns a function that shows its content and tablespace."""
    x.up()
    x.p.sql("CREATE TABLESPACE ts LOCATION ''")
    x.p.sql("CREATE DATABASE m")
    x.p.sql("CREATE TABLE x AS SELECT g FROM generate_series(1, 50000) g", "m")
    return lambda: x.p.sql("SELECT sum(g), (SELECT count(*) > 400 FROM pg_class), (SELECT spcname FROM pg_database d JOIN pg_tablespace s ON s.oid = dattablespace WHERE datname = 'm') FROM x", "m")


def start_move(x):
    """Returns after the second checkpoint of ALTER DATABASE. Our build then waits until the copy is safe from a power failure."""
    done = lambda: x.p.log.read_text(errors="replace").count("checkpoint complete")
    before = done()
    move = subprocess.Popen([x.bin / "psql", "-Xq", "-h", x.dir, "-U", "postgres", "-p", "5432", "-c", "ALTER DATABASE m SET TABLESPACE ts"], env=ENV, stderr=subprocess.DEVNULL)
    while done() < before + 2 and move.poll() is None:
        time.sleep(0.02)
    time.sleep(0.3)
    return move


@case("right")
def move_canceled(x):
    """ALTER DATABASE SET TABLESPACE is canceled while it waits. The database stays where it was, and can be moved later."""
    show = database(x)
    if x.ours:
        move = start_move(x)
        x.p.sql("SELECT pg_cancel_backend(pid) FROM pg_stat_activity WHERE query LIKE 'ALTER DATABASE%'")
        if move.wait() == 0:
            return "was not canceled"
        if show() != "1250025000|t|pg_default":
            return f"after the cancel: {show()}"
    x.p.sql("ALTER DATABASE m SET TABLESPACE ts")
    there = show()
    x.p.sql("ALTER DATABASE m SET TABLESPACE pg_default")
    return "right" if (there, show()) == ("1250025000|t|ts", "1250025000|t|pg_default") else f"{there} {show()}"


@case("right")
def power_failure_during_move(x):
    """The power fails while the database exists in both tablespaces."""
    show = database(x)
    move = start_move(x)
    x.before = x.p.content()
    x.p.kill()
    move.wait()
    x.p.machine_restarted().start()
    result = x.outcome()
    return result if result != "right" or show().startswith("1250025000|t|") else show()


@case("right")
def power_failure_after_move(x):
    """The power fails right after the move. Recovery must not copy from the old directory, which is gone."""
    show = database(x)
    x.p.sql("ALTER DATABASE m SET TABLESPACE ts")
    x.before = x.p.content()
    x.p.kill()
    x.p.machine_restarted().start()
    result = x.outcome()
    return result if result != "right" or show() == "1250025000|t|ts" else show()


@case("right")
def planned_restart(x):
    """The machine was restarted after a proper shutdown."""
    x.work()
    x.p.stop()
    x.p.machine_restarted().start()
    return x.outcome()


@case("right")
def planned_restart_without_standby(x):
    """The same while the standby is off. The server cannot know that nothing is missing. It waits for the time that the owner
    has set, starts, and says that it could not ask."""
    x.work()
    x.s.kill()
    x.p.stop()
    began = time.time()
    x.p.machine_restarted().start(**{"pg_selfheal.startup_wait": 2}).ready()
    took = time.time() - began
    if x.ours and not x.p.said("WARNING:  could not ask the standby"):
        return "started without a word"
    x.s.start()
    result = x.outcome()
    return result if took < 15 else f"{result}, after {took:.0f} s"


# Findings of the third review

def fail_over_to_primary(x):
    """Makes the primary one that was promoted a moment ago, so that both servers have come to a new timeline."""
    x.s.options["bgwriter_lru_maxpages"] = 0        # so that the standby does not write pages, and could start before the switch
    x.up()
    x.p.stop()
    (x.p.data / "recovery.signal").touch()
    x.p.start(restore_command="false").ready()
    x.p.promote()
    x.p.tli = x.s.tli = 2
    x.p.sql("INSERT INTO t VALUES (0, 'on the new timeline')")


@case("right")
def after_a_failover(x):
    """The primary was promoted some time ago, and both servers are on the new timeline."""
    fail_over_to_primary(x)
    x.work()
    x.p.kill()
    x.lose()
    x.p.start()
    return x.outcome()


@case("right")
def standby_behind_the_failover(x):
    """The same, but only the last transaction is lost, and the standby was started too. It has not replayed the switch to the
    new timeline when it is asked."""
    fail_over_to_primary(x)
    x.work()
    x.p.kill(), x.s.kill()
    x.p.lose_wal(x.p.next_record(x.p.last_checkpoint()))
    x.p.machine_restarted()
    x.s.start(recovery_min_apply_delay="1h").ready()
    if x.s.sql("SELECT count(*) FROM t WHERE pad = 'on the new timeline'") != "0":
        raise RuntimeError("the standby has replayed too much for this test")
    if not x.p.start().ready():
        return "does not start"
    x.s.stop()
    x.s.start()
    return x.outcome()


@case("loss reported")
def another_standby_confirmed(x):
    """With "*" any standby can confirm. The one that is asked was off when the last row was confirmed by another one."""
    x.up()
    other = Node(x, "other", 5434, dict(x.s.options))
    subprocess.run(["cp", "-a", Path(x.dir).parent / "template", other.data], check=True)
    (other.data / "standby.signal").touch()
    other.start().ready()
    while x.p.sql("SELECT count(*) FROM pg_stat_replication WHERE state = 'streaming'") != "2":
        time.sleep(0.05)
    x.work()
    x.s.kill()
    end = lsn(x.p.sql("SELECT pg_current_wal_lsn()"))
    x.p.sql("INSERT INTO t VALUES (4, 'only the other standby has it')")
    x.p.kill()
    x.p.lose_wal(end)
    x.s.start().ready()
    ready = x.p.machine_restarted().start().ready()
    other.kill()
    if not ready:
        return "does not start"
    if x.p.content() != x.before:
        return "something else is wrong"
    return "loss reported" if x.p.said("WARNING:  another standby may have") else "wrong"


def forget_everything_since_start(x):
    """The disk of the primary goes back to what it was when the server was stopped the last time."""
    x.up()
    x.p.stop()
    old = x.dir / "old"
    x.p.data.rename(old)
    subprocess.run(["cp", "-a", old, x.p.data], check=True)
    x.p.start().ready()
    x.work()
    x.p.kill(), x.s.kill()
    shutil.rmtree(x.p.data)
    old.rename(x.p.data)
    x.p.machine_restarted()


@case("right")
def everything_since_start_lost(x):
    """pg_control, WAL and pages are those of the last proper shutdown. The standby needs three seconds longer to start."""
    forget_everything_since_start(x)
    x.p.start()
    time.sleep(3)
    x.s.start()
    return x.outcome()


@case("loss reported")
def everything_since_start_lost_alone(x):
    """The same, but the standby does not come. This looks like a planned restart, so the server starts, but not without a word."""
    forget_everything_since_start(x)
    if not x.p.start(**{"pg_selfheal.startup_wait": 2}).ready():
        return "does not start"
    return "loss reported" if x.p.said("WARNING:  could not ask the standby") and x.p.said("transactions are missing") else "wrong"


def rewind(x):
    """pg_rewind makes the old primary a standby of the new one."""
    x.p.configure(**x.p.settings())
    r = subprocess.run([x.bin / "pg_rewind", "-D", x.p.data, "--source-server", f"host={x.dir} port=5433 user=postgres dbname=postgres"],
                       capture_output=True, text=True, env=ENV, timeout=60)
    (x.p.log.parent / "rewind.log").write_text(r.stdout + r.stderr)
    if r.returncode:
        return "pg_rewind fails"
    (x.p.data / "standby.signal").touch()
    x.p.start(primary_conninfo=f"host={x.dir} port=5433 user=postgres", synchronous_standby_names="")
    return "right" if x.p.ready() and x.same() else "does not follow"


@case("right")
def pg_rewind_after_power_failure(x):
    """The standby was promoted. The old primary has a transaction that the standby never got, so it needs pg_rewind."""
    x.work()
    x.s.kill()
    x.p.sql("SET synchronous_commit = local; INSERT INTO t VALUES (3, 'nobody else has it')")
    x.p.kill()
    x.s.start().ready()
    x.s.promote()
    x.s.sql("INSERT INTO t VALUES (1, 'by the new primary')")
    x.p.machine_restarted()
    return rewind(x)


@case("right")
def pg_rewind_after_lost_wal(x):
    """The standby was promoted, and the disk of the old primary has forgotten WAL from before that."""
    x.work()
    x.p.kill()
    x.s.promote()
    x.s.sql("INSERT INTO t VALUES (1, 'by the new primary')")
    x.lose()
    return rewind(x)


@case("right")
def restore_to_a_point(x):
    """A backup of the stopped server is restored on another machine. The newer WAL is copied into it, and recovery has to stop
    where the owner says: at a restore point, or at once."""
    x.up()
    x.p.stop()
    copies = [Node(x, name, port, {**x.p.options, "synchronous_standby_names": ""}) for name, port in (("point", 5434), ("at_once", 5435))]
    for copy in copies:
        subprocess.run(["cp", "-a", x.p.data, copy.data], check=True)
    x.p.start().ready()
    old = x.p.content()
    x.p.sql("INSERT INTO t VALUES (1, 'wanted')")
    x.p.sql("SELECT pg_create_restore_point('here')")
    wanted = x.p.content()
    x.p.sql("INSERT INTO t VALUES (2, 'not wanted')")
    x.p.sql("SELECT pg_switch_wal()")
    for copy, target, content in zip(copies, ({"recovery_target_name": "here"}, {"recovery_target": "immediate"}), (wanted, old)):
        for f in (x.p.data / "pg_wal").glob("00000001*"):
            shutil.copy(f, copy.data / "pg_wal")
        (copy.data / "recovery.signal").touch()
        ready = copy.machine_restarted().start(restore_command="false", recovery_target_action="promote", **target).recovered()
        found = copy.content() if ready else None
        copy.kill()
        if not ready:
            return f"{copy.name}: does not start"
        if found != content:
            return f"{copy.name}: stops at the wrong place"
    return "right"


@case("right")
def restore_from_the_archive(x):
    """The same backup, and the newer WAL is only in the archive. PostgreSQL recovers without a complaint."""
    x.up()
    x.p.stop()
    copy = Node(x, "copy", 5434, {**x.p.options, "synchronous_standby_names": ""})
    subprocess.run(["cp", "-a", x.p.data, copy.data], check=True)
    x.p.start().ready()
    x.p.sql("INSERT INTO t VALUES (1, 'newer')")
    x.p.sql("SELECT pg_switch_wal()")
    x.p.stop()
    archive = x.dir / "archive"
    (copy.data / "pg_wal").rename(archive)
    (copy.data / "pg_wal").mkdir()
    for f in (x.p.data / "pg_wal").glob("00000001*"):
        shutil.copy(f, archive)
    x.p.start().ready()
    (copy.data / "recovery.signal").touch()
    if not copy.machine_restarted().start(restore_command=f"cp {archive}/%f %p").recovered():
        return "does not start"
    found = copy.content()
    copy.kill()
    if found != x.p.content():
        return "wrong"
    return "right" if not copy.said("invalid checkpoint record|older than the WAL") else "right, with a false complaint"


@case("refused")
def archive_out_of_reach(x):
    """WAL is only in an archive that does not answer. The server must say what it misses, as PostgreSQL does."""
    x.work()
    x.p.kill()
    for f in (x.p.data / "pg_wal").glob("00000001*"):
        f.unlink()
    (x.p.data / "recovery.signal").touch()
    x.p.machine_restarted()
    reach = dict(restore_command="false", synchronous_standby_names="")
    x.p.start(**reach)
    result = x.outcome(**reach)
    return result if x.p.said("could not locate a valid checkpoint record") else f"{result}, for another reason"


def rows_in_a_long_transaction(x):
    """Opens a transaction with so many subtransactions that a standby cannot answer queries when it starts in the middle."""
    x.p.sql("CREATE TABLE many (i int)")
    session = subprocess.Popen([x.bin / "psql", "-XAtq", "-h", x.dir, "-p", "5432", "-U", "postgres"], env=ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    session.stdin.write("BEGIN; DO $$BEGIN FOR i IN 1..100 LOOP BEGIN INSERT INTO many VALUES (i); EXCEPTION WHEN division_by_zero THEN END; END LOOP; END$$; SELECT 'open';\n")
    session.stdin.flush()
    session.stdout.readline()
    return session


@case("right")
def standby_needs_the_primary(x):
    """Both machines fail during a transaction with 100 subtransactions. The standby has all WAL, but it cannot answer queries
    before the primary runs again."""
    x.up()
    session = rows_in_a_long_transaction(x)
    opened, start = lsn(x.p.sql("SELECT pg_current_wal_lsn()")), 0
    while start < opened:  # until the standby would start in the middle of the transaction
        redo = x.p.checkpoint()
        while lsn(x.s.sql("SELECT pg_last_wal_replay_lsn()")) < lsn(x.p.sql("SELECT pg_current_wal_lsn()")):
            time.sleep(0.05)
        x.s.sql("CHECKPOINT")
        start = x.s.list()["redo"][x.s.list()["start"]] if x.ours else redo
        time.sleep(0.2)
    x.p.sql("INSERT INTO t VALUES (0, 'last')")
    x.before = x.p.content()
    x.p.kill(), x.s.kill()
    session.kill()
    x.s.machine_restarted().start()
    x.p.machine_restarted().start()
    result = x.outcome()
    if not x.s.said("snapshot is not yet ready"):
        return f"{result}, but the standby was open" if x.ours else result
    return result


@case("right")
def standby_that_answers_nobody(x):
    """The owner has set hot_standby = off, so the standby will never tell what it has."""
    x.work()
    x.p.kill(), x.s.kill()
    x.s.machine_restarted().start(hot_standby="off")
    if not x.p.machine_restarted().start().ready():
        return "does not start"
    x.s.stop()
    x.s.start()
    return x.outcome()


@case("right")
def standby_lost_more(x):
    """Both machines fail. The primary has lost nothing, but the standby needs WAL from it before it can answer."""
    x.work()
    x.s.sql("CHECKPOINT")
    x.p.kill(), x.s.kill()
    x.s.lose_wal(x.s.list()["redo"][0] + 8192 if x.ours else x.old)
    x.s.machine_restarted().start()
    x.p.machine_restarted().start()
    return x.outcome()


@case("right")
def connection_hangs(x):
    """The standby accepts the connection and then its machine stops, so there is never an answer nor an error. After that it
    comes back. The owner lets the primary wait as long as it takes."""
    x.work()
    x.p.kill(), x.s.kill()
    x.lose()
    door = x.dir / ".s.PGSQL.5433"
    door.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(door))
        listener.listen(1)
        listener.settimeout(5)
        x.p.start(**{"pg_selfheal.startup_wait": -1})
        try:
            dead = listener.accept()[0]
        except TimeoutError:
            dead = None
    door.unlink()
    x.s.start()
    result = x.outcome(90)
    if dead:
        dead.close()
    return result


@case("right")
def old_wal_of_standby_removed_by_hand(x):
    """Somebody has removed all WAL from before the last restartpoint of the standby, the primary has none of it either, and the
    machine of the standby was restarted."""
    x.up()
    x.table = x.p.data / x.p.sql("SELECT pg_relation_filepath('t')")
    for n, letter in enumerate("abc"):
        x.step(f"UPDATE t SET pad = '{letter}' WHERE g % {n + 3} = 0; SELECT pg_switch_wal()")
        while lsn(x.s.sql("SELECT pg_last_wal_replay_lsn()")) < lsn(x.p.sql("SELECT pg_current_wal_lsn()")):
            time.sleep(0.05)
        x.s.sql("CHECKPOINT")
        while x.ours and n == 0 and not 0 < x.s.list()["start"] == x.s.list()["n"] - 1:
            time.sleep(0.05)
    x.p.sql("INSERT INTO t VALUES (0, 'last')")
    x.before = x.p.content()
    x.s.kill()
    x.s.has_older_start()
    x.s.remove_wal_before(x.last), x.p.remove_wal_before(x.last)
    x.s.machine_restarted().start()
    if x.ours:
        if x.s.ready(4):
            return "started without asking"
        x.s.kill()
        if not x.s.said("set \"crash_recovery_margin\" to 0"):
            return "gave no way out"
        x.s.start(crash_recovery_margin=0)
    return x.outcome()


@case("loss accepted")
def source_emptied_while_waiting(x):
    """The owner takes the standby out of the configuration while the primary waits for it."""
    source = {"pg_selfheal.source": x.p.options.pop("pg_selfheal.source")}
    if x.ours:
        x.p.configure(**source)
    x.work()
    x.p.kill(), x.s.kill()
    x.p.lose_wal(x.p.next_record(x.p.last_checkpoint()))
    if x.p.machine_restarted().start().ready(3):
        return "started without being told to"
    x.p.configure(**{"pg_selfheal.source": ""})
    x.p.reload()
    return "loss accepted" if x.p.ready() and x.p.said("WARNING:  not asking") else "started without a word"


@case("right")
def no_full_pages(x):
    """full_page_writes is off, and the disk has lost what it was told about pg_control and the integrity map since the last
    shutdown. All pages are there. Recovery has no reason to write them again, so the map must not call them wrong."""
    x.p.options["full_page_writes"] = "off"
    return pages_newer_than_the_map(x)


@case("right")
def full_pages_switched_off(x):
    """The same, but full_page_writes was switched off after the start."""
    return pages_newer_than_the_map(x, "ALTER SYSTEM SET full_page_writes = off; SELECT pg_reload_conf(), pg_sleep(1)")


def pages_newer_than_the_map(x, after_start="SELECT 1"):
    x.up()
    table = x.p.sql("SELECT pg_relation_filepath('t')")
    x.p.content()       # sets all hint bits. After a checkpoint each of them would write its whole page to WAL
    x.p.stop()
    lost = [x.p.data / "global/pg_control"]
    if x.ours:          # the first 64 blocks of a table are in a file that 1024 tables share
        rest = x.p.data / table.replace("base", "pg_integrity/1663", 1)
        lost += [rest, rest.with_name(f"small.{int(rest.name) // 1024}")]
    old = [f.read_bytes() for f in lost]
    x.p.start().ready()
    x.p.sql(after_start.split("; ")[0])
    x.p.sql(after_start.split("; ")[-1])
    x.p.sql("UPDATE t SET pad = 'a' WHERE g % 3 = 0")
    x.p.content()
    x.p.sql("CHECKPOINT")
    x.p.sql("INSERT INTO t VALUES (0, 'last')")
    x.before = x.p.content()
    x.p.kill(), x.s.kill()
    for f, content in zip(lost, old):
        f.write_bytes(content)
    alone = {"pg_selfheal.source": "", "synchronous_standby_names": ""}
    x.p.machine_restarted().start(**alone).ready()
    x.p.stop()          # so that the pages are read from disk
    x.p.start(**alone).ready()
    try:
        return "right" if x.p.content() == x.before else "wrong"
    except RuntimeError as e:
        return f"cannot be read: {e}"[:120]



@case("right")
def pages_wait_for_the_standby(x):
    """After a start the primary changes a table and makes a checkpoint, and the standby comes back later. No page may go to disk
    with changes that no standby has. If the power failed now, nobody could complete or undo them."""
    x.up()
    table = x.p.data / x.p.sql("SELECT pg_relation_filepath('t')")

    def newest_change():
        pages = table.read_bytes()
        return max(struct.unpack_from("<II", pages, i) for i in range(0, len(pages), 8192))
    x.p.stop(), x.s.stop()
    x.p.start().ready()
    old = newest_change()
    x.p.sql("SET synchronous_commit = local; UPDATE t SET pad = 'a' WHERE g % 3 = 0")
    checkpoint = subprocess.Popen([x.bin / "psql", "-XAtq", "-h", x.dir, "-U", "postgres", "-c", "CHECKPOINT"], env=ENV)
    time.sleep(2)
    early = newest_change() != old
    x.s.start()
    checkpoint.wait(30)
    x.before = x.p.content()
    if early:
        return "wrote pages that no standby had"
    if newest_change() == old or x.p.said("without the synchronous standbys"):
        return "did not wait for the standby"
    return x.outcome()


@case("right")
def pages_do_not_wait_for_ever(x):
    """The same, but the standby does not come. The checkpoint has to end, and the log says what happened."""
    x.up()
    x.p.stop(), x.s.stop()
    x.p.start().ready()
    x.p.sql("SET synchronous_commit = local; UPDATE t SET pad = 'a' WHERE g % 3 = 0")
    began = time.time()
    x.p.sql("CHECKPOINT")
    x.p.sql("SET synchronous_commit = local; UPDATE t SET pad = 'b' WHERE g % 3 = 0")
    again = time.time()
    x.p.sql("CHECKPOINT")
    if x.ours and not x.p.said("without the synchronous standbys"):
        return "wrote them without a word"
    if time.time() - again > 5 or again - began > 20:
        return f"waits too long, {again - began:.0f} s and {time.time() - again:.0f} s"
    x.s.start()
    x.before = x.p.content()
    return x.outcome()


def judge(a, name):
    want, run = CASES[name]
    began, x = time.time(), a.pair(a, name)
    try:
        found = run(x)
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        found = x.failure(e)
    finally:
        x.close()
    if found == want and not a.keep:
        shutil.rmtree(x.dir)
    return {"case": name, "what": run.__doc__, "wanted": want, "found": found, "seconds": round(time.time() - began, 1)}


def main(description=__doc__, pair=Pair, more="", out="recovery.json"):
    p = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--work", required=True, help="scratch directory, is overwritten")
    p.add_argument("--engine", required=True, help="bin directory of the build")
    p.add_argument("--name", default="ours")
    p.add_argument("--only", nargs="*", help="run these cases")
    p.add_argument("--parallel", type=int, default=10)
    p.add_argument("--keep", action="store_true", help="keep the data directories of cases that went well")
    a = p.parse_args()
    a.pair = pair
    a.ours = any((Path(a.engine).parent / "share").rglob("pg_selfheal.control"))
    for old in Path(a.work).iterdir():
        shutil.rmtree(old) if old.is_dir() else old.unlink()
    template = Path(a.work) / "template"
    subprocess.run([Path(a.engine) / "initdb", "-D", template, "-U", "postgres", "-A", "trust", "--no-sync"], check=True, env=ENV, stdout=subprocess.DEVNULL)
    a_dir = argparse.Namespace(dir=Path(a.work), bin=Path(a.engine), ours=a.ours)
    node = Node(a_dir, "template", 5432, {})
    node.start().ready()
    node.sql("CREATE TABLE t AS SELECT g, repeat('x', 100) pad FROM generate_series(1, 20000) g" + ("; CREATE EXTENSION pg_selfheal" if a.ours else "") + more)
    node.stop()
    with ThreadPoolExecutor(a.parallel) as pool:
        results = list(pool.map(lambda name: judge(a, name), a.only or CASES))
    for r in results:
        print(f"{'ok  ' if r['found'] == r['wanted'] else 'NOT '} {r['case']}: {r['found']} ({r['seconds']} s)" + ("" if r["found"] == r["wanted"] else f", wanted: {r['wanted']}"))
    bad = sum(r["found"] != r["wanted"] for r in results)
    (Path(a.work) / out).write_text(json.dumps({"engine": a.name, "cases": len(results), "as_wanted": len(results) - bad, "results": results}, indent=1))
    print(f"{len(results) - bad} of {len(results)} cases as wanted")
    sys.exit(bad > 0 and a.ours)


if __name__ == "__main__":
    main()
