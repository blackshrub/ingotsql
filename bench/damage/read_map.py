#!/usr/bin/python3
"""Compares every page of a stopped server with the integrity map, without the server.

    read_map.py DATA_FOLDER

Follows docs/format.md. Prints one line for each page that does not fit, and at the end how many pages fit,
have no entry and do not fit. A block is counted through all segments of its table, as in the messages of the server.
Exit code: 0 if all pages fit, 1 if some do not, 2 if the folder cannot be compared.
"""
import os
import re
import sys

PAGE, SEGMENT = 8192, 131072
# End of the name: number of the fork, its first entry in the shared file, blocks that have their entry there
FORKS = {None: (0, 0, 64), "vm": (2, 64, 32), "init": (3, 96, 32)}
NAME = re.compile(r"(\d+)(?:_(vm|init))?(?:\.(\d+))?")
SUMS = [int(number, 16) for number in """
0x5B1F36E9 0xB8525960 0x02AB50AA 0x1DE66D2A 0x79FF467A 0x9BB9F8A3 0x217E7CD2 0x83E13D2C
0xF8D4474F 0xE39EB970 0x42C6AE16 0x993216FA 0x7B093B5D 0x98DAFF3C 0xF718902A 0x0B1C9CDB
0xE58F764B 0x187636BC 0x5D7B3BB1 0xE73DE7DE 0x92BEC979 0xCCA6C0B2 0x304A0979 0x85AA43D4
0x783125BB 0x6CA8EAA2 0xE407EAC6 0x4B5CFC3E 0x9FBF8C76 0x15CA20BE 0xF2CA9FD3 0x959BD756""".split()]


def side_by_side(numbers):
    return sum(number << 64 * i for i, number in enumerate(numbers))


EVEN, ODD, LOW = side_by_side(SUMS[0::2]), side_by_side(SUMS[1::2]), side_by_side([2**32 - 1] * 16)


def refuse(why):
    print(why, file=sys.stderr)
    sys.exit(2)


def read(path, at=0, length=-1):
    try:
        with open(path, "rb") as f:
            f.seek(at)
            return f.read(length)
    except FileNotFoundError:
        return b""


def number(data, at, length):
    return int.from_bytes(data[at:at + length], "little")


def crc32c(data):
    c = 0xFFFFFFFF
    for byte in data:
        c ^= byte
        for _ in range(8):
            c = c >> 1 ^ 0x82F63B78 if c & 1 else c >> 1
    return c ^ 0xFFFFFFFF


def checksum(page, block):
    """Sixteen of the 32 sums at once: they stand in one large number, 64 bits apart, so that none reaches the next."""
    page = page[:8] + b"\0\0" + page[10:] + bytes(256)
    even, odd = EVEN, ODD
    for at in range(0, len(page), 128):
        row = int.from_bytes(page[at:at + 128], "little")
        t = even ^ row & LOW
        even = (t * 16777619 ^ t >> 17) & LOW
        t = odd ^ row >> 32 & LOW
        odd = (t * 16777619 ^ t >> 17) & LOW
    sums = even ^ odd
    for i in range(16):
        block ^= sums >> 64 * i & 0xFFFFFFFF
    return block % 65535 + 1


def mix(x):
    x = (x ^ x >> 33) * 0xFF51AFD7ED558CCD % 2**64
    x = (x ^ x >> 33) * 0xC4CEB9FE1A85EC53 % 2**64
    return x ^ x >> 33


def join(a, b):
    return a ^ (b + 0x49A0F4DD15E5A8E3 + (a << 54) + (a >> 7)) % 2**64


def fingerprint(page):
    if page[14:16] == b"\0\0":
        return 0
    lsn = number(page, 0, 4) << 32 | number(page, 4, 4)
    return mix(lsn ^ number(page, 8, 2) << 48) >> 32 or 1


def map_id(data):
    control = read(f"{data}/global/pg_control")
    if number(control, 8, 4) != 1905 or number(control, 224, 4) != PAGE or number(control, 228, 4) != SEGMENT:
        refuse("this is not a data folder of version 19 with pages of 8 kB and segments of 1 GB")
    if number(control, 16, 4) not in (1, 2):
        refuse("the server runs or was not stopped cleanly")
    if number(control, 268, 4) != 1:
        refuse("the pages have no checksums")
    if number(control, 312, 4) != 0x494E4732 or number(control, 316, 4) != crc32c(control[320:496]):
        refuse("pg_control has no data of the map, or of another version of it")
    return number(control, 320, 8) or refuse("there is no integrity map")


def folders(data):
    """Every folder with relations: its path, the tablespace and the database"""
    def numbers(path):
        return sorted((name for name in os.listdir(f"{data}/{path}") if name.isdigit()), key=int)

    yield "global", 1664, 0
    yield from ((f"base/{db}", 1663, db) for db in numbers("base"))
    for space in numbers("pg_tblspc"):
        for version in os.listdir(f"{data}/pg_tblspc/{space}"):
            if version.startswith("PG_19_"):
                path = f"pg_tblspc/{space}/{version}"
                yield from ((f"{path}/{db}", space, db) for db in numbers(path))


def main(data):
    map_of = map_id(data)
    fit = unknown = wrong = 0
    for folder, space, db in folders(data):
        names = [match for match in map(NAME.fullmatch, os.listdir(f"{data}/{folder}")) if match]
        unlogged = {match[1] for match in names if match[2] == "init"}
        for match in sorted(names, key=lambda match: (int(match[1]), match[2] or "", int(match[3] or 0))):
            if match[1] in unlogged and match[2] != "init":
                continue
            relation, segment, (fork, start, shared) = int(match[1]), int(match[3] or 0), FORKS[match[2]]
            entries = read(f"{data}/pg_integrity/{space}/{db}/{match[0]}")
            if segment == 0:
                first = read(f"{data}/pg_integrity/{space}/{db}/small.{relation // 1024}",
                             relation % 1024 * 1024 + start * 8, shared * 8)
                entries = first.ljust(shared * 8, b"\0") + entries[shared * 8:]
            path = f"{folder}/{match[0]}"
            with open(f"{data}/{path}", "rb") as f:
                for place in range(max(os.fstat(f.fileno()).st_size // PAGE, len(entries) // 8)):
                    page, block = f.read(PAGE), segment * SEGMENT + place
                    check, expected = number(entries, place * 8, 4), number(entries, place * 8 + 4, 4)
                    if expected:
                        h = join(join(map_of, (fork << 32) + relation), (expected << 32) + block)
                        if check != mix(h) % 2**32:
                            expected = 0
                    found, problem = fingerprint(page), None
                    if len(page) < PAGE:
                        if not expected:
                            continue
                        problem = "the file ends before it"
                    elif found and checksum(page, block) != number(page, 8, 2) or not found and any(page):
                        problem = "its checksum is wrong"
                    elif expected and not found:
                        problem = "it is empty, but something was written there"
                    elif expected and found != expected:
                        problem = "it is not the version that was written last"
                    if problem:
                        print(f"{path} block {block}: {problem}")
                        wrong += 1
                    elif expected:
                        fit += 1
                    else:
                        unknown += 1
    print(f"{fit} pages fit, {unknown} have no entry, {wrong} do not fit")
    return wrong > 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        refuse(__doc__)
    sys.exit(main(sys.argv[1]))
