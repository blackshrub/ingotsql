# Set it up

[build.sh](../build.sh) builds the server. This page is about its settings.

The map is on by default. To repair pages, run `CREATE EXTENSION pg_selfheal` on the primary and set this on both servers:

```
shared_preload_libraries = 'pg_selfheal'
pg_selfheal.source = 'host=one.example,two.example dbname=postgres'
```

The primary then asks the standby, and the standby asks the primary, also after they have changed their roles. If you had the
extension from an earlier version, drop it and create it again.

Add `synchronous_standby_names = '*'` and every commit waits for the standby. Then a disk that forgets costs no confirmed
transaction. `crash_recovery_margin` (60 s) says how far back such a disk may forget. 0 turns this off.

After a power failure IngotSQL asks its synchronous standby whether transactions are missing, and waits until it answers.
The standby needs `hot_standby = on`, which is the default. If there are several, give each its own name with
`cluster_name`. To start without the standby, set `pg_selfheal.fetch_wal` to `off`. If transactions are known to be missing,
the server also needs `ignore_missing_wal = on`. A copy of a data directory does not start when the standby has newer
transactions. Set `pg_selfheal.fetch_wal` to `on` to get them, or to `off` to keep the content of the copy.

## Encrypted connections

Build the server with OpenSSL 3.5 or later, and use a client with it too. Then both agree on their keys with ML-KEM, and
nobody can record the connection now and decrypt it with a quantum computer later. `SHOW ssl_groups` begins with
`?X25519MLKEM768`, and `log_connections` writes the group of every connection to the log. Other clients get in as before. To
refuse them, set:

```
ssl_groups = 'X25519MLKEM768'
ssl_min_protocol_version = 'TLSv1.3'
```

The certificate of the server can be RSA, Ed25519 or ML-DSA. With the last two, let clients use `sslmode=verify-full`, because
a login cannot be bound to such a certificate.
