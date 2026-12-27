# IngotSQL

PostgreSQL 19 that notices damaged data and repairs it.

**Early work. Do not keep production data on it yet.** The website, ingotsql.com, is not online yet.

A disk can report success and still return an old page, an empty page, or the page with the same number from another
table. PostgreSQL's checksums accept all three, and the query gives a wrong answer without an error. IngotSQL keeps a
fingerprint of the last written version of every page in a separate map and compares it when the page is read. With a
standby it then fetches the good copy, and the query gets the right answer. A standby repairs its own pages with copies from
the primary.

A disk can also confirm a write that is still in its cache. After a power cut the newest transactions are then gone, and
PostgreSQL starts without a word. IngotSQL starts further back and fetches what is missing from the standby.

IngotSQL is a series of patches on PostgreSQL 19.0. A PostgreSQL 19 data directory opens in it and can go back.

## Measured so far

| Test | IngotSQL | PostgreSQL 19.0 |
| --- | --- | --- |
| Read 600 damaged pages, no standby | 600 errors, 0 wrong answers | 300 errors, 300 wrong answers |
| Read 600 damaged pages, with a standby | 600 right answers | 300 errors, 300 wrong answers |
| Cut the power at 400 random moments | 0 confirmed transactions lost | 0 confirmed transactions lost |
| The same with a synchronous standby, on a disk that forgets its last 20 flushes | 0 confirmed transactions lost. After 1 of 400 cuts the server asked for a decision before it started | 11% of the confirmed transactions lost, counted over all cuts. 206 of 400 cuts gave wrong answers without an error |
| Cut the power, staged, in the moment in which a WAL file gets its name | 0 confirmed transactions lost | 3 of 74 lost |
| Damage a page of the standby in 22 staged situations | 22 end as they should | 3 end as they should. In 14 the standby stops |
| Damage one block of a table's files, 600 times, no standby | 0 wrong answers | 196 wrong answers |
| PostgreSQL's core, isolation and contrib tests | 600 of 600 pass | 600 of 600 pass |

These protections cost some speed. On a rented server that did nothing else, the scan of a whole table took 6% longer than
with PostgreSQL 19, a write transaction on a disk 4% and a read transaction 2%. Loading a table took 3.5% to 7.4% less time.
A start after a power cut takes two to three times as long.
[evidence/claims.md](evidence/claims.md) lists every claim with its test and raw data, the costs, and what is not proven.

## Build

```sh
sh build.sh /path/on/a/scratch/disk
```

This downloads PostgreSQL 19.0, checks its SHA-256 and builds it twice: unmodified in `inst/pg19`, and with `patches/` in
`inst/ours`. It needs a C compiler and the development files of OpenSSL, ICU, zstd and libxml2. The commands for the
tests are at the end of [evidence/claims.md](evidence/claims.md).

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

## Next

The goal is to beat PostgreSQL, CockroachDB, YugabyteDB, TiDB, Vitess, ClickHouse and DuckDB, and to prove it with tests
that anyone can repeat. In analytics we are far behind. The 43 queries of ClickBench take 3,488 s with our build, 2,967 s
with PostgreSQL, 34 s with DuckDB and 16 s with ClickHouse. With one damaged block, 600 times, CockroachDB, YugabyteDB and
TiDB gave no wrong answer either. ClickHouse gave 1, DuckDB 56, and MySQL, which Vitess uses, 200. Everything else is still
open. [ROADMAP.md](ROADMAP.md) lists every measurement, what counts as a win, and the order of work.

## Licence

IngotSQL's own code is Apache-2.0 ([LICENSE](LICENSE)). The patches contain parts of PostgreSQL, which stay under the
PostgreSQL License ([patches/COPYRIGHT](patches/COPYRIGHT)). IngotSQL is not affiliated with the PostgreSQL project.
