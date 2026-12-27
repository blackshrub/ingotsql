#!/usr/bin/python3
"""Cuts the power of a whole machine and looks at what is left.

A virtual machine with a real Linux kernel and a real ext4 file system runs the database on a disk that this script
serves. The script keeps every write and every flush in order. Any moment of that recording can then be the moment the
power went out: what was flushed before it is on the disk, and of everything later a random part is lost, down to single
sectors. What is left has to recover and answer three questions. Is every confirmed transaction
there? Does every account agree with the journal? Is any healthy page called damaged?

A part of the disks (--mounted) is checked by a new virtual machine that mounts them. For the others e2fsck replays the
journal of the file system and debugfs copies the files out, which is much faster than an emulated processor.

With --lie N the disk also forgets writes that it had confirmed as flushed, going back N flushes. Alone no database can
keep every transaction then, and the question becomes whether it says so.

With --standby the machine also runs a synchronous standby, on a disk that tells the truth. After the cut both servers
start again from what their disks held at that moment. Two more questions follow: has the standby every confirmed
transaction, and does it have the same content as the primary after some more work?

One of the four clients prepares its transactions first and one records positions of another server, so files that hold
such state are at stake too. The checks commit all prepared transactions and compare the position with the data.
"""
import argparse, bisect, json, mmap, os, random, re, shutil, socket, struct, subprocess, sys, threading, time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIZE = 400 << 20
ALARM = "not the version|page verification failed|invalid page|zeroing out|starting a new integrity map|PANIC|FATAL.*(corrupt|invalid|could not)"
OPTIONS = ("-k /tmp -c listen_addresses= -c shared_buffers=2MB -c max_wal_size=8MB -c min_wal_size=4MB -c checkpoint_timeout=30s "
           "-c checkpoint_completion_target=0.3 -c bgwriter_delay=20ms -c autovacuum_naptime=1s -c max_connections=20 "
           "-c max_prepared_transactions=20 ")
PREPARED = 13  # so many transactions of client 3 can be prepared and not yet committed, see ledger.c
REMEDIES = {"wal_from_standby": "got it from the standby", "lost_files": "the disk has lost the content of file", "pages_from_standby": "with the copy of the standby"}
SETUP = """
CREATE EXTENSION pg_prewarm; CREATE EXTENSION amcheck;
CREATE TABLE account (id int PRIMARY KEY, balance bigint NOT NULL DEFAULT 0, pad text DEFAULT repeat('p', 60));
INSERT INTO account SELECT generate_series(1, 10064);
CREATE TABLE journal (client int, n int, a int, b int, amount bigint, PRIMARY KEY (client, n));
CREATE INDEX ON journal (a);
SELECT pg_replication_origin_create('o');
"""
CHURN = """
DROP TABLE IF EXISTS c; CREATE TABLE c (id int, pad text);
INSERT INTO c SELECT g, repeat('x', 200) FROM generate_series(1, 1000) g;
CREATE INDEX ON c (id);
DELETE FROM c WHERE id % 3 = 0 OR id > 300;
VACUUM c;
INSERT INTO c SELECT g, repeat('y', 300) FROM generate_series(1, 1000) g;
VACUUM FULL c;
REINDEX TABLE CONCURRENTLY c;
TRUNCATE c;
INSERT INTO c SELECT g, repeat('z', 100) FROM generate_series(1, 500) g;
DROP DATABASE IF EXISTS d; CREATE DATABASE d STRATEGY file_copy;
"""
CHECK = """
SET synchronous_commit = local;
SELECT format('COMMIT PREPARED %L', gid) FROM pg_prepared_xacts ORDER BY gid::int \\gexec
SELECT 'R origin_off ' || coalesce(pg_replication_origin_progress('o', false) - pg_lsn '0/0', 0) - (SELECT coalesce(max(n), 0) FROM journal WHERE client = 2);
SELECT 'R client ' || client || ' ' || max(n) || ' ' || count(*) FROM journal GROUP BY client;
SELECT 'R balance ' || sum(balance) FROM account;
SELECT 'R accounts_off ' || count(*) FROM account x LEFT JOIN (SELECT id, sum(v) AS v FROM
 (SELECT a AS id, -amount AS v FROM journal UNION ALL SELECT b, amount FROM journal) q GROUP BY id) j USING (id) WHERE x.balance <> coalesce(j.v, 0);
SELECT 'R index ' || count(*) FROM (SELECT bt_index_check(indexrelid, true) FROM pg_index WHERE indrelid IN ('account'::regclass, 'journal'::regclass)) x;
SELECT 'R pages ' || sum(pg_prewarm(c.oid, 'buffer', f)) FROM pg_class c, unnest('{main,vm}'::text[]) f
 WHERE c.relkind IN ('r', 'i', 't', 'm', 'S') AND c.relpersistence = 'p' AND pg_relation_size(c.oid, f) > 0;
"""
CONTENT = """SELECT (SELECT sum(hashtextextended(t::text, 0)) FROM account t), (SELECT sum(hashtextextended(t::text, 0)) FROM journal t)"""
AFTER = """SET synchronous_commit = local; CREATE TABLE after_cut AS SELECT g, repeat('a', 500) AS pad FROM generate_series(1, 4000) g; CHECKPOINT"""


def need(sock, n):
    parts = []
    while n:
        part = sock.recv(min(n, 1 << 20))
        if not part:
            raise ConnectionError
        parts.append(part)
        n -= len(part)
    return b"".join(parts)


class Disk:
    """Speaks the NBD protocol. Keeps (offset, data) for a write, None for a flush and (client, n) of a confirmed transaction.
    The writes of the standby and the confirmed transactions remember how long the first list was at that moment."""

    def __init__(self, images, path, lag=0):
        self.now, self.lag = {}, lag
        for name, image in images.items():
            with open(image, "rb") as f:
                self.now[name] = mmap.mmap(f.fileno(), SIZE, access=mmap.ACCESS_COPY)
        self.log, self.standby, self.confirmed, self.lock = [], [], [], threading.Lock()
        self.listener = socket.socket(socket.AF_UNIX)
        self.listener.bind(str(path))
        self.listener.listen(4)
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            threading.Thread(target=self.serve, args=(self.listener.accept()[0],), daemon=True).start()

    def serve(self, s):
        try:
            name = self.greet(s)
            while name:
                _, _, kind, handle, offset, length = struct.unpack(">IHHQQI", need(s, 28))
                answer = struct.pack(">IIQ", 0x67446698, 0, handle)
                if kind == 0:
                    answer += self.now[name][offset:offset + length] if name in self.now else bytes(length)
                elif kind == 1:
                    data = need(s, length)
                    with self.lock:
                        if name in self.now:
                            self.now[name][offset:offset + length] = data
                        if name == b"disk":
                            self.log.append((offset, data))
                        elif name == b"standby":
                            self.standby.append((len(self.log), offset, data))
                        else:
                            self.confirmed.append((len(self.log), *struct.unpack("<II", data[:8])))
                elif kind == 3 and name == b"disk":
                    with self.lock:
                        self.log.append(None)
                elif kind == 3:
                    time.sleep(self.lag)
                elif kind == 2:
                    return
                s.sendall(answer)
        except (ConnectionError, OSError):
            pass

    def greet(self, s):
        s.sendall(b"NBDMAGICIHAVEOPT" + struct.pack(">H", 3))
        need(s, 4)
        while True:
            _, option, length = struct.unpack(">8sII", need(s, 16))
            data = need(s, length)
            reply = lambda kind, body=b"": s.sendall(struct.pack(">QIII", 0x3E889045565A9, option, kind, len(body)) + body)
            if option in (6, 7):
                name = data[4:4 + struct.unpack(">I", data[:4])[0]]
                reply(3, struct.pack(">HQH", 0, SIZE if name in self.now else 1 << 20, 1 | 4))
                reply(1)
                if option == 7:
                    return name
            else:
                reply(1 if option == 2 else 0x80000001)
                if option == 2:
                    return None


def machine(a, mode, drives, cpus):
    tools = Path(a.tools)
    libs = f"{tools}/usr/lib/x86_64-linux-gnu:{tools}/lib/x86_64-linux-gnu"
    return subprocess.Popen(
        [tools / "usr/bin/qemu-system-x86_64", "-L", tools / "usr/share/qemu", "-L", tools / "usr/share/seabios", "-nodefaults", "-no-user-config",
         "-no-reboot", "-display", "none", "-serial", "stdio", "-accel", "tcg,thread=multi,tb-size=96", "-cpu", "max", "-smp", cpus, "-m", "700",
         "-kernel", a.kernel, "-initrd", f"{a.data}/initrd", "-append", f"console=ttyS0 quiet loglevel=1 panic=-1 random.trust_cpu=on mitigations=off nokaslr mode={mode}",
         *[x for d in drives for x in ("-drive", f"{d},format=raw,if=virtio")]],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={"LD_LIBRARY_PATH": libs, "PATH": "/usr/bin:/bin"})


def edit_control(control, at, new, old=None):
    """Changes what our build keeps in pg_control, behind the 312 bytes of PostgreSQL. With old, only if that is there now."""
    with open(control, "r+b") as f:
        f.seek(312)
        ours = bytearray(f.read(184))
        if ours[1:4] != b"GNI" or old not in (None, ours[at:at + len(new)]):
            return
        ours[at:at + len(new)], crc = new, 0xFFFFFFFF
        for byte in ours[8:]:
            crc ^= byte
            for _ in range(8):
                crc = crc >> 1 ^ 0x82F63B78 * (crc & 1)
        ours[4:8] = struct.pack("<I", crc ^ 0xFFFFFFFF)
        f.seek(312)
        f.write(ours)


def another_boot(control):
    """The base is made on the machine that later looks at the disks. pg_control knows in which boot it was written, and a cut
    would look like a crash of the server alone. So this makes it the boot of some other machine."""
    edit_control(control, 16, bytes(16))


def file_id(path):
    """How our build recognizes a file: its inode and its birth time in nanoseconds."""
    inode, born = subprocess.run(["stat", "-c", "%i %.9W", path], capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}).stdout.split()
    return struct.pack("<Q", int(inode) ^ int(born.replace(".", "")))


def same_file(disk, control, env):
    """On a real machine the files are the same ones after a cut. Here they are copies, and our build sees that: it knows
    pg_control by its inode and birth time. If those are right on the disk, this makes them right for the copy."""
    said = subprocess.run(["debugfs", "-R", "stat /pg/global/pg_control", disk], capture_output=True, text=True, env=env).stdout
    seconds, rest = (int(x, 16) for x in re.search("crtime: 0x([0-9a-f]+):([0-9a-f]+)", said).groups())
    was = int(re.search(r"Inode: (\d+)", said)[1]) ^ ((seconds | (rest & 3) << 32) * 10**9 + (rest >> 2))
    edit_control(control, 176, file_id(control), struct.pack("<Q", was))


def prepare(a):
    """Makes the first file system of the machine and a disk with a small bank on it."""
    data, engine = Path(a.data), Path(a.engine)
    root, cluster = data / "root", data / "disk/pg"
    for d in ("bin", "usr/bin", "lib64", "lib/x86_64-linux-gnu", "pg/bin"):
        (root / d).mkdir(parents=True)
    call = lambda *c, **k: subprocess.run([str(x) for x in c], check=True, capture_output=True, text=True, timeout=100, **k).stdout
    env = {"PATH": "/usr/bin:/bin:/usr/sbin", "LC_ALL": "C", "TMPDIR": str(data)}
    call("gcc", "-O2", f"-I{a.client}/../include", HERE / "powercut/ledger.c", "-o", root / "bin/ledger", f"-L{a.client}/../lib", "-lpq", env=env)
    for src, dst in (("/usr/bin/busybox", "bin/busybox"), ("/usr/bin/setpriv", "usr/bin/setpriv"), ("/lib64/ld-linux-x86-64.so.2", "lib64/ld-linux-x86-64.so.2"),
                     (engine / "postgres", "pg/bin/postgres"), (f"{a.client}/psql", "pg/bin/psql"), (HERE / "powercut/init", "init")):
        shutil.copy(src, root / dst)
    (root / "init").chmod(0o755)
    for part in ("lib/postgresql", "share"):
        if (engine.parent / part).exists():
            shutil.copytree(engine.parent / part, root / "pg" / part, ignore=shutil.ignore_patterns("doc", "man", "pgxs", "*_and_*.so", "llvmjit*"))
    if (engine / "share").exists():
        shutil.copytree(engine / "share", root / "pg/bin/share")
    elves = [root / x for x in ("bin/busybox", "bin/ledger", "usr/bin/setpriv", "pg/bin/postgres", "pg/bin/psql")] + list((root / "pg").glob("lib/postgresql/*.so"))
    for path in set(re.findall(r"=> (/\S+)", "".join(call("ldd", x, env={**env, "LD_LIBRARY_PATH": f"{a.client}/../lib"}) for x in elves))):
        shutil.copy(path, root / "lib/x86_64-linux-gnu")
    module = call("modinfo", "-k", Path(a.kernel).name.removeprefix("vmlinuz-"), "-F", "filename", "virtio_blk", env=env).strip()
    (root / "virtio_blk.ko").write_bytes(subprocess.run(["xz", "-dc", module], check=True, capture_output=True).stdout)
    (root / "settings").write_text(f"OPTIONS='{OPTIONS}{a.options}'\nALARM='{ALARM}'\nexport {a.env or 'X=1'}\n")
    (root / "churn.sql").write_text(CHURN)
    (root / "check.sql").write_text(CHECK)
    subprocess.run("find . | cpio -o -H newc --quiet > ../initrd", shell=True, check=True, cwd=root, env=env)
    cluster.parent.mkdir()
    more = {**env, **dict(kv.split("=", 1) for kv in [a.env] if kv)}
    call(engine / "initdb", "-D", cluster, "-U", "postgres", "-A", "trust", "-E", "UTF8", "--no-locale", "--no-sync", *a.initdb.split(), env=more)
    server = subprocess.Popen([engine / "postgres", "-D", cluster, "-c", "listen_addresses=", "-c", "max_connections=20", "-k", data, *a.options.split()], env=more, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    psql = [f"{a.client}/psql", "-Xq", "-h", str(data), "-U", "postgres", "-d", "postgres"]
    for _ in range(200):
        if subprocess.run(psql + ["-c", "SELECT 1"], capture_output=True, env=env).returncode == 0:
            break
        time.sleep(0.05)
    subprocess.run(psql, input=SETUP + ("SELECT pg_create_physical_replication_slot('standby');" if a.standby else ""), text=True, check=True, capture_output=True, env=env)
    if a.sql:
        subprocess.run(psql, input=a.sql, text=True, check=True, capture_output=True, env=env)
    server.send_signal(2)
    server.wait(60)
    another_boot(cluster / "global/pg_control")
    if a.standby:
        shutil.copytree(cluster, data / "standby/pg")
        (data / "standby/pg").chmod(0o700)
        shutil.rmtree(data / "standby/pg/pg_replslot/standby")
        (data / "standby/pg/standby.signal").touch()
        with open(data / "standby/pg/postgresql.conf", "a") as f:
            f.write("primary_conninfo = 'host=/tmp port=5432 user=postgres'\nprimary_slot_name = 'standby'\n")
        with open(cluster / "postgresql.conf", "a") as f:
            f.write("synchronous_standby_names = '*'\n" + (f"{a.peer} = 'host=/tmp port=5433 user=postgres dbname=postgres'\n" if a.peer else ""))
        call("mke2fs", "-q", "-t", "ext4", "-d", data / "standby", data / "base-standby", f"{SIZE >> 20}M", env=env)
    call("mke2fs", "-q", "-t", "ext4", "-d", cluster.parent, data / "base", f"{SIZE >> 20}M", env=env)


def look(a, images):
    """Starts a machine that goes through the disks one by one, and returns its answers for each."""
    vm = machine(a, "check", [f"file={x},cache=unsafe" for x in images], "1")
    timer = threading.Timer(120 + 60 * len(images), vm.kill)
    timer.start()
    parts = [[]]
    for x in vm.stdout:
        x = x.decode(errors="replace").strip()
        parts.append([]) if x == "DISK" else parts[-1].append(x)
    timer.cancel()
    parts = parts[1:] + [["the machine stopped before this disk"]] * (len(images) - len(parts) + 1)
    return [answers(lines) for lines in parts]


def answers(lines):
    r = {"clients": {}, "standby": {int(x.split()[1]): int(x.split()[2]) for x in lines if x.startswith("S ")}, "alarms": [x[2:260] for x in lines if x.startswith("A ")], "errors": [x[2:260] for x in lines if x.startswith("E ") and not re.search("function (pg_prewarm|bt_index_check).*does not exist", x)]}
    for x in lines:
        f = x.split()
        if x.startswith("R client "):
            r["clients"][int(f[2])] = (int(f[3]), int(f[4]))
        elif x.startswith("R ") and len(f) == 3 and re.fullmatch(r"-?\d+", f[2]):
            r[f[1]] = int(f[2])
    r["finished"] = "R done" in lines
    r["recovery_ms"] = r.get("at_ready", 0) - r.get("at_mounted", 0)
    if not r["finished"]:
        r["output"] = lines[-12:]
    return r


def page_versions(data):
    """Every page of every table and index in the data directory: (file, page, LSN of its last change)."""
    found = []
    for path in [*data.glob("base/*/*"), *data.glob("global/*")]:
        if re.fullmatch(r"\d+(_vm)?(\.\d+)?", path.name):
            raw = path.read_bytes()
            for at in range(0, len(raw) - 8191, 8192):
                high, low = struct.unpack_from("<II", raw, at)
                found.append((re.sub(r"(_vm)?(\.\d+)?$", "", str(path.relative_to(data))), at // 8192, high << 32 | low))
    return found


def open_here(a, image, standby=None):
    """Does without a machine what a machine does after the power is back: file system, server, questions."""
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C", **dict(kv.split("=", 1) for kv in [a.env] if kv)}
    place = {image: image.with_suffix(".files"), standby: standby and standby.with_suffix(".files")}
    servers = {}

    def unpack(disk):
        place[disk].mkdir()
        code = subprocess.run(["e2fsck", "-fy", disk], capture_output=True, env=env).returncode
        subprocess.run(["debugfs", "-R", f"rdump /pg {place[disk]}", disk], capture_output=True, env=env)
        same_file(disk, place[disk] / "pg/global/pg_control", env)
        disk.unlink()
        return code

    def start(disk, *more):
        options = f"{OPTIONS}{a.options} -c autovacuum=off".replace("-k /tmp", f"-k {place[disk]}").split()
        with open(place[disk] / "log", "wb") as log:
            servers[disk] = subprocess.Popen([Path(a.engine) / "postgres", "-D", place[disk] / "pg", *options, *more], env=env, stdout=log, stderr=log)

    def ask(disk, *what, limit=30):
        return subprocess.run(["timeout", str(limit), f"{a.client}/psql", "-XAtq", "-h", place[disk], "-p", "5432" if disk == image else "5433", "-U", "postgres", "-d", "postgres", *what],
                              capture_output=True, text=True, errors="replace", env=env)

    said = lambda disk: (place[disk] / "log").read_text(errors="replace")
    if standby:
        with ThreadPoolExecutor(2) as two:
            codes = list(two.map(unpack, (image, standby)))
        start(standby, "-p", "5433", "-c", f"primary_conninfo=host={place[image]} port=5432 user=postgres")
    else:
        codes = [unpack(image)]
    lines = [f"R fsck {codes[0]}"]
    began = time.time()
    start(image, *(["-c", f"{a.peer}=host={place[standby]} port=5433 user=postgres dbname=postgres"] if standby and a.peer else []))
    while servers[image].poll() is None and "ready to accept connections" not in said(image) and time.time() - began < 60:
        time.sleep(0.02)
    if servers[image].poll() is None and "ready to accept connections" in said(image):
        lines += ["R at_mounted 0", f"R at_ready {int((time.time() - began) * 1000)}"]
        if standby:
            # Recovery has written all its pages by now and ended with a checkpoint. Its place in pg_control is the end of the WAL.
            end = struct.unpack_from("<Q", (place[image] / "pg/global/pg_control").read_bytes(), 40)[0]
            versions = page_versions(place[image] / "pg")
        out = ask(image, "-f", f"{a.data}/root/check.sql")
        lines += out.stdout.splitlines() + ["E " + re.sub("^.*?(ERROR|FATAL|error)", r"\1", x) for x in out.stderr.splitlines() if re.search("ERROR|FATAL|error", x)]
        lines += ["E no answer within 30 seconds"] if out.returncode == 124 else []
        if standby:
            # A page that is newer than the WAL has changes that nobody can explain. A new file is written before its transaction
            # commits, and stays behind when that is lost. Nobody reads it, and nobody uses an index that is not valid. Every file
            # of another database counts as used, because only a connection to that database could tell.
            used = ask(image, "-c", "SELECT pg_relation_filepath(c.oid) FROM pg_class c LEFT JOIN pg_index i ON i.indexrelid = c.oid WHERE i.indisvalid IS NOT FALSE").stdout.split()
            others = tuple(ask(image, "-c", "SELECT 'base/' || oid || '/' FROM pg_database WHERE datname <> current_database()").stdout.split())
            ahead = [x[0] in used or x[0].startswith(others) for x in versions if x[2] > end]
            lines += [f"R ahead {sum(ahead)}", f"R ahead_unused {len(ahead) - sum(ahead)}"]
            until = time.time() + 20
            while (has := ask(standby, "-c", "SELECT 'S ' || client || ' ' || max(n) FROM journal GROUP BY client")).returncode and time.time() < until:
                time.sleep(0.1)
            lines += has.stdout.splitlines()
            ask(image, "-c", AFTER)
            until = time.time() + 10
            while (follows := ask(standby, "-c", "SELECT count(*) FROM after_cut").stdout.strip() == "4000") is False and time.time() < until:
                time.sleep(0.2)
            here, there = (ask(x, "-c", CONTENT).stdout.strip() for x in (image, standby))
            lines += [f"R follows {int(follows)}", f"R same {int(bool(here) and here == there)}"]
        lines += [f"R {name} {said(image).count(text)}" for name, text in REMEDIES.items()]
        lines += ["A " + x for x in said(image).splitlines() if re.search(ALARM, x)] + ["R done"]
    else:
        # The reason, without the answers to clients that asked too early
        why = [x for x in said(image).splitlines() if re.search(r"\b(FATAL|PANIC|DETAIL|HINT): ", x) and "the database system is" not in x]
        lines += ["R no start"] + (why or said(image).splitlines())[-5:]
    for server in servers.values():
        if server.poll() is None:
            server.send_signal(3)
            try:
                server.wait(10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
    if a.keep and (r := answers(lines)) and (judge(r, a.expect.get(image, {})) not in ("right", "right, with an alarm") or r.get("standby_after", "same") != "same"):
        for disk, name in ((image, "primary"), (standby, "standby")):
            if disk:
                shutil.copy(place[disk] / "log", Path(a.work) / f"{image.parent.name}-{image.name}-{name}.log")
    for disk in servers:
        shutil.rmtree(place[disk], ignore_errors=True)
    return answers(lines)


def judge(r, confirmed):
    """Adds to the answers what they mean, and returns the outcome in words."""
    r["lost"] = sum(max(0, n - r["clients"].get(c, (0, 0))[0]) for c, n in confirmed.items()) if r["finished"] else None
    r["holes"] = sum(top - count for top, count in r["clients"].values())
    if "follows" in r:
        r["lost_on_standby"] = sum(max(0, n - PREPARED * (c == 3) - r["standby"].get(c, 0)) for c, n in confirmed.items())
        r["standby_after"] = "same" if r["follows"] and r["same"] else "different" if r["follows"] else "stopped"
    wrong = r["finished"] and not r["errors"] and bool(r["lost"] or r["holes"] or r.get("balance") or r.get("accounts_off") or r.get("origin_off"))
    return ("silently wrong" if wrong and not r["alarms"] else "wrong, but reported" if wrong else "right, with an alarm" if r["alarms"] and r["finished"] and not r["errors"]
            else "right" if r["finished"] and not r["errors"] else "error")


def worker(a, w):
    rnd, home = random.Random(a.seed * 1000 + w), Path(a.data) / f"w{w}"
    home.mkdir()
    disk = Disk({b"disk": Path(a.data) / "base", **({b"standby": Path(a.data) / "base-standby"} if a.standby else {})}, home / "nbd", a.standby_lag / 1000)
    begun = time.time()
    vm = machine(a, "record", [f"file=nbd:unix:{home}/nbd:exportname={x},cache=writeback" for x in ("disk", "ack", "standby")[:3 if a.standby else 2]], "2")
    timer = threading.Timer(100, vm.kill)
    timer.start()
    said = []
    for line in vm.stdout:
        said.append(line.decode(errors="replace").strip()[:200])
        if b"READY" in line:
            break
    else:
        return {"problem": "the recording machine did not start", "output": said[-12:], "events": len(disk.log)}
    timer.cancel()
    boot, first = time.time() - begun, len(disk.log)
    while len(disk.confirmed) < a.confirm and time.time() - begun < boot + 60:
        time.sleep(0.05)
    vm.kill()
    alone = vm.stdout.read().count(b"without the synchronous standbys")
    vm.wait()
    log, flushes = disk.log, [i for i, x in enumerate(disk.log) if x is None]
    if not disk.confirmed:
        return {"problem": "no transaction was confirmed"}
    durable, done, peer, peer_done = home / "durable", 0, home / "peer", 0
    shutil.copy(Path(a.data) / "base", durable)
    shutil.copy(Path(a.data) / ("base-standby" if a.standby else "base"), peer)
    cuts, every, a.expect, room = [], max(1, a.cuts // max(1, a.mounted)), {}, threading.Semaphore(6)
    with open(durable, "r+b") as f, open(peer, "r+b") as f2, ThreadPoolExecutor(4) as pool:
        for at in sorted(rnd.randrange(first, len(log)) for _ in range(a.cuts)):
            real = bisect.bisect_right(flushes, at) - 1 - a.lie
            last = max(done, flushes[max(real, 0)])
            for x in log[done:last]:
                if x:
                    f.seek(x[0])
                    f.write(x[1])
            f.flush()
            done = last
            loose = [x for x in log[last:at] if x]
            lose, grain = rnd.choice([0.1, 0.5, 0.9, 1.0]), rnd.choice([0, 4096, 512])
            image = home / f"cut{len(cuts)}"
            subprocess.run(["cp", "--sparse=always", durable, image], check=True)
            with open(image, "r+b") as g:
                for offset, data in loose:
                    step = grain or len(data)
                    for i in range(0, len(data), step):
                        if rnd.random() >= lose:
                            g.seek(offset + i)
                            g.write(data[i:i + step])
            confirmed = {}
            for position, client, n in disk.confirmed:
                if position <= at:
                    confirmed[client] = n
            cut = {"at": at, "writes_not_flushed": len(loose), "lost_share": lose, "torn_at": grain or None, "confirmed": confirmed}
            a.expect[image], other, answer = confirmed, None, None
            if a.standby:
                while peer_done < len(disk.standby) and disk.standby[peer_done][0] <= at:
                    f2.seek(disk.standby[peer_done][1])
                    f2.write(disk.standby[peer_done][2])
                    peer_done += 1
                f2.flush()
                other = home / f"cut{len(cuts)}s"
                subprocess.run(["cp", "--sparse=always", peer, other], check=True)
            if len(cuts) % every or len(cuts) // every >= a.mounted:
                room.acquire()
                answer = pool.submit(open_here, a, image, other)
                answer.add_done_callback(lambda _: room.release())
            cuts.append((cut, image, answer))
        mounted = [image for _, image, answer in cuts if not answer]
        found = dict(zip(mounted, look(a, mounted))) if mounted else {}
        result = []
        for cut, image, answer in cuts:
            r = cut | {"checked_by": "e2fsck" if answer else "kernel"} | (answer.result() if answer else found[image])
            r["outcome"] = judge(r, cut["confirmed"])
            result.append(r)
    shutil.rmtree(home)
    return {"boot_seconds": round(boot, 1), "events": len(log), "flushes": len(flushes), "confirmed": len(disk.confirmed), "written_without_standby": alone, "cuts": result}


def recorded(a, w):
    """The kernel of a test machine can crash before the server starts. That says nothing about the database, so the machine starts again, and the result keeps what it said."""
    failed = []
    while "did not start" in (r := worker(a, w)).get("problem", "") and len(failed) < 2:
        failed.append(r)
        shutil.rmtree(Path(a.data) / f"w{w}")
    return {**({"failed_starts": failed} if failed else {}), **r}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--data", default="/mnt")
    ap.add_argument("--name", required=True)
    ap.add_argument("--engine", required=True, help="bin directory of the build to test")
    ap.add_argument("--client", required=True, help="bin directory with psql, next to lib and include")
    ap.add_argument("--tools", default="/", help="where QEMU is, when it is unpacked in a directory of its own")
    ap.add_argument("--kernel", default=f"/boot/vmlinuz-{os.uname().release}")
    ap.add_argument("--options", default="", help="more options for the server")
    ap.add_argument("--initdb", default="--wal-segsize=1")
    ap.add_argument("--env", default="")
    ap.add_argument("--machines", type=int, default=5)
    ap.add_argument("--confirm", type=int, default=300, help="confirmed transactions to record on each machine")
    ap.add_argument("--cuts", type=int, default=40, help="for each machine")
    ap.add_argument("--mounted", type=int, default=2, help="cuts of each machine that a new virtual machine checks")
    ap.add_argument("--lie", type=int, default=0)
    ap.add_argument("--standby", action="store_true", help="run a synchronous standby in the same machine, on a second disk")
    ap.add_argument("--standby-lag", type=float, default=0, help="milliseconds that every flush of the standby's disk takes")
    ap.add_argument("--peer", default="", help="setting of the primary that takes the address of the standby")
    ap.add_argument("--sql", default="", help="more SQL for the new cluster")
    ap.add_argument("--keep", action="store_true", help="keep the server logs of cuts that went wrong")
    ap.add_argument("--seed", type=int, default=20261226)
    a = ap.parse_args()
    a.mounted = 0 if a.standby else a.mounted
    t = time.time()
    prepare(a)
    ready = time.time() - t
    with ProcessPoolExecutor(a.machines) as pool:
        runs = list(pool.map(recorded, [a] * a.machines, range(a.machines)))
    cuts = [c for r in runs for c in r.get("cuts", [])]
    out = {"engine": a.name, "recovery_ms_median": sorted(c["recovery_ms"] for c in cuts)[len(cuts) // 2] if cuts else None, "kernel": ".".join(os.uname().release.split(".")[:2]), "lie": a.lie, "seed": a.seed, "outcomes": Counter(c["outcome"] for c in cuts), "cuts": len(cuts),
           "confirmed_at_the_cuts": sum(sum(c["confirmed"].values()) for c in cuts), "lost": sum(c["lost"] or 0 for c in cuts), "holes": sum(c["holes"] for c in cuts),
           **({"lost_on_standby": sum(c.get("lost_on_standby", 0) for c in cuts), "standby_after": Counter(c.get("standby_after", "not asked") for c in cuts),
              "cuts_with_pages_ahead": sum(c.get("ahead", 0) > 0 for c in cuts), "pages_ahead": sum(c.get("ahead", 0) for c in cuts),
              "pages_ahead_in_unused_files": sum(c.get("ahead_unused", 0) for c in cuts), **{name: sum(c.get(name, 0) for c in cuts) for name in REMEDIES}} if a.standby else {}),
           "alarms": sum(len(c["alarms"]) for c in cuts), "checked_by": Counter(c["checked_by"] for c in cuts), "seconds": {"prepare": round(ready, 1), "all": round(time.time() - t, 1)}, "machines": runs}
    brief = lambda c: {k: v for k, v in c.items() if v not in ([], {}, None) and not k.startswith("at_")}
    text = json.dumps({**out, "machines": [{**r, "cuts": "CUTS"} for r in runs]}, indent=1)
    for r in runs:
        text = text.replace('"CUTS"', "[\n" + ",\n".join(json.dumps(brief(c)) for c in r.get("cuts", [])) + "]", 1)
    (Path(a.work) / f"powercut-{a.name}{'-lie' if a.lie else ''}{'-standby' if a.standby else ''}.json").write_text(text)
    print({k: v for k, v in out.items() if k != "machines"})
    for r in runs:
        print({k: v for k, v in r.items() if k != "cuts"})
    seen = Counter()
    for c in cuts:
        for x in c["alarms"] + c["errors"] + c.get("output", []):
            seen[re.sub(r"\d+", "N", x)[:200]] += 1
    for x, n in seen.most_common(14):
        print(n, x)
    print(time.strftime("%T"), flush=True)
    if len(cuts) < a.machines * a.cuts:      # a machine that did not start proves nothing
        sys.exit(f"only {len(cuts)} of {a.machines * a.cuts} cuts were tested")


if __name__ == "__main__":
    main()
