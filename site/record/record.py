#!/usr/bin/env python3
"""Record what the first screen of the website shows: real pages and the real answers of both servers.

Account 1 has a balance of 100 and we pay in 900. Then the disk returns something else than the last write, in each of the
six ways of the damage test, and both servers are asked for the balance. PostgreSQL 19.0 and IngotSQL both have data
checksums on and a running standby with the right balance.

Usage: sandbox.sh record.py WORKDIR --inst DIR    (DIR has pg19/bin and ours/bin)
Writes WORKDIR/recording.json: the pages in base64, what the map says about them, and what each server answered.
It stops when the page of account 1 was not the one that was damaged, because then the answers would prove nothing.
"""
import argparse
import base64
import json
import os
import shutil
import struct
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PAGE = 8192
KINDS = ["lost_write", "zeroed", "misplaced_other_table", "misplaced_same_table", "torn", "bitflip"]
ROWS = 200      # two pages that are half full: there is another page of the same table, and room for the new version of a row
ASK = "SELECT balance FROM account WHERE id = 1"


def run(*command, **options):
    return subprocess.run([str(c) for c in command], capture_output=True, text=True, **options)


class Pair:
    """A primary and its standby."""

    def __init__(self, name, bin_, folder):
        self.name, self.bin, self.dir = name, bin_, folder
        self.primary, self.standby = self.dir / "primary", self.dir / "standby"

    def tool(self, program, *arguments, **options):
        done = run(self.bin / program, *arguments, **options)
        if done.returncode:
            raise SystemExit(f"{self.name}: {program} {arguments}: {done.stdout} {done.stderr}")
        return done.stdout.strip()

    def start(self, which, port):
        self.tool("pg_ctl", "start", "-s", "-w", "-D", which, "-o", f"-p {port}", "-l", str(which) + ".log", stdin=subprocess.DEVNULL)

    def stop(self, which):
        self.tool("pg_ctl", "stop", "-s", "-w", "-D", which)

    def psql(self, port, sql):
        return run(self.bin / "psql", "-XAtq", "-h", self.dir, "-p", port, "-U", "postgres", "-d", "postgres", "-c", sql)

    def ask(self, port, sql):
        done = self.psql(port, sql)
        if done.returncode:
            raise SystemExit(f"{self.name}: {sql}: {done.stderr}")
        return done.stdout.strip()

    def settle(self):
        self.ask(5432, "CHECKPOINT")
        lsn, until = self.ask(5432, "SELECT pg_current_wal_lsn()"), time.monotonic() + 30
        while self.ask(5433, f"SELECT pg_last_wal_replay_lsn() >= '{lsn}'") != "t":
            if time.monotonic() > until:
                raise SystemExit(f"{self.name}: the standby does not follow")
            time.sleep(0.05)

    def build(self):
        self.dir.mkdir(parents=True)
        self.tool("initdb", "--data-checksums", "-A", "trust", "-U", "postgres", "-D", self.primary)
        conf = [f"unix_socket_directories = '{self.dir}'", "listen_addresses = ''", "shared_buffers = 32MB", "autovacuum = off",
                "wal_retrieve_retry_interval = 200ms"]
        if self.name == "ingotsql":
            conf += ["shared_preload_libraries = 'pg_selfheal'",
                     f"pg_selfheal.source = 'host={self.dir},{self.dir} port=5432,5433 user=postgres dbname=postgres'"]
        with open(self.primary / "postgresql.conf", "a") as out:
            out.write("\n".join(conf) + "\n")
        self.start(self.primary, 5432)
        if self.name == "ingotsql":
            self.ask(5432, "CREATE EXTENSION pg_selfheal")
        for table, base in (("account", 0), ("loan", 52000)):
            self.ask(5432, f"CREATE TABLE {table} (id int PRIMARY KEY, balance int) WITH (fillfactor = 50)")
            self.ask(5432, f"INSERT INTO {table} SELECT n, {base} + n * 100 FROM generate_series(1, {ROWS}) n")
            # From here on a new version of a row goes into the free half, and no row moves: only the payment changes the page.
            self.ask(5432, f"ALTER TABLE {table} RESET (fillfactor)")
        self.tool("pg_basebackup", "-h", self.dir, "-p", "5432", "-U", "postgres", "-R", "-c", "fast", "-D", self.standby)
        self.start(self.standby, 5433)
        self.settle()
        self.file, self.other = (self.primary / self.ask(5432, f"SELECT pg_relation_filepath('{t}')") for t in ("account", "loan"))
        self.relation = int(self.file.name)
        self.old = self.file.read_bytes()[:PAGE]
        self.ask(5432, "UPDATE account SET balance = balance + 900 WHERE id = 1")
        self.settle()
        if (self.ask(5432, ASK), self.ask(5433, ASK)) != ("1000", "1000"):
            raise SystemExit(f"{self.name}: the payment has not arrived on both servers")
        self.stop(self.primary)
        self.stop(self.standby)
        self.good = self.file.read_bytes()[:PAGE]
        if row_one(self.old) != [100] or row_one(self.good)[-1:] != [1000]:
            raise SystemExit(f"{self.name}: account 1 is not on the first page: {row_one(self.old)} {row_one(self.good)}")
        paid = self.good.index(struct.pack("<ii", 1, 1000)) + 5     # one bit of the new balance: 1000 becomes 2024
        self.pages = {"lost_write": self.old, "zeroed": bytes(PAGE), "misplaced_other_table": self.other.read_bytes()[:PAGE],
                      "misplaced_same_table": self.file.read_bytes()[PAGE:2 * PAGE], "torn": self.good[:PAGE // 2] + self.old[PAGE // 2:],
                      "bitflip": self.good[:paid] + bytes([self.good[paid] ^ 4]) + self.good[paid + 1:]}

    def map_entry(self):
        """The entry of block 0 of the table: the upper half is the fingerprint of the page that the server wrote last."""
        maps = self.primary / "pg_integrity"
        found = []
        for file in sorted(maps.rglob("*")):
            if file.is_file() and file.name.startswith(("small.", str(self.relation))):
                data = file.read_bytes()
                for at in range(0, len(data) - 7, 8):
                    entry = struct.unpack_from("<Q", data, at)[0]
                    if entry and entry >> 32 == fingerprint(self.good):
                        found.append((str(file.relative_to(maps)), at, f"{entry:016x}"))
        return found

    def copy(self, folder):
        """The same healthy pair in another folder."""
        shutil.copytree(self.dir, folder)
        pair = Pair(self.name, self.bin, folder)
        for conf in folder.glob("*/postgresql*.conf"):
            conf.write_text(conf.read_text().replace(f"{self.dir}", f"{folder}"))
        for log in folder.glob("*.log"):
            log.unlink()
        pair.file, pair.pages = folder / self.file.relative_to(self.dir), self.pages
        return pair

    def try_damage(self, kind):
        """Damage the page on the disk of the primary, start both, ask."""
        with open(self.file, "r+b") as out:
            out.write(self.pages[kind])
        sums = run(self.bin / "pg_checksums", "--check", "-D", self.primary)
        bad = [line for line in (sums.stdout + sums.stderr).splitlines() if "failed" in line or line.startswith("Bad checksums")]
        self.start(self.primary, 5432)
        self.start(self.standby, 5433)
        first = self.psql(5432, ASK)
        self.settle()
        after = self.psql(5433, ASK)
        self.stop(self.standby)
        self.stop(self.primary)
        disk = self.file.read_bytes()[:PAGE]
        log = [line.split("  ", 1)[-1] for line in Path(str(self.primary) + ".log").read_text().splitlines()
               if any(word in line for word in ("page ", "block ")) and "STATEMENT" not in line]
        return {"answer": first.stdout.strip().splitlines(), "error": first.stderr.strip().splitlines(), "standby_after": (after.stdout + after.stderr).strip().splitlines(),
                "pg_checksums": bad, "log": log, "row_on_disk_after": row_one(disk)}


def fingerprint(page):
    """PageGetFingerprint() of patch 9."""
    high, low = struct.unpack_from("<II", page, 0)
    checksum = struct.unpack_from("<H", page, 8)[0]
    if struct.unpack_from("<H", page, 14)[0] == 0:
        return 0
    x, m = ((high << 32) | low) ^ (checksum << 48), (1 << 64) - 1
    x ^= x >> 33
    x = x * 0xff51afd7ed558ccd & m
    x ^= x >> 33
    x = x * 0xc4ceb9fe1a85ec53 & m
    x ^= x >> 33
    return x >> 32 or 1


def row_one(page):
    """The versions of the row with id 1 that are on the page: [balance, ...], oldest first."""
    lower, found = struct.unpack_from("<H", page, 12)[0], []
    for at in range(24, lower, 4):
        item = struct.unpack_from("<I", page, at)[0]
        offset, flags = item & 0x7fff, item >> 15 & 3
        if flags == 1:
            key, balance = struct.unpack_from("<ii", page, offset + page[offset + 22])
            if key == 1:
                found.append(balance)
    return found


def main():
    options = argparse.ArgumentParser()
    options.add_argument("--work", type=Path, required=True)
    options.add_argument("--inst", type=Path, required=True)
    options = options.parse_args()
    os.environ.update(LC_ALL="C", PGCONNECT_TIMEOUT="10")
    folder = Path("/mnt")       # memory that only this script sees
    out = {"question": ASK, "payment": "UPDATE account SET balance = balance + 900 WHERE id = 1", "servers": {}}
    pairs = [Pair("postgresql", options.inst / "pg19/bin", folder / "p"), Pair("ingotsql", options.inst / "ours/bin", folder / "i")]
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(Pair.build, pairs))
        tries = {(p.name, k): pool.submit(p.copy(folder / f"{p.name[0]}{n}").try_damage, k) for p in pairs for n, k in enumerate(KINDS)}
        for pair in pairs:
            found = pair.map_entry() if pair.name == "ingotsql" else []
            out["servers"][pair.name] = {
                "version": pair.tool("postgres", "--version"), "block": 0, "relation": pair.relation,
                "pages": {k: base64.b64encode(v).decode() for k, v in {"good": pair.good, **pair.pages}.items()},
                "map_entry": found, "answers": {kind: tries[pair.name, kind].result() for kind in KINDS}}
            print(pair.name, "map entries found:", found)
            for kind, got in out["servers"][pair.name]["answers"].items():
                print(f"  {kind:22} answer {got['answer']} error {got['error'][-1:]} standby {got['standby_after']} disk {got['row_on_disk_after']} {got['pg_checksums'][-1:]}")
    (options.work / "recording.json").write_text(json.dumps(out, indent=1) + "\n")


if __name__ == "__main__":
    main()
