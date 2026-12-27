#!/usr/bin/python3
"""Somebody in the middle ends the encryption of a client and opens a connection of their own to the real server. The client
does not check certificates (sslmode=require, the most that works without a file with a CA). SCRAM can still notice the
attack, because the client binds its password to the certificate that it sees. The attacker tries to talk both sides out of it:

  pass on     hands everything on as it is
  hide        tells the client that the server does not know channel binding
  other host  asks the server for its host with an Ed25519 certificate, which nothing can be bound to, and hides as well

ML-DSA, the kind of certificate for the time of quantum computers, is like Ed25519 in this. Run it through ../damage/sandbox.sh.
"""
import argparse, json, socket, ssl, struct, subprocess, sys, threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ASK_FOR_TLS = struct.pack("!II", 8, 80877103)
CASES = [("RSA", "rsa.test", "pass on"), ("RSA", "rsa.test", "hide"), ("RSA and Ed25519", "ed25519.test", "other host"), ("Ed25519", "ed25519.test", "hide")]


def pump(source, target):
    try:
        while data := source.recv(65536):
            target.sendall(data)
    except OSError:
        pass
    for s in (source, target):
        try:
            s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def exactly(s, n):
    data = b""
    while len(data) < n:
        more = s.recv(n - len(data))
        if not more:
            raise ConnectionError("closed")
        data += more
    return data


def middle(listener, port, name, hide, cert, seen):
    client = listener.accept()[0]
    assert exactly(client, 8) == ASK_FOR_TLS
    client.sendall(b"S")
    mine, any_cert = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER), ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    mine.load_cert_chain(f"{cert}.crt", f"{cert}.key")
    any_cert.check_hostname, any_cert.verify_mode = False, ssl.CERT_NONE
    client = mine.wrap_socket(client, server_side=True)
    server = socket.create_connection(("127.0.0.1", port))
    server.sendall(ASK_FOR_TLS)
    assert server.recv(1) == b"S"
    server = any_cert.wrap_socket(server, server_hostname=name)
    client_to_server = threading.Thread(target=pump, args=(client, server), daemon=True)
    client_to_server.start()
    kind, size = struct.unpack("!cI", exactly(server, 5))      # the server's first message lists the ways to log in
    body = exactly(server, size - 4)
    seen["offered"] = [x.decode() for x in body[4:].split(b"\0") if x]
    if hide:
        body = body.replace(b"SCRAM-SHA-256-PLUS\0", b"")
    client.sendall(struct.pack("!cI", kind, len(body) + 4) + body)
    pump(server, client)


def test(a, name, bindir, port):
    b, d = Path(bindir), Path(a.work) / name
    data, env, r = d / "data", {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": str(d)}, []
    d.mkdir()

    def cmd(*x):
        p = subprocess.run([str(y) for y in x], env=env, capture_output=True, text=True, timeout=60)
        if p.returncode:
            raise RuntimeError(f"{x[0]}: {p.stderr.strip()}")

    cmd(b / "initdb", "-D", data, "-U", "postgres", "-A", "trust", "--no-sync", "--locale=C")
    for kind, algorithm in (("rsa", "rsa:2048"), ("ed25519", "ed25519"), ("attacker", "rsa:2048")):
        cmd("openssl", "req", "-new", "-x509", "-nodes", "-newkey", algorithm, "-subj", f"/CN={kind}.test", "-days", "9", "-keyout", data / f"{kind}.key", "-out", data / f"{kind}.crt")
        (data / f"{kind}.key").chmod(0o600)
    with open(data / "postgresql.conf", "a") as f:
        f.write(f"listen_addresses = '127.0.0.1'\nport = {port}\nunix_socket_directories = '{d}'\nssl = on\nssl_sni = on\nfsync = off\n")
    (data / "pg_hba.conf").write_text("local all all trust\nhostssl all all 127.0.0.1/32 scram-sha-256\n")
    for n, (hosts, asks_for, trick) in enumerate(CASES):
        (data / "pg_hosts.conf").write_text("".join(f"{k}.test {k}.crt {k}.key\n" for k in ("rsa", "ed25519") if k in hosts.lower()))
        cmd(b / "pg_ctl", "-s", "-w", "-D", data, "-l", d / "log", "start")
        cmd(b / "psql", "-Xq", "-h", d, "-p", port, "-U", "postgres", "-c", "ALTER USER postgres PASSWORD 'secret'")
        wants = "ed25519.test" if hosts == "Ed25519" else "rsa.test"
        with socket.create_server(("127.0.0.1", 0)) as listener:
            seen, at = {}, listener.getsockname()[1]
            threading.Thread(target=middle, args=(listener, port, asks_for, trick != "pass on", data / "attacker", seen), daemon=True).start()
            log_in = lambda to: subprocess.run([str(b / "psql"), "-XAtq", "-c", "SELECT 'in'", f"host={wants} hostaddr=127.0.0.1 port={to} user=postgres dbname=postgres sslmode=require"],
                                               env={**env, "PGPASSWORD": "secret"}, capture_output=True, text=True, timeout=30)
            honest, attacked = log_in(port), log_in(at)
        r.append({"hosts": hosts, "client_wants": wants, "attacker_asks_for": asks_for, "trick": trick, "server_offered": seen.get("offered"), "login_without_attacker": honest.returncode == 0,
                  "attack_noticed": attacked.returncode != 0, "client_says": (attacked.stderr.strip().splitlines() or [""])[0].split("failed: ")[-1]})
        cmd(b / "pg_ctl", "-s", "-w", "-m", "fast", "-D", data, "stop")
    return {"engine": name, "cases": r}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", required=True)
    ap.add_argument("--engine", action="append", required=True, metavar="NAME=BINDIR", help="the last one has to pass")
    a = ap.parse_args()
    engines = [x.split("=", 1) for x in a.engine]
    with ThreadPoolExecutor(len(engines)) as pool:
        results = list(pool.map(lambda x: test(a, *x[1], 5611 + x[0]), enumerate(engines)))
    (Path(a.work) / "middle.json").write_text(json.dumps(results, indent=1))
    for r in results:
        for c in r["cases"]:
            print(f"{r['engine']:<12}{c['hosts']:<17}{c['trick']:<12}login {'works' if c['login_without_attacker'] else 'FAILS'}, attack {'noticed' if c['attack_noticed'] else 'NOT NOTICED'}: {c['client_says']}")
    ok = all(c["attack_noticed"] and c["login_without_attacker"] for c in results[-1]["cases"] if "RSA" in c["hosts"])
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
