# IngotSQL

PostgreSQL 19 that notices damaged data and repairs it.

**Early work. Do not keep production data on it yet.** The website, ingotsql.com, is not online yet.

A disk can report success and still return an old page, an empty page, or the page with the same number from another
table. PostgreSQL's checksums accept all three, and the query gives a wrong answer without an error. IngotSQL keeps a
fingerprint of the last written version of every page in a separate map and compares it when the page is read. With a
standby it then fetches the good copy, and the query gets the right answer.

IngotSQL is a series of patches on PostgreSQL 19.0. A PostgreSQL 19 data directory opens in it and can go back.

## Measured so far

| Test | IngotSQL | PostgreSQL 19.0 |
| --- | --- | --- |
| Read 600 damaged pages, no standby | 600 errors, 0 wrong answers | 300 errors, 300 wrong answers |
| Read 600 damaged pages, with a standby | 600 right answers | 300 errors, 300 wrong answers |
| Cut the power at 400 random moments | 0 confirmed transactions lost | 0 confirmed transactions lost |
| PostgreSQL's core, isolation and contrib tests | 600 of 600 pass | 600 of 600 pass |

The map costs some speed, and a disk that confirms a flush and then forgets it still loses transactions, as it does with
PostgreSQL. [evidence/claims.md](evidence/claims.md) lists every claim with its test and raw data, the costs, and what is
not proven.

## Build

```sh
sh build.sh /path/on/a/scratch/disk
```

This downloads PostgreSQL 19.0, checks its SHA-256 and builds it twice: unmodified in `inst/pg19`, and with `patches/` in
`inst/ours`. It needs a C compiler and the development files of OpenSSL, ICU, zstd and libxml2. The commands for the
tests are at the end of [evidence/claims.md](evidence/claims.md).

The map is on by default. To repair pages from a standby, run `CREATE EXTENSION pg_selfheal` and set this on the primary:

```
shared_preload_libraries = 'pg_selfheal'
pg_selfheal.source = 'host=standby.example dbname=postgres'
```

## Next

1. Disks that forget what they confirmed: at startup the primary fetches the missing WAL from the standby.
2. Repair on the standby, a cheaper map, and automatic failover without loss.
3. Speed of transactions, then of analytics.
4. Scale: connections, CPU cores, then several servers.

## Licence

IngotSQL's own code is Apache-2.0 ([LICENSE](LICENSE)). The patches contain parts of PostgreSQL, which stay under the
PostgreSQL License ([patches/COPYRIGHT](patches/COPYRIGHT)). IngotSQL is not affiliated with the PostgreSQL project.
