# IngotSQL

**PostgreSQL that does not take the disk's word for it.** When the disk returns an old page, an empty page or a page of
another table, IngotSQL notices and answers with the right copy from the standby.

It is still PostgreSQL 19 and passes its [600 core, isolation and contrib
tests](evidence/2026-12-27-seven-patches-regress.txt). Your files stay as they are: **[switch with one restart, and go back
the same way](#switch-and-go-back)**.

Early work. Do not keep production data on it yet.

<p>
<picture>
  <source media="(max-width: 1160px) and (prefers-color-scheme: dark)" srcset="pictures/pages-narrow-dark.svg">
  <source media="(max-width: 1160px)" srcset="pictures/pages-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/pages-dark.svg">
  <img src="pictures/pages-light.svg" alt="Out of 600 damaged pages, PostgreSQL 19.0 gave 300 wrong answers without an error and 300 errors, with a standby or not. IngotSQL gave 600 right answers with a standby, and 600 errors and 0 wrong answers without one.">
</picture>
</p>

We damaged these files with a script, 100 pages in each of six ways ([raw
data](evidence/2026-12-27-seven-patches-damage.json)). Real disks do it rarely. A [study of 1.53 million
disks](https://www.usenix.org/conference/fast-08/analysis-data-corruption-storage-stack) (2004 to 2007) found wrong
checksums on 0.66% of the SATA disks and 0.06% of the enterprise disks in their first 17 months, and traces of lost or
misdirected writes on 365 disks.

## What one lost write does

PostgreSQL keeps the checksum of a page inside that page. When the disk loses a write, the old page still has its old
checksum, and the two fit. IngotSQL keeps its fingerprint in a map outside the page.

In [our demo](#break-it-yourself) an account has 100, we pay in 900, and the disk loses that write. Then we ask:

```
             PostgreSQL IngotSQL
primary says        100     1000
standby now         100     1000
log             nothing repaired
```

**A standby alone does not save you.** The first SELECT marks the row as committed. With PostgreSQL 19.0 this writes the
whole old page into the WAL, and the standby, which had 1000, takes it over. `pg_checksums` finds no bad checksum.

## Switch, and go back

IngotSQL opens the data directory of PostgreSQL 19 as it is. Try it on a copy first:

```sh
old=/usr/pgsql-19 new=/path/inst/ours data=/path/to/data
$old/bin/pg_ctl -D $data stop
$new/bin/pg_ctl -D $data start
```

To go back, exchange `old` and `new`, with IngotSQL's settings taken out of `postgresql.conf`.

- **Do my applications change?** No. The SQL parser and the client libraries are PostgreSQL's own, and its tests pass. Other
  extensions and drivers are not tested yet.
- **How long does it stop?** For one restart. Nothing is copied or converted.
- **Could data differ, and nobody notices?** [Our test](bench/damage/swap.py) starts the two in turns, 10 times, also after
  `kill -9`. Each found the rows that the last one had left ([raw data](evidence/2026-12-27-seven-patches-swap.json)).
- **Is there a way back?** Yes. The test went back three times, with everything written since.

If your server was built `--with-lz4`, add that to [build.sh](build.sh), or IngotSQL cannot read its compressed values.

`pg_upgrade` works with copy, link and swap from PostgreSQL 19 ([raw data](evidence/2026-12-27-seven-patches-swap.json)),
and from 15, 16, 17 and 18 ([raw data](evidence/2026-12-27-seven-patches-upgrade.txt)). For Oracle, SQL Server, MySQL and
Db2 there is nothing yet ([roadmap](ROADMAP.md#switch-from-oracle-and-others)).

## What we measured

<p>
<picture>
  <source media="(max-width: 1160px) and (prefers-color-scheme: dark)" srcset="pictures/power-cuts-narrow-dark.svg">
  <source media="(max-width: 1160px)" srcset="pictures/power-cuts-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/power-cuts-dark.svg">
  <img src="pictures/power-cuts-light.svg" alt="After 400 power cuts on a disk that forgets its last 20 flushes, PostgreSQL 19.0 came back wrong without an error 206 times, wrong but reported 17 times, with an error or not at all 68 times, right with a false alarm 6 times and right 103 times. IngotSQL came back right 399 times, and gave 1 error: it asked for a decision before it started.">
</picture>
</p>

Both had a synchronous standby with every confirmed transaction. After 206 cuts PostgreSQL gave wrong answers and no reason
to ask it. Over all cuts 11% of the confirmed transactions were gone. IngotSQL: 399 right, 1 error, nothing lost. In that 1
case the disk had forgotten the first start, the data looked like an old copy, and IngotSQL asked for a decision ([raw
data](evidence/claims.md#a-disk-that-forgets-what-it-confirmed)).

This was with four of our eight patches. With all eight, 400 more cuts came back right, all of them
([first](evidence/2026-12-27-eight-patches-forgetful-disk-1.json),
[second](evidence/2026-12-27-eight-patches-forgetful-disk-2.json),
[third](evidence/2026-12-27-eight-patches-forgetful-disk-3.json),
[fourth](evidence/2026-12-27-eight-patches-forgetful-disk-4.json) run).

<p>
<picture>
  <source media="(max-width: 1160px) and (prefers-color-scheme: dark)" srcset="pictures/databases-narrow-dark.svg">
  <source media="(max-width: 1160px)" srcset="pictures/databases-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/databases-dark.svg">
  <img src="pictures/databases-light.svg" alt="Wrong answers without an error, out of 600 damaged blocks: none from IngotSQL, CockroachDB, YugabyteDB and TiDB, 1 from ClickHouse, 56 from DuckDB, 196 from PostgreSQL and 200 from MySQL.">
</picture>
</p>

Here nobody had a standby, and IngotSQL answered all 600 with an error ([raw
data](evidence/2026-12-27-damaged-files-eight-databases.json)). Three more databases gave no wrong answer.
104 of these blocks held nothing that PostgreSQL's answers need.

More tests:

- 400 power cuts on a disk that keeps its word: [neither lost a confirmed transaction](evidence/claims.md#proven).
- In one staged power cut, just as a new WAL file got its name, PostgreSQL lost [3 of
  74](evidence/2026-12-27-new-wal-name.json) confirmed transactions, IngotSQL none.
- In 22 staged failures of a standby with damaged pages IngotSQL did the right thing [every
  time](evidence/2026-12-27-seven-patches-damaged-standby.json), PostgreSQL [3
  times](evidence/2026-12-27-damaged-standby-postgresql.json).
- Somebody who records a connection today cannot open it with a quantum computer later. PostgreSQL 19 has this switched off
  ([three tests](evidence/claims.md#connections-that-somebody-records-today)). It needs OpenSSL 3.5.

## How it works

<p>
<picture>
  <source media="(max-width: 1160px) and (prefers-color-scheme: dark)" srcset="pictures/read-narrow-dark.svg">
  <source media="(max-width: 1160px)" srcset="pictures/read-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/read-dark.svg">
  <img src="pictures/read-light.svg" alt="A page comes from the disk and does not fit its fingerprint, which is kept outside the page. The right copy comes from the standby, the query gets the right answer, and the page on the disk is repaired.">
</picture>
</p>

When a page from the disk does not fit its fingerprint, the query waits for the right copy from the standby, and the disk is
repaired. A standby repairs itself from the primary. After a power cut the server first fetches what is missing from its
synchronous standby.

## What it costs

<p>
<picture>
  <source media="(max-width: 1160px) and (prefers-color-scheme: dark)" srcset="pictures/cost-narrow-dark.svg">
  <source media="(max-width: 1160px)" srcset="pictures/cost-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/cost-dark.svg">
  <img src="pictures/cost-light.svg" alt="Extra time against PostgreSQL 19.0, median: checkpoint after 300 new tables +8.0% in memory and +0.1% on a disk, scan of a table +5.6% in memory and +6.1% on a disk, write −0.2% in memory and +4.3% on a disk, 300 new tables +2.5% in memory and +2.9% on a disk, read +1.6% in memory and +1.8% on a disk, load −3.5% in memory and −7.4% on a disk.">
</picture>
</p>

On a rented server with no other load, scanning a whole table took 6% longer, a write transaction on a disk 4%, a read
transaction 2%. The largest cost is a checkpoint right after 300 new tables: 8.0% in memory (6.1 to 11.1), 0.1% on a disk.
New tables took 2.5% and 2.9% longer, loading less time ([memory](evidence/2026-12-27-map-cost-memory.json),
[disk](evidence/2026-12-27-map-cost-disk.json)).

A start after a power cut takes [14.9 s instead of 7.3 s](evidence/2026-12-26-margin.json), and with a small database [546
ms](evidence/2026-12-26-powercut-ours-repeat.json) instead of [173 ms](evidence/2026-12-26-powercut-postgresql-repeat.json).
More WAL stays on the disk: 992 MB against [560 MB](evidence/2026-12-26-margin.json) in the first minute, and in one run
2,016 MB against [864 MB](evidence/2026-12-26-margin-warm.json) after 100 s.

## Break it yourself

What the build needs on Ubuntu 24.04 or Debian 12:

```sh
sudo apt-get install build-essential bison flex perl pkg-config patch curl bzip2 \
  libicu-dev libssl-dev liblz4-dev libzstd-dev libxml2-dev libreadline-dev zlib1g-dev
```

Then, as a normal user:

```sh
sh build.sh /path/on/a/scratch/disk
sh bench/demo.sh /path/on/a/scratch/disk
```

This builds PostgreSQL 19.0 twice, unmodified and with `patches/`, loses one write in each and asks for the balance.

[The commands for all other tests](evidence/claims.md#repeat-it)

## Set it up

The map is on by default. To repair pages, run `CREATE EXTENSION pg_selfheal` on the primary and set this on both servers:

```
shared_preload_libraries = 'pg_selfheal'
pg_selfheal.source = 'host=one.example,two.example dbname=postgres'
```

Add `synchronous_standby_names = '*'`. With it, [800 power cuts](#what-we-measured) on a disk that forgot its last 20
flushes cost no confirmed transaction. The rest is in [docs/setup.md](docs/setup.md).

## One edition

Everything is in this repository, our own code under Apache-2.0 and what comes from PostgreSQL under its license. We sell no
edition with more in it. What others keep for paying customers is [on our roadmap](ROADMAP.md#one-edition).

## What is missing

- No outside review, and no production data so far.
- No failover of its own: your tools have to switch to the standby.
- Analytics are slow. ClickBench takes [3,488 s](evidence/2026-12-27-clickbench.json), against 2,967 s with PostgreSQL, 34.0
  s with DuckDB and 15.8 s with ClickHouse.
- The map does not cover WAL, the control file, the commit log and the free space map. Pages not written since the switch
  have only their checksum.
- Power cuts were tested in virtual machines with ext4, not on real hardware.

More under [Not proven](evidence/claims.md#not-proven).

## Where it goes

We want to beat PostgreSQL, CockroachDB, YugabyteDB, TiDB, Vitess, ClickHouse and DuckDB, with tests that anyone can repeat.
Most of this is not measured yet. [ROADMAP.md](ROADMAP.md) says what comes next and what counts as a win.

## License

[LICENSE](LICENSE) and [patches/COPYRIGHT](patches/COPYRIGHT). IngotSQL is not affiliated with the PostgreSQL project.
