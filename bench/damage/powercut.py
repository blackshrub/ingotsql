#!/usr/bin/python3
"""Cuts the power of a whole machine and looks at what is left.

A virtual machine with a real Linux kernel and a real ext4 file system runs the database on a disk that this script
serves. The script keeps every write and every flush in order. Any moment of that recording can then be the moment the
power went out: what was flushed before it is on the disk, and of everything later a random part is lost, down to single
sectors. What is left has to recover and answer three questions. Is every confirmed transaction
there? Does every account agree with the journal? Is any healthy page called damaged?

A part of the disks (--mounted) is checked by a new virtual machine that mounts them. For the others e2fsck replays the
journal of the file system and debugfs copies the files out, which is much faster than an emulated processor.

With --lie N the disk also forgets writes that it had confirmed as flushed, going back N flushes. No database can keep
every transaction then. The question becomes whether it says so.
"""
import argparse, bisect, json, mmap, os, random, re, shutil, socket, struct, subprocess, sys, threading, time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIZE = 400 << 20
ALARM = "not the version|page verification failed|invalid page|zeroing out|starting a new integrity map|PANIC|FATAL.*(corrupt|invalid|could not)"
OPTIONS = ("-k /tmp -c listen_addresses= -c shared_buffers=2MB -c max_wal_size=8MB -c min_wal_size=4MB -c checkpoint_timeout=30s "
           "-c checkpoint_completion_target=0.3 -c bgwriter_delay=20ms -c autovacuum_naptime=1s -c max_connections=20 ")
SETUP = """
CREATE EXTENSION pg_prewarm; CREATE EXTENSION amcheck;
CREATE TABLE account (id int PRIMARY KEY, balance bigint NOT NULL DEFAULT 0, pad text DEFAULT repeat('p', 60));
INSERT INTO account SELECT generate_series(1, 10000);
CREATE TABLE journal (client int, n int, a int, b int, amount bigint, PRIMARY KEY (client, n));
CREATE INDEX ON journal (a);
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
SELECT 'R client ' || client || ' ' || max(n) || ' ' || count(*) FROM journal GROUP BY client;
SELECT 'R balance ' || sum(balance) FROM account;
SELECT 'R accounts_off ' || count(*) FROM account x LEFT JOIN (SELECT id, sum(v) AS v FROM
 (SELECT a AS id, -amount AS v FROM journal UNION ALL SELECT b, amount FROM journal) q GROUP BY id) j USING (id) WHERE x.balance <> coalesce(j.v, 0);
SELECT 'R index ' || count(*) FROM (SELECT bt_index_check(indexrelid, true) FROM pg_index WHERE indrelid IN ('account'::regclass, 'journal'::regclass)) x;
SELECT 'R pages ' || sum(pg_prewarm(c.oid, 'buffer', f)) FROM pg_class c, unnest('{main,vm}'::text[]) f
 WHERE c.relkind IN ('r', 'i', 't', 'm', 'S') AND c.relpersistence = 'p' AND pg_relation_size(c.oid, f) > 0;
"""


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
    """Speaks the NBD protocol. Keeps (offset, data) for a write, None for a flush and (client, n) of a confirmed transaction."""

    def __init__(self, image, path):
        with open(image, "rb") as f:
            self.now = mmap.mmap(f.fileno(), SIZE, access=mmap.ACCESS_COPY)
        self.log, self.confirmed, self.lock = [], [], threading.Lock()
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
                    answer += self.now[offset:offset + length] if name == b"disk" else bytes(length)
                elif kind == 1:
                    data = need(s, length)
                    with self.lock:
                        if name == b"disk":
                            self.now[offset:offset + length] = data
                            self.log.append((offset, data))
                        else:
                            self.confirmed.append((len(self.log), *struct.unpack("<II", data[:8])))
                elif kind == 3 and name == b"disk":
                    with self.lock:
                        self.log.append(None)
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
                reply(3, struct.pack(">HQH", 0, SIZE if name == b"disk" else 1 << 20, 1 | 4))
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
    server = subprocess.Popen([engine / "postgres", "-D", cluster, "-c", "listen_addresses=", "-k", data, *a.options.split()], env=more, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    psql = [f"{a.client}/psql", "-Xq", "-h", str(data), "-U", "postgres", "-d", "postgres"]
    for _ in range(200):
        if subprocess.run(psql + ["-c", "SELECT 1"], capture_output=True, env=env).returncode == 0:
            break
        time.sleep(0.05)
    subprocess.run(psql, input=SETUP, text=True, check=True, capture_output=True, env=env)
    server.send_signal(2)
    server.wait(60)
    call("mke2fs", "-q", "-t", "ext4", "-d", cluster.parent, data / "base", f"{SIZE >> 20}M", env=env)


def look(a, images):
    """Starts a machine that goes through the disks one by one, and returns its answers for each."""
    vm = machine(a, "check", [f"file={x},cache=unsafe" for x in images], "1")
    timer = threading.Timer(30 + 40 * len(images), vm.kill)
    timer.start()
    parts = [[]]
    for x in vm.stdout:
        x = x.decode(errors="replace").strip()
        parts.append([]) if x == "DISK" else parts[-1].append(x)
    timer.cancel()
    parts = parts[1:] + [["the machine stopped before this disk"]] * (len(images) - len(parts) + 1)
    return [answers(lines) for lines in parts]


def answers(lines):
    r = {"clients": {}, "alarms": [x[2:260] for x in lines if x.startswith("A ")], "errors": [x[2:260] for x in lines if x.startswith("E ") and not re.search("function (pg_prewarm|bt_index_check).*does not exist", x)]}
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


def open_here(a, image):
    """Does without a machine what a machine does after the power is back: file system, server, questions."""
    place, engine = image.with_suffix(".files"), Path(a.engine)
    place.mkdir()
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C", **dict(kv.split("=", 1) for kv in [a.env] if kv)}
    lines = [f"R fsck {subprocess.run(['e2fsck', '-fy', image], capture_output=True, env=env).returncode}"]
    subprocess.run(["debugfs", "-R", f"rdump /pg {place}", image], capture_output=True, env=env)
    options = f"{OPTIONS}{a.options} -c autovacuum=off".replace("-k /tmp", f"-k {place}").split()
    began = time.time()
    with open(place / "log", "wb") as log:
        server = subprocess.Popen([engine / "postgres", "-D", place / "pg", *options], env=env, stdout=log, stderr=log)
    said = lambda: (place / "log").read_text(errors="replace")
    while server.poll() is None and "ready to accept connections" not in said() and time.time() - began < 60:
        time.sleep(0.02)
    if server.poll() is None and "ready to accept connections" in said():
        lines += ["R at_mounted 0", f"R at_ready {int((time.time() - began) * 1000)}"]
        out = subprocess.run(["timeout", "30", f"{a.client}/psql", "-XAtq", "-h", place, "-U", "postgres", "-d", "postgres", "-f", f"{a.data}/root/check.sql"],
                             capture_output=True, text=True, errors="replace", env=env)
        lines += out.stdout.splitlines() + ["E " + re.sub("^.*?(ERROR|FATAL|error)", r"\1", x) for x in out.stderr.splitlines() if re.search("ERROR|FATAL|error", x)]
        lines += ["E no answer within 30 seconds"] if out.returncode == 124 else []
        lines += ["A " + x for x in said().splitlines() if re.search(ALARM, x)] + ["R done"]
    else:
        lines += ["R no start"] + said().splitlines()[-5:]
    if server.poll() is None:
        server.send_signal(3)
        try:
            server.wait(10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
    shutil.rmtree(place, ignore_errors=True)
    image.unlink()
    return answers(lines)


def worker(a, w):
    rnd, home = random.Random(a.seed * 1000 + w), Path(a.data) / f"w{w}"
    home.mkdir()
    disk = Disk(Path(a.data) / "base", home / "nbd")
    begun = time.time()
    vm = machine(a, "record", [f"file=nbd:unix:{home}/nbd:exportname={x},cache=writeback" for x in ("disk", "ack")], "2")
    timer = threading.Timer(100, vm.kill)
    timer.start()
    said = []
    for line in vm.stdout:
        said.append(line.decode(errors="replace").strip()[:200])
        if b"READY" in line:
            break
    else:
        return {"problem": "the recording machine did not start", "output": said[-12:], "events": len(disk.log)}
    boot, first = time.time() - begun, len(disk.log)
    while len(disk.confirmed) < a.confirm and time.time() - begun < 90:
        time.sleep(0.05)
    timer.cancel()
    vm.kill()
    vm.wait()
    log, flushes = disk.log, [i for i, x in enumerate(disk.log) if x is None]
    if not disk.confirmed:
        return {"problem": "no transaction was confirmed"}
    durable, done = home / "durable", 0
    shutil.copy(Path(a.data) / "base", durable)
    cuts = []
    with open(durable, "r+b") as f:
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
            cuts.append((cut, image))
        with ThreadPoolExecutor(4) as pool:
            every = max(1, len(cuts) // max(1, a.mounted))
            mounted = [x for x in cuts[::every]][:a.mounted]
            rest = [x for x in cuts if x not in mounted]
            machines = [pool.submit(look, a, [image for _, image in mounted])] if mounted else []
            here = list(pool.map(lambda x: open_here(a, x[1]), rest))
            found = machines[0].result() if mounted else []
        shutil.rmtree(home)
        result = []
        for cut, r in [({**c, "checked_by": by}, r) for part, rs, by in ((mounted, found, "kernel"), (rest, here, "e2fsck")) for (c, _), r in zip(part, rs)]:
            r = cut | r
            r["lost"] = sum(max(0, n - r["clients"].get(c, (0, 0))[0]) for c, n in cut["confirmed"].items()) if r["finished"] else None
            r["holes"] = sum(top - count for top, count in r["clients"].values())
            wrong = r["finished"] and not r["errors"] and bool(r["lost"] or r["holes"] or r.get("balance") or r.get("accounts_off"))
            r["outcome"] = ("silently wrong" if wrong and not r["alarms"] else "wrong, but reported" if wrong else "right, with an alarm" if r["alarms"] and r["finished"] and not r["errors"]
                            else "right" if r["finished"] and not r["errors"] else "error")
            result.append(r)
    return {"boot_seconds": round(boot, 1), "events": len(log), "flushes": len(flushes), "confirmed": len(disk.confirmed), "cuts": result}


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
    ap.add_argument("--seed", type=int, default=20261226)
    a = ap.parse_args()
    t = time.time()
    prepare(a)
    ready = time.time() - t
    with ProcessPoolExecutor(a.machines) as pool:
        runs = list(pool.map(worker, [a] * a.machines, range(a.machines)))
    cuts = [c for r in runs for c in r.get("cuts", [])]
    out = {"engine": a.name, "recovery_ms_median": sorted(c["recovery_ms"] for c in cuts)[len(cuts) // 2] if cuts else None, "kernel": ".".join(os.uname().release.split(".")[:2]), "lie": a.lie, "seed": a.seed, "outcomes": Counter(c["outcome"] for c in cuts), "cuts": len(cuts),
           "confirmed_at_the_cuts": sum(sum(c["confirmed"].values()) for c in cuts), "lost": sum(c["lost"] or 0 for c in cuts), "holes": sum(c["holes"] for c in cuts),
           "alarms": sum(len(c["alarms"]) for c in cuts), "checked_by": Counter(c["checked_by"] for c in cuts), "seconds": {"prepare": round(ready, 1), "all": round(time.time() - t, 1)}, "machines": runs}
    brief = lambda c: {k: v for k, v in c.items() if v not in ([], None) and not k.startswith("at_")}
    text = json.dumps({**out, "machines": [{**r, "cuts": "CUTS"} for r in runs]}, indent=1)
    for r in runs:
        text = text.replace('"CUTS"', "[\n" + ",\n".join(json.dumps(brief(c)) for c in r.get("cuts", [])) + "]", 1)
    (Path(a.work) / f"powercut-{a.name}{'-lie' if a.lie else ''}.json").write_text(text)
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


if __name__ == "__main__":
    main()
