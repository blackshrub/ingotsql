# IngotSQL

**PostgreSQL that does not take the disk's word for it.** When the disk returns an old page, an empty page or a page of
another table, IngotSQL notices and answers with the right copy from the standby.

It is still PostgreSQL 19: the same [600 core, isolation and contrib tests](evidence/2026-12-27-seven-patches-regress.txt)
pass, and a data directory [opens in it and goes back](evidence/2026-12-27-seven-patches-swap.json).

Early work. Do not keep production data on it yet.

<p>
<picture>
  <source media="(max-width: 767px) and (prefers-color-scheme: dark)" srcset="pictures/pages-narrow-dark.svg">
  <source media="(max-width: 767px)" srcset="pictures/pages-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/pages-dark.svg">
  <img src="pictures/pages-light.svg" alt="Out of 600 damaged pages, PostgreSQL 19.0 gave 300 wrong answers without an error and 300 errors, with a standby or not. IngotSQL gave 600 right answers with a standby, and 600 errors and 0 wrong answers without one.">
</picture>
</p>

[Raw data](evidence/2026-12-27-seven-patches-damage.json) of this test, and [every claim](evidence/claims.md) with its own.

## What a disk does to you today

PostgreSQL keeps the checksum of a page inside that page. When the disk loses a write, the old page is still there with its
old checksum, and the two fit. The query gets the old balance, and nobody is told. A better checksum would fit just as well,
so IngotSQL keeps the fingerprint somewhere else.

| The disk | PostgreSQL 19.0 | IngotSQL |
| --- | --- | --- |
| loses a write | old balance, no error | right balance |
| returns an empty page | rows missing, no error | all rows |
| forgets a confirmed write in a power cut | 206 of 400 wrong, no error | 399 of 400 right, 1 question |

Both had a standby. The first two came out the same [100 times out of 100](evidence/2026-12-27-seven-patches-damage.json).

**A standby alone does not save you.** In [our demo](#break-it-yourself) the first SELECT marks the row as committed. With
PostgreSQL 19.0 this writes the whole old page into the WAL, and the standby, which had the right balance of 1000, takes it
over. Now both say 100, the log says nothing, and `pg_checksums` finds no bad checksum.

## What we measured

<p>
<picture>
  <source media="(max-width: 767px) and (prefers-color-scheme: dark)" srcset="pictures/power-cuts-narrow-dark.svg">
  <source media="(max-width: 767px)" srcset="pictures/power-cuts-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/power-cuts-dark.svg">
  <img src="pictures/power-cuts-light.svg" alt="After 400 power cuts on a disk that forgets its last 20 flushes, PostgreSQL 19.0 came back wrong without an error 206 times, wrong but reported 17 times, with an error or not at all 68 times, right with a false alarm 6 times and right 103 times. IngotSQL came back right 399 times, and once it asked for a decision before it started.">
</picture>
</p>

Both had a synchronous standby that still had every confirmed transaction. After 206 cuts PostgreSQL gave no reason to ask
it. [11% of the confirmed transactions](evidence/claims.md#a-disk-that-forgets-what-it-confirmed) were gone, counted over all
cuts. IngotSQL lost none.

Raw data: PostgreSQL [1](evidence/2026-12-26-forgetful-disk-postgresql-1.json)
[2](evidence/2026-12-26-forgetful-disk-postgresql-2.json) [3](evidence/2026-12-26-forgetful-disk-postgresql-3.json)
[4](evidence/2026-12-26-forgetful-disk-postgresql-4.json), IngotSQL with four of its seven patches
[1](evidence/2026-12-26-forgetful-disk-ours-1.json) [2](evidence/2026-12-26-forgetful-disk-ours-2.json)
[3](evidence/2026-12-26-forgetful-disk-ours-3.json) [4](evidence/2026-12-26-forgetful-disk-ours-4.json), and the same
result with all seven [1](evidence/2026-12-27-seven-patches-forgetful-disk-1.json)
[2](evidence/2026-12-27-seven-patches-forgetful-disk-2.json) [3](evidence/2026-12-27-seven-patches-forgetful-disk-3.json)
[4](evidence/2026-12-27-seven-patches-forgetful-disk-4.json).

<p>
<picture>
  <source media="(max-width: 767px) and (prefers-color-scheme: dark)" srcset="pictures/databases-narrow-dark.svg">
  <source media="(max-width: 767px)" srcset="pictures/databases-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/databases-dark.svg">
  <img src="pictures/databases-light.svg" alt="Wrong answers without an error, out of 600 damaged blocks: none from IngotSQL, CockroachDB, YugabyteDB and TiDB, 1 from ClickHouse, 56 from DuckDB, 196 from PostgreSQL and 200 from MySQL.">
</picture>
</p>

Four databases gave no wrong answer, and IngotSQL is one of them
([raw data](evidence/2026-12-27-damaged-files-eight-databases.json)). PostgreSQL has 196 here and 300 in the first picture,
because here every row had been changed once, and 104 of the damaged blocks held nothing that an answer needs. MySQL stands
for Vitess, which keeps its tables in it.

Three more tests:

- 400 power cuts on a disk that keeps its word: neither lost a confirmed transaction (IngotSQL
  [1](evidence/2026-12-26-powercut-ours-1.json) [2](evidence/2026-12-26-powercut-ours-2.json), PostgreSQL
  [1](evidence/2026-12-26-powercut-postgresql-1.json) [2](evidence/2026-12-26-powercut-postgresql-2.json)).
- A power cut in the moment in which a WAL file gets its name: PostgreSQL lost
  [3 of 74](evidence/2026-12-27-new-wal-name.json) confirmed transactions, IngotSQL none.
- A damaged page on the standby, in 22 staged situations: IngotSQL ended
  [all 22](evidence/2026-12-27-seven-patches-damaged-standby.json) as it should, PostgreSQL
  [3](evidence/2026-12-27-damaged-standby-postgresql.json). In 14 its standby stopped.

## How it works

<p>
<picture>
  <source media="(max-width: 767px) and (prefers-color-scheme: dark)" srcset="pictures/read-narrow-dark.svg">
  <source media="(max-width: 767px)" srcset="pictures/read-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/read-dark.svg">
  <img src="pictures/read-light.svg" alt="A page comes from the disk and does not fit its fingerprint, which is kept outside the page. The right copy comes from the standby, the query gets the right answer, and the page on the disk is repaired.">
</picture>
</p>

IngotSQL keeps a fingerprint of the last written version of every page in a map outside the page. When a page comes in from
the disk, the two are compared. If they do not fit, the query waits, the right copy comes from the standby, and the page on
the disk is repaired. A standby repairs its own pages the same way, with copies from the primary. After a power cut the
server starts further back, and fetches what is missing from its synchronous standby before it answers the first query.

## What it costs

<p>
<picture>
  <source media="(max-width: 767px) and (prefers-color-scheme: dark)" srcset="pictures/cost-narrow-dark.svg">
  <source media="(max-width: 767px)" srcset="pictures/cost-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/cost-dark.svg">
  <img src="pictures/cost-light.svg" alt="Extra time against PostgreSQL 19.0, median: read +1.6% in memory and +1.8% on a disk, write −0.2% in memory and +4.3% on a disk, scan of a table +5.6% in memory and +6.1% on a disk, load −3.5% in memory and −7.4% on a disk.">
</picture>
</p>

On a rented server that did nothing else, the scan of a whole table took 6% longer, a write transaction on a disk 4% and a
read transaction 2% ([memory](evidence/2026-12-27-map-cost-memory.json), [disk](evidence/2026-12-27-map-cost-disk.json)).
Loading took less time, because WAL files are made in advance. A start after a power cut takes two to three times as long:
[14.9 s against 7.3 s](evidence/2026-12-26-margin.json), and with a small database
[533 ms](evidence/2026-12-26-powercut-ours-repeat.json) against
[169 ms](evidence/2026-12-26-powercut-postgresql-repeat.json). In the first minute 992 MB of WAL stay on the disk, against
[560 MB](evidence/2026-12-26-margin.json).

## Break it yourself

```sh
sh build.sh /path/on/a/scratch/disk
sh bench/demo.sh /path/on/a/scratch/disk
```

The first line downloads PostgreSQL 19.0, checks its SHA-256 and builds it twice: unmodified in `inst/pg19`, and with
`patches/` in `inst/ours`. It needs a C compiler and the development files of OpenSSL, ICU, zstd and libxml2. The second line
loses one write in each and asks for the balance. Run it as a normal user, not as root.

```
Account 1 has a balance of 100, and we pay in 900. The disk says that it wrote
the new page, but it still has the old one. Both servers have data checksums
on and a standby with the new balance.

The server is asked for the balance:
  PostgreSQL 19.0    100
  IngotSQL          1000

What the log of PostgreSQL says about the page: nothing
What the log of IngotSQL says about the page:
  page verification failed, block 0 is not the version that was last written
  invalid page in block 0 of relation "base/5/16388"
  repaired block 0 of relation "base/5/16388" with the copy of the standby

The standby is asked. It had 1000 before we asked the server:
  PostgreSQL 19.0    100
  IngotSQL          1000

The standby is off, and the server reads the page from its disk again:
  PostgreSQL 19.0    100
  IngotSQL          1000

We copied the page before the payment and put it back while the server was off.
PostgreSQL's checksum was right all the time, because the old page has its own.
pg_checksums read PostgreSQL's files with the old page in them. Bad checksums: 0
```

[The commands for all other tests](evidence/claims.md#repeat-it)

## Set it up

The map is on by default. To repair pages, run `CREATE EXTENSION pg_selfheal` on the primary and set this on both servers:

```
shared_preload_libraries = 'pg_selfheal'
pg_selfheal.source = 'host=one.example,two.example dbname=postgres'
```

Add `synchronous_standby_names = '*'`, and a disk that forgets up to a minute of writes costs no confirmed transaction. The
rest is in [docs/setup.md](docs/setup.md).

## One edition

Everything is in this repository, under Apache-2.0. We sell no edition with more in it.
[What others keep for paying customers](ROADMAP.md#one-edition) goes on the list of this one.

## What is missing

- No outside review, and no production data so far.
- No failover of its own. Your own tools have to switch to the standby.
- Analytics are slow. The 43 queries of ClickBench take [3,488 s](evidence/2026-12-27-clickbench.json), against 2,967 s with
  PostgreSQL, 34.0 s with DuckDB and 15.8 s with ClickHouse.
- The map does not cover WAL, the control file, the commit log and the free space map. Pages that nobody has written since
  the move from PostgreSQL 19 have only their checksum until the next write.
- Power cuts were tested in virtual machines with ext4, not on real hardware.

More under [Not proven](evidence/claims.md#not-proven).

## Where it goes

We want to beat PostgreSQL, CockroachDB, YugabyteDB, TiDB, Vitess, ClickHouse and DuckDB, with tests that anyone can repeat.
Most of this is not measured yet. Failover without loss comes next, then transactions, analytics and many servers.
[ROADMAP.md](ROADMAP.md) has every
measurement and what counts as a win.

Questions and faults: [GitHub issues](https://github.com/blackshrub/ingotsql/issues). The website, ingotsql.com, is not
online yet.

## License

IngotSQL's own code is Apache-2.0 ([LICENSE](LICENSE)). The patches contain parts of PostgreSQL, which stay under the
PostgreSQL License ([patches/COPYRIGHT](patches/COPYRIGHT)). IngotSQL is not affiliated with the PostgreSQL project.
