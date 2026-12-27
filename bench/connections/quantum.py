#!/usr/bin/python3
"""Whoever records a connection today can decrypt it once there is a large quantum computer, unless client and server
agree on their key with ML-KEM. This looks at what two sides of the same version do with the settings that initdb leaves:

  key exchange   the group that a new client gets, and one that could use ML-KEM but sends a key for X25519 at first
  certificates   password logins with each kind of server certificate and each value of channel_binding, and of a client
                 with an older OpenSSL. ML-DSA is the kind that a quantum computer cannot forge

Every engine has to be built with OpenSSL 3.5 or later. Run it through ../damage/sandbox.sh.
"""
import argparse, ctypes, json, os, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

KINDS = ["rsa:2048", "ed25519", "ML-DSA-65", "ML-DSA-87"]
BINDINGS = ["prefer", "disable", "require"]
REFUSAL = "channel binding is required, but server did not offer an authentication method that supports channel binding"


def probe(lib):
    "Connects once with the libpq in this directory and prints what the client sees. libpq brings its own OpenSSL along."
    pq = ctypes.CDLL(f"{lib}/libpq.so.5")
    pq.PQconnectdb.restype = pq.PQsslStruct.restype = ctypes.c_void_p
    pq.PQerrorMessage.restype = pq.PQsslAttribute.restype = pq.OpenSSL_version.restype = ctypes.c_char_p
    conn = ctypes.c_void_p(pq.PQconnectdb(b""))
    r = {"client": pq.OpenSSL_version(0).decode(), "connected": pq.PQstatus(conn) == 0}
    if not r["connected"]:
        r["error"] = pq.PQerrorMessage(conn).decode().strip().split("failed: ")[-1]
    else:
        r["protocol"] = pq.PQsslAttribute(conn, b"protocol").decode()
        try:
            pq.SSL_get0_group_name.restype = ctypes.c_char_p
            r["key_exchange"] = pq.SSL_get0_group_name(ctypes.c_void_p(pq.PQsslStruct(conn, b"OpenSSL"))).decode()
        except AttributeError:      # OpenSSL before 3.2 cannot say it
            pass
    print(json.dumps(r))


def test(a, name, bindir, port):
    b, d = Path(bindir), Path(a.work) / name
    data, env = d / "data", {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
    d.mkdir()

    def cmd(*x):
        p = subprocess.run([str(y) for y in x], env=env, capture_output=True, text=True, timeout=60)
        if p.returncode:
            raise RuntimeError(f"{x[0]}: {p.stderr.strip()}")
        return p.stdout.strip()

    def connect(libdir, binding):
        return json.loads(subprocess.run([sys.executable, "-I", __file__, "--probe", libdir], capture_output=True, text=True, check=True, timeout=60, env={
            **env, "PGHOST": "127.0.0.1", "PGPORT": str(port), "PGUSER": "postgres", "PGDATABASE": "postgres", "PGPASSWORD": "secret",
            "PGSSLMODE": "require", "PGCHANNELBINDING": binding, "HOME": str(d)}).stdout)

    cmd(b / "initdb", "-D", data, "-U", "postgres", "-A", "trust", "--no-sync", "--locale=C")
    with open(data / "postgresql.conf", "a") as f:
        f.write(f"listen_addresses = '127.0.0.1'\nport = {port}\nunix_socket_directories = '{d}'\nssl = on\nfsync = off\nlog_connections = on\n")
    (data / "pg_hba.conf").write_text("local all all trust\nhostssl all all 127.0.0.1/32 scram-sha-256\n")
    r = {"engine": name, "version": cmd(b / "postgres", "--version"), "certificates": {}}
    for kind in KINDS:
        cmd(a.openssl, "req", "-new", "-x509", "-nodes", "-newkey", kind, "-subj", "/CN=localhost", "-days", "9", "-keyout", data / "server.key", "-out", data / "server.crt")
        (data / "server.key").chmod(0o600)
        log = d / f"log-{kind.replace(':', '-')}"
        cmd(b / "pg_ctl", "-s", "-w", "-D", data, "-l", log, "start")
        psql = [b / "psql", "-XAtq", "-h", d, "-p", port, "-U", "postgres", "-c"]
        cmd(*psql, "ALTER USER postgres PASSWORD 'secret'")
        seen = {binding: connect(b.parent / "lib", binding) for binding in BINDINGS}
        if kind == KINDS[0]:
            r["ssl_groups"] = cmd(*psql, "SHOW ssl_groups")
            r["key_exchange"] = seen["prefer"].get("key_exchange")
            r["log"] = re.search(r"SSL enabled \(.*\)", log.read_text())[0]
            said = subprocess.run([a.openssl, "s_client", "-starttls", "postgres", "-connect", f"127.0.0.1:{port}", "-groups", "*X25519:X25519MLKEM768"],
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, timeout=60).stdout
            r["key_for_x25519_first"] = re.search(r"(?:Negotiated TLS1.3 group|Peer Temp Key): (\w+)", said)[1]
        r["certificates"][kind] = {**seen, "older client": connect(a.older, "disable")}
        cmd(b / "pg_ctl", "-s", "-w", "-m", "fast", "-D", data, "stop")
    r["logins_with_defaults"] = {k: v["prefer"]["connected"] for k, v in r["certificates"].items()}
    return r


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", required=True)
    ap.add_argument("--vanilla", required=True, help="bin directory of PostgreSQL")
    ap.add_argument("--ours", required=True, help="bin directory of our build")
    ap.add_argument("--older", required=True, help="lib directory of a libpq that uses an older OpenSSL")
    ap.add_argument("--openssl", default="openssl", help="the program openssl, 3.5 or later")
    a = ap.parse_args()
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda x: test(a, *x), [("postgresql", a.vanilla, 5599), ("ours", a.ours, 5600)]))
    (Path(a.work) / "quantum.json").write_text(json.dumps(results, indent=1))
    for r in results:
        print(f"{r['engine']}: {r['version']}\n  ssl_groups {r['ssl_groups']}, key exchange {r['key_exchange']}, with a key for X25519 at first {r['key_for_x25519_first']}\n  the log says: {r['log']}")
        for kind, seen in r["certificates"].items():
            print(f"  {kind:<10}" + ", ".join(f"{k}: {'ok' if v['connected'] else v['error']}" for k, v in seen.items()))
    ours, version = results[1], lambda v: tuple(int(x) for x in re.search(r"(\d+)\.(\d+)", v["client"]).groups())
    rsa, others = ours["certificates"][KINDS[0]], [ours["certificates"][k] for k in KINDS[1:]]
    ok = {"both sides use ML-KEM": "MLKEM" in ours["key_exchange"] and "MLKEM" in ours["key_for_x25519_first"] and "MLKEM" in ours["log"],
          "every certificate allows logins with the defaults": all(ours["logins_with_defaults"].values()),
          "channel binding still works with RSA": rsa["require"]["connected"],
          "and is refused where there is nothing to bind to": all(REFUSAL in x["require"].get("error", "") for x in others),
          "a client with an older OpenSSL gets in with RSA": rsa["older client"]["connected"] and version(rsa["older client"]) < (3, 5) <= version(rsa["prefer"])}
    for what, right in ok.items():
        print(f"{'ok' if right else 'NOT OK'}: {what}")
    ok = all(ok.values())
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    probe(sys.argv[2]) if sys.argv[1:2] == ["--probe"] else main()
