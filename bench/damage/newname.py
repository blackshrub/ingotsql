#!/usr/bin/python3
"""Cuts the power in the moment in which a WAL file has its name, but the name is not safe on the disk yet.

A WAL file is filled under another name and then renamed. Everybody can open it from then on, but a crash of the machine
can still take back the new name until the file system has saved it. On ext4 fdatasync() of the file does not save it. So
a commit that is confirmed because its WAL in such a file is synced can be lost together with the name.

A library in front of the server stops one process right after such a rename: the WAL writer, which makes files in
advance, or the checkpointer, which uses old files again. Then rows are written, one commit each, until three of them
are in that file or a commit has to wait. Then all processes are killed, the file gets its old name back, and the server
starts again. Every confirmed row must still be there.

The moment is short on a real machine: as long as one or two syncs take.
"""
import argparse, json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run
from crash import slay
from swap import safe

LIBRARY = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int renamed;

static int chosen(void)
{
	char title[64] = {0}, *who = getenv("HOLD_WHO");
	int fd = open("/proc/self/cmdline", O_RDONLY);
	ssize_t n = read(fd, title, sizeof title - 1);

	close(fd);
	return n > 10 && !strncmp(title, "postgres: ", 10) && !strncmp(title + 10, who, strlen(who));
}

static void note(const char *a, const char *b)
{
	FILE *f = fopen(getenv("HOLD_LOG"), "a");

	fprintf(f, "%s %s\n", a, b);
	fclose(f);
}

int rename(const char *from, const char *to)
{
	int (*real)(const char *, const char *) = (int (*)(const char *, const char *)) dlsym(RTLD_NEXT, "rename");
	int r = real(from, to);

	if (r == 0 && !strncmp(to, "pg_wal/0", 8) && access(getenv("HOLD"), F_OK) == 0 && chosen())
	{
		note(from, to);
		renamed = 1;
	}
	return r;
}

int fsync(int fd)
{
	int (*real)(int) = (int (*)(int)) dlsym(RTLD_NEXT, "fsync");
	char link[64], path[1024];
	ssize_t n;
	int r;

	while (renamed && access(getenv("HOLD"), F_OK) == 0)
		usleep(1000);
	renamed = 0;
	r = real(fd);
	snprintf(link, sizeof link, "/proc/self/fd/%d", fd);
	n = readlink(link, path, sizeof path);
	if (n > 7 && !strncmp(path + n - 7, "/pg_wal", 7) && access(getenv("HOLD"), F_OK) == 0)
		note("synced", "directory");
	return r;
}
"""


def renamed(log):
    """Old and new name of the file, or None before it has one. No directory sync may follow: that would save the name."""
    lines = [x.split() for x in log.read_text().splitlines()] if log.exists() else []
    after = lines[next((i for i, x in enumerate(lines) if x[0] != "synced"), len(lines)):]
    assert len(after) < 2, f"another sync has saved the name: {after}"
    return after[0] if after else None


def lose_the_name(a, name, bindir, who):
    conf = "shared_buffers = 4MB\nfsync = on\nsynchronous_commit = on\nautovacuum = off\ncheckpoint_timeout = 1h\n"
    if name != "postgresql" and who == "checkpointer":
        conf += "crash_recovery_margin = 0\n"    # else it uses no old file again in the first minute
    folder = f"{name}_{who}".replace(" ", "_")
    e = run.Engine(folder, bindir, argparse.Namespace(client=a.client, work=a.work, conf=[f"{folder}={conf}"], sql=[], env=[]))
    s, hold, log, library = run.Server(e, "data", 5501), e.dir / "hold", e.dir / "names", e.dir / "hold.so"
    subprocess.run(["gcc", "-O2", "-Wall", "-shared", "-fPIC", "-x", "c", "-", "-o", library, "-ldl"], input=LIBRARY, text=True, check=True, env=e.env)
    e.cmd(e.bin / "initdb", "-D", s.data, "-U", "postgres", "-A", "trust", "-E", "UTF8", "--locale=C", "--no-sync", "--wal-segsize=1")
    s.configure()
    honest, e.env = e.env, {**e.env, "LD_PRELOAD": str(library), "HOLD": str(hold), "HOLD_WHO": who, "HOLD_LOG": str(log)}
    s.launch()
    e.env = honest
    s.wait_ready()
    s.sql("CREATE TABLE t (id int, v text); ALTER TABLE t ALTER v SET STORAGE external")
    hold.touch()
    r, checkpoint = {"engine": name, "stopped": who, "confirmed": 0, "confirmed_in_the_file": 0, "a_commit_waited": False}, None
    while r["confirmed_in_the_file"] < 3 and r["confirmed"] < 1000:
        if who == "checkpointer" and r["confirmed"] == 30:
            checkpoint = subprocess.Popen([e.client / "psql", "-XAtq", "-h", e.dir / "s", "-p", "5501", "-U", "postgres", "-c", "CHECKPOINT", "postgres"],
                                          env=honest, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if s.sql(f"INSERT INTO t VALUES ({r['confirmed'] + 1}, repeat('x', 100000))", check=False, timeout=5) is None:
            r["a_commit_waited"] = "timed out" in s.err
            break
        r["confirmed"] += 1
        if renamed(log):
            r["confirmed_in_the_file"] += "pg_wal/" + s.sql("SELECT pg_walfile_name(pg_current_wal_flush_lsn())") == renamed(log)[1]
    slay(s)
    if checkpoint:
        checkpoint.wait(10)
    old, new = renamed(log)
    (s.data / new).rename(s.data / old)
    hold.unlink()
    s.start()
    there = {int(x) for x in s.sql("SELECT id FROM t").split()}
    s.stop()
    r["lost"] = len(set(range(1, r["confirmed"] + 1)) - there)
    r["passed"] = r["lost"] == 0 and (r["confirmed_in_the_file"] == 3 or r["a_commit_waited"])
    return r


def main():
    ap = argparse.ArgumentParser()
    for o in ("--work", "--vanilla", "--ours", "--client"):
        ap.add_argument(o, required=True)
    ap.add_argument("--earlier", metavar="NAME=BINDIR", action="append", default=[], help="an earlier build of ours that makes no files in advance")
    a = ap.parse_args()
    cases = [("postgresql", a.vanilla, "checkpointer"), *((*x.split("=", 1), "checkpointer") for x in a.earlier), ("ours", a.ours, "checkpointer"), ("ours", a.ours, "walwriter")]
    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(safe, lose_the_name, a, *x) for x in cases]
        results = [j.result() for j in jobs]
    (Path(a.work) / "newname.json").write_text(json.dumps(results, indent=1))
    for r in results:
        print(r)
    ok = all(r["passed"] for r in results if r.get("engine", "ours") == "ours")
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
