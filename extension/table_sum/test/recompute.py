#!/usr/bin/env python3
"""Computes the number of a table without the extension: reads the values as text through psql and follows FORMAT.md, with a SipHash of its own.

recompute.py [--key UUID] [--compare] [TABLE ...]   the named tables, or all of them. --compare asks the extension as well and names the columns that differ
recompute.py --vectors FILE                         checks the hash with vectors.h of github.com/veorq/SipHash and with openssl
It does not know kind 7 of FORMAT.md, so it stops in databases with an EUC encoding.
The server is that of PGHOST, PGDATABASE and so on, and PSQL can name another psql. A megabyte takes about a second."""
import argparse, functools, ipaddress, json, os, random, re, struct, subprocess, sys, uuid
from struct import pack

M = (1 << 64) - 1

def rounds(n, a, b, c, d):
    for _ in range(n):
        a = a + b & M; b = (b << 13 | b >> 51) & M ^ a; a = (a << 32 | a >> 32) & M
        c = c + d & M; d = (d << 16 | d >> 48) & M ^ c
        a = a + d & M; d = (d << 21 | d >> 43) & M ^ a
        c = c + b & M; b = (b << 17 | b >> 47) & M ^ c; c = (c << 32 | c >> 32) & M
    return a, b, c, d
def siphash(key, data):
    """SipHash-2-4 with 128 bits of output."""
    k0, k1 = struct.unpack("<QQ", key)
    a, b, c, d = k0 ^ 0x736F6D6570736575, k1 ^ 0x646F72616E646F6D ^ 0xEE, k0 ^ 0x6C7967656E657261, k1 ^ 0x7465646279746573
    full = len(data) // 8 * 8
    for m in struct.unpack(f"<{full // 8}Q", data[:full]) + (len(data) % 256 << 56 | int.from_bytes(data[full:], "little"),):
        a, b, c, d = rounds(2, a, b, c, d ^ m)
        a ^= m
    a, b, c, d = rounds(4, a, b, c ^ 0xEE, d)
    low = a ^ b ^ c ^ d
    a, b, c, d = rounds(4, a, b ^ 0xDD, c, d)
    return pack("<QQ", low, a ^ b ^ c ^ d)
def check_hash(file):
    text = open(file).read().split("vectors_sip128")[1].split("};")[0]
    official = [bytes(int(x, 16) for x in re.findall(r"0x(\w\w)", v)) for v in re.findall(r"\{([^{}]*)\}", text)]
    assert len(official) == 64 and all(len(v) == 16 for v in official)
    bad = [n for n, v in enumerate(official) if siphash(bytes(range(16)), bytes(range(n))) != v]
    r, other = random.Random(1), 0
    for n in [*range(0, 40), 255, 256, 257, 1023, 1024, 1025, 100003]:
        key, data = r.randbytes(16), r.randbytes(n)
        out = subprocess.run(["openssl", "mac", "-macopt", "hexkey:" + key.hex(), "-macopt", "size:16", "SIPHASH"], input=data, stdout=subprocess.PIPE, check=True).stdout
        other += bytes.fromhex(out.decode().strip()) != siphash(key, data)
    print(f"official vectors: {64 - len(bad)} of 64 right, openssl: {47 - other} of 47 right")
    return bool(bad or other)

# ---- the bytes of a value, from the text that its output function prints ----
def number(s):
    """numeric: the header, then the digits in base 10000."""
    special = {"NaN": "00c0", "Infinity": "00d0", "-Infinity": "00f0"}.get(s)
    if special:
        return bytes.fromhex(special)
    whole, _, part = s.lstrip("-").partition(".")
    scale, whole, part = len(part), "0" * (-len(whole) % 4) + whole, part + "0" * (-len(part) % 4)
    digits, weight = [int((whole + part)[i:i + 4]) for i in range(0, len(whole + part), 4)], len(whole) // 4 - 1
    first = next((i for i, x in enumerate(digits) if x), len(digits))
    digits, weight = digits[first:], weight - first
    while digits and not digits[-1]:
        digits.pop()
    minus, weight = s.startswith("-") and digits != [], weight if digits else 0
    if scale <= 63 and -64 <= weight <= 63:
        head = pack("<H", 0x8000 + 0x2000 * minus + 128 * scale + weight % 128)
    else:
        head = pack("<Hh", scale + 0x4000 * minus, weight)
    return head + pack(f"<{len(digits)}h", *digits)
def day(s):
    """Days since 2000-01-01 in the Gregorian calendar."""
    y, m, d = map(int, re.match(rb"(\d+)-(\d+)-(\d+)", s).groups())
    y, early = 1 - y if s.endswith(b" BC") else y, (14 - m) // 12
    y, m = y + 4800 - early, m + 12 * early - 3
    return d + (153 * m + 2) // 5 + 365 * y + y // 4 - y // 100 + y // 400 - 32045 - 2451545
def clock(s):
    """Microseconds of [+-]hours:minutes:seconds[.fraction]."""
    sign, h, m, sec, part = re.search(rb"([-+]?)(\d+):(\d\d):(\d\d)(?:\.(\d+))?", s).groups()
    return (((int(h) * 60 + int(m)) * 60 + int(sec)) * 10**6 + int((part or b"").ljust(6, b"0"))) * (-1 if sign == b"-" else 1)
def endless(form):
    """What infinity and -infinity are: the largest and the smallest number."""
    bits = 8 * struct.calcsize("<" + form) - 1
    return {b"infinity": pack("<" + form, 2**bits - 1), b"-infinity": pack("<" + form, -(2**bits))}
def date(s): return endless("i").get(s) or pack("<i", day(s))
def timestamp(s): return endless("q").get(s) or pack("<q", day(s) * 86400 * 10**6 + clock(s.split(b" ")[1]))
def timetz(s):
    sign, h, m, sec = re.search(rb"([-+])(\d+)(?::(\d+))?(?::(\d+))?$", s).groups()
    return pack("<qi", clock(s), ((int(h) * 60 + int(m or 0)) * 60 + int(sec or 0)) * (1 if sign == b"-" else -1))
def interval(s):
    if s in (b"infinity", b"-infinity"):
        return endless("q")[s] + 2 * endless("i")[s]
    part = {unit: int(n) for n, unit in re.findall(rb"([-+]?\d+) (year|mon|day)", s)}
    return pack("<qii", clock(s) if b":" in s else 0, part.get(b"day", 0), part.get(b"year", 0) * 12 + part.get(b"mon", 0))
def inet(s):
    net = ipaddress.ip_interface(s.decode())
    return bytes([2 if net.version == 4 else 3, net.network.prefixlen]) + net.ip.packed
def bits(s): return pack("<I", len(s)) + bytes(int(s[i:i + 8].ljust(8, b"0"), 2) for i in range(0, len(s), 8))
def char(s): return bytes([int(s[1:], 8)]) if re.fullmatch(rb"\\\d{3}", s) else s or b"\0"
def money(s): return pack("<q", int(re.sub(rb"\D", b"", s)) * (-1 if b"-" in s else 1))
def lsn(s): high, low = s.split(b"/"); return pack("<Q", int(high, 16) << 32 | int(low, 16))
def tid(s): page, row = map(int, s.strip(b"()").split(b",")); return pack("<HHH", page >> 16, page & 0xFFFF, row)
def real(form, nan): return lambda s: pack("<I" if form == "f" else "<Q", nan) if s == b"NaN" else pack("<" + form, float(s))
def integer(form): return lambda s: pack("<" + form, int(s))
def hexadecimal(s): return bytes.fromhex(re.sub(rb"^\\x|[:-]", b"", s).decode())
class Number(str): pass
def jsonb(s):
    """The stored form of jsonb.h: a header, an entry of 4 bytes for every element (keys first, then values), the data behind them."""
    out, code = bytearray(), {"LATIN1": "latin-1"}.get(ENCODING, "utf-8")
    def put(v, scalar=False):
        start = len(out)
        if v is None or v is True or v is False:
            return {None: 0x40000000, True: 0x30000000, False: 0x20000000}[v], 0
        if isinstance(v, bytes) or type(v) is str:
            out.extend(v if isinstance(v, bytes) else v.encode(code, "surrogateescape"))
            return 0, len(out) - start
        out.extend(bytes(-len(out) % 4))
        if isinstance(v, Number):
            n = number(v)
            out.extend(pack("<I", len(n) + 4 << 2) + n)
            return 0x10000000, len(out) - start
        if isinstance(v, dict):
            pairs = sorted(((k.encode(code, "surrogateescape"), x) for k, x in v.items()), key=lambda p: (len(p[0]), p[0]))
            head, v = 0x20000000 + len(pairs), [k for k, _ in pairs] + [x for _, x in pairs]
        else:
            head = 0x40000000 + 0x10000000 * scalar + len(v)
        out.extend(pack("<I", head) + bytes(4 * len(v)))
        entry, total = len(out) - 4 * len(v), 0
        for i, x in enumerate(v):
            kind, size = put(x)
            total += size
            struct.pack_into("<I", out, entry + 4 * i, kind | (size if i % 32 else total | 0x80000000))
        return 0x50000000, len(out) - start
    v = json.loads(s.decode("utf-8", "surrogateescape"), parse_int=Number, parse_float=Number)
    put(v) if isinstance(v, (list, dict)) else put([v], True)
    return bytes(out)

LEAF = {"bool": lambda s: bytes([s == b"t"]), "char": char, "int2": integer("h"), "int4": integer("i"), "int8": integer("q"), "money": money, "oid": integer("I"),
        "xid": integer("I"), "cid": integer("I"), "xid8": integer("Q"), "pg_lsn": lsn, "float4": real("f", 0x7FC00000), "float8": real("d", 0x7FF8000000000000),
        "numeric": lambda s: number(s.decode()), "bytea": hexadecimal, "uuid": hexadecimal, "macaddr": hexadecimal, "macaddr8": hexadecimal, "date": date,
        "timestamp": timestamp, "timestamptz": timestamp, "time": lambda s: pack("<q", clock(s)), "timetz": timetz, "interval": interval, "inet": inet, "cidr": inet,
        "bit": bits, "varbit": bits, "tid": tid, "jsonb": jsonb}
NAMES = {"regclass": "pg_class", "regtype": "pg_type", "regproc": "pg_proc", "regprocedure": "pg_proc", "regoper": "pg_operator", "regoperator": "pg_operator", "regconfig": "pg_ts_config",
         "regdictionary": "pg_ts_dict", "regcollation": "pg_collation", "regnamespace": "pg_namespace", "regrole": "pg_authid", "regdatabase": "pg_database"}
QUOTED = rb'"(?:[^"\\]+|\\.|"")*"'
BOUND = rb'(?:' + QUOTED + rb'|[^][(),"\\]*)'
RANGE = re.compile(rb"empty|[\[(]" + BOUND + rb"," + BOUND + rb"[])]", re.S)
def unquote(s):
    """A column of a row or a bound of a range: nothing is NULL, a quoted text has doubled quotes and backslashes."""
    return re.sub(rb'\\(.)|""', lambda m: m[1] or b'"', s[1:-1], flags=re.S) if s[:1] == b'"' else s or None
def array(s, t):
    given = re.match(rb"((?:\[-?\d+:-?\d+\])+)=", s)
    pairs = [(int(a), int(b)) for a, b in re.findall(rb"\[(-?\d+):(-?\d+)\]", given[1])] if given else []
    items, opened, depth, delimiter = [], [], 0, re.escape(TYPES[t]["delim"].encode())
    for m in re.finditer(rb'([{}])|"((?:[^"\\]+|\\.)*)"|([^{}"\\' + delimiter + rb"]+)", s[given.end() if given else 0:], re.S):
        if m[1] == b"{":
            depth += 1
            opened += [0] * (depth - len(opened))
            opened[depth - 1] += 1
        elif m[1]:
            depth -= 1
        else:
            items.append(re.sub(rb"\\(.)", rb"\1", m[2], flags=re.S) if m[2] is not None else None if m[3] == b"NULL" else m[3])
    lengths = [b // a for a, b in zip(opened, opened[1:] + [len(items)])] if items else []
    lows = [a for a, _ in pairs] or [1] * len(lengths)
    assert not pairs or lengths == [b - a + 1 for a, b in pairs], s[:100]
    return b"\4" + pack(f"<{1 + 2 * len(lengths)}i", len(lengths), *lengths, *lows) + b"".join(value(t, x) for x in items)
def span(s, t):
    if s == b"empty":
        return b"\5\1"
    low, high = (unquote(x) for x in re.fullmatch(rb"[\[(](" + BOUND + rb"),(" + BOUND + rb")[])]", s, re.S).groups())
    flags = 2 * (s[:1] == b"[") + 4 * (s[-1:] == b"]") + 8 * (low is None) + 16 * (high is None)
    return b"\5" + bytes([flags]) + b"".join(value(t, x) for x in (low, high) if x is not None)
def row(columns, values):
    """Virtual generated columns are printed, but they do not count."""
    kept = [(c[1], x) for c, x in zip(columns, values) if c[2] != "v"]
    return b"\3" + b"".join(pack("<H", n) + value(t, x) for n, (t, x) in enumerate(kept, 1)) + b"\0\0"
def value(oid, s):
    t = TYPES[oid]
    if s is None:
        return b"\0"
    if t["kind"] == "d":
        return value(str(t["base"]), s)
    if t["kind"] == "c":
        return row(t["columns"] or [], [unquote(x) for x in re.findall(rb"[(,](" + QUOTED + rb'|[^(),"\\]*)', s, re.S)])
    if t["kind"] == "r":
        return span(s, str(t["sub"]))
    if t["kind"] == "m":
        ranges = RANGE.findall(s, 1)
        return b"\6" + pack("<I", len(ranges)) + b"".join(span(x, str(t["sub"])) for x in ranges)
    if t["core"] and t["name"] in ("int2vector", "oidvector"):
        return b"\4" + pack("<3i", 1, len(s.split()), 0) + b"".join(value("21" if t["name"] == "int2vector" else "26", x) for x in s.split())
    if t["elem"]:
        return array(s, str(t["elem"]))
    if t["core"] and t["name"] in NAMES:
        name = names(t["name"]).get(s.decode())
        if name is None:
            return b"\2" + pack("<I", 0 if s == b"-" else int(s))
        s = name.encode()
    elif t["core"] and t["name"] in LEAF:
        s = LEAF[t["name"]](s)
    return b"\1" + pack("<I", len(s)) + s

# ---- the server ----
SETTINGS = {"quote_all_identifiers": "on", "datestyle": "ISO, MDY", "intervalstyle": "postgres", "timezone": "UTC", "bytea_output": "hex", "extra_float_digits": 3, "lc_monetary": "C", "search_path": "pg_catalog, pg_temp"}
def ask(sql, settings=True):
    first = [x for k, v in SETTINGS.items() for x in ("-c", f"SET {k} = {v if k == 'search_path' else repr(v)}")] if settings else []
    if settings and ENCODING:
        first += ["-c", f"SET client_encoding = '{'SQL_ASCII' if ENCODING == 'SQL_ASCII' else 'UTF8'}'"]
    return subprocess.Popen([os.environ.get("PSQL", "psql"), "-XAtq", "-v", "ON_ERROR_STOP=1", *first, "-c", sql], stdout=subprocess.PIPE)
def answer(sql, settings=True):
    p = ask(sql, settings)
    out = p.communicate()[0]
    return out.decode().rstrip("\n") if p.returncode == 0 else sys.exit("psql failed")
@functools.lru_cache(None)
def names(kind):
    """The identity of every object of this kind, by the text that is printed for it. An overloaded regproc prints no arguments, so it can be mistaken."""
    table = NAMES[kind]
    return json.loads(answer(f"SELECT json_object_agg(oid::{kind}::text, (pg_identify_object('{table}'::regclass, oid, 0)).identity) FROM {table.replace('pg_authid', 'pg_roles')}"))
def load():
    global TYPES, ENCODING
    TYPES = json.loads(answer("""SELECT json_object_agg(t.oid, json_build_object('kind', t.typtype, 'name', t.typname, 'core', t.typnamespace = 'pg_catalog'::regnamespace,
        'base', t.typbasetype::bigint, 'delim', t.typdelim, 'elem', CASE WHEN t.typinput = 'array_in'::regproc THEN t.typelem::bigint ELSE 0 END, 'sub', r.rngsubtype::bigint, 'columns',
        (SELECT json_agg(json_build_array(quote_ident(attname), atttypid::text, attgenerated, format_type(atttypid, atttypmod)) ORDER BY attnum)
         FROM pg_attribute WHERE attrelid = t.typrelid AND attnum > 0 AND NOT attisdropped)))
        FROM pg_type t LEFT JOIN pg_range r ON t.oid IN (r.rngtypid, r.rngmultitypid)"""))
    ENCODING = answer("SHOW server_encoding")
    if ENCODING.startswith("EUC_"):
        sys.exit(f"recompute.py cannot compute text in {ENCODING}")
def compute(table, columns, key, each=False):
    """The number of rows, the sum of the table, and with each=True that of every column."""
    p, rows, sums = ask(f"COPY (SELECT {', '.join(c[0] for c in columns)} FROM {table}) TO STDOUT"), 0, [0] * (1 + each * len(columns))
    letters = {b"b": b"\b", b"f": b"\f", b"n": b"\n", b"r": b"\r", b"t": b"\t", b"v": b"\v"}
    for line in p.stdout:
        cells = [None if x == b"\\N" else re.sub(rb"\\(.)", lambda m: letters.get(m[1], m[1]), x) for x in line[:-1].split(b"\t")]
        values = [row(columns, cells)] + [value(c[1], x) for c, x in zip(columns, cells)] * each
        sums, rows = [(old + int.from_bytes(siphash(key, v), "little")) % 2**128 for old, v in zip(sums, values)], rows + 1
    return (str(rows), *(f"{x:032x}" for x in sums)) if p.wait() == 0 else sys.exit("psql failed")

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--key", type=uuid.UUID); p.add_argument("--compare", action="store_true"); p.add_argument("--vectors"); p.add_argument("table", nargs="*")
    a, TYPES, ENCODING, bad = p.parse_args(), {}, "", 0
    if a.vectors: sys.exit(check_hash(a.vectors))
    load()
    named = " AND c.oid IN (" + ", ".join("'" + x.replace("'", "''") + "'::regclass" for x in a.table) + ")" if a.table else ""
    tables = json.loads(answer(f"""SELECT coalesce(json_agg(json_build_array(format('%I.%I', nspname, relname), c.reltype::text) ORDER BY nspname, relname), '[]')
        FROM pg_class c JOIN pg_namespace n ON n.oid = relnamespace WHERE relkind IN ('r', 'p') AND nspname !~ '^(pg_|information_schema$)' {named}""", False))
    extension = answer("SELECT quote_ident(nspname) FROM pg_extension JOIN pg_namespace n ON n.oid = extnamespace WHERE extname = 'table_sum'") if a.compare else ""
    for table, kind in tables:
        columns = [c for c in TYPES[kind]["columns"] or [] if c[2] != "v"]
        mine = compute(table, columns, a.key.bytes if a.key else bytes(16), a.compare)
        said = "same" if a.compare else ""
        if a.compare:
            key = f", '{a.key}'" if a.key else ""
            sums = answer(f"SELECT count(*), {', '.join(f'{extension}.row_sum(t.{x}{key})' for x in ['*', *(c[0] for c in columns)])} FROM {table} t").split("|")
            if sums != list(mine):
                bad, said = bad + 1, f"DIFFERENT, {sums[0]} rows and {sums[1]} from the extension. Columns: " + ", ".join(f"{c[0]} ({c[3]})" for c, x, y in zip(columns, mine[2:], sums[2:]) if x != y)
        print(" | ".join([table, *mine[:2]] + [said] * a.compare), flush=True)
    sys.exit(bad > 0)
