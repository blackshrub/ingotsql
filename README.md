# IngotSQL

**PostgreSQL that does not take the disk's word for it.** When the disk returns an old page, an empty page or a page of
another table, IngotSQL notices and answers with the right copy from the standby.

It is still PostgreSQL 19 and passes its [600 core, isolation and contrib
tests](evidence/2026-12-28-ten-patches-regress.txt). **[Move a running PostgreSQL 19 here with
four commands, and go back the same way](#switch-and-go-back)**.

Early work. Try it with a copy of your server first, and do not keep production data on it yet. On XFS
[`ingotsql-clone`](docs/clone.md) makes that copy out of the running server, and it takes almost no space at first.

The main numbers in pictures: [ingotsql.com](https://ingotsql.com). Two guides there are for any PostgreSQL server:
[fix the error "invalid page in block"](https://ingotsql.com/invalid-page-in-block), and [turn on data checksums and see what
they miss](https://ingotsql.com/data-checksums).

<p>
<picture>
  <source media="(max-width: 1279px) and (prefers-color-scheme: dark)" srcset="pictures/pages-narrow-dark.svg">
  <source media="(max-width: 1279px)" srcset="pictures/pages-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/pages-dark.svg">
  <img src="pictures/pages-light.svg" alt="Out of 600 damaged pages, PostgreSQL 19.0 gave 300 wrong answers without an error and 300 errors, with a standby or not. IngotSQL gave 600 right answers with a standby, and 600 errors and 0 wrong answers without one.">
</picture>
</p>

We damaged these files with a script, 100 pages in each of six ways ([raw
data](evidence/2026-12-27-seven-patches-damage.json)). Real disks do it rarely. A [study of 1.53 million
disks](https://www.usenix.org/conference/fast-08/analysis-data-corruption-storage-stack) (2004 to 2007) found wrong
checksums on 0.66% of the SATA disks and 0.06% of the enterprise disks in their first 17 months, and traces of lost or
misdirected writes on 365 disks.

## Switch, and go back

Keep the server that you have. IngotSQL runs next to it until you trust it. Then your old server becomes the way back.

| You run | What works today |
| --- | --- |
| PostgreSQL 19 | The four commands below, or [one restart on the same files](docs/switch.md#on-the-same-files) |
| PostgreSQL 15 to 18 | [`join`, `compare` and `take-over`](docs/switch.md#from-postgresql-15-to-18) while your application works, and `take-over` again to go back ([raw data](evidence/2026-12-28-switch-from-16.txt)) |
| PostgreSQL at a cloud provider | `pg_dump` |
| Oracle, SQL Server, MySQL, Db2 | Nothing yet ([roadmap](ROADMAP.md#switch-from-what-you-have)) |

Build it with the options of your server, or it cannot read values that a package compressed with lz4:

```sh
LIKE=/usr/lib/postgresql/19/bin/pg_config sh build.sh /opt/ingotsql
export PATH=/opt/ingotsql/inst/ours/bin:$PATH
```

<p>
<picture>
  <source media="(max-width: 1279px) and (prefers-color-scheme: dark)" srcset="pictures/switch-narrow-dark.svg">
  <source media="(max-width: 1279px)" srcset="pictures/switch-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/switch-dark.svg">
  <img src="pictures/switch-light.svg" alt="Time runs from left to right. PostgreSQL 19 takes the changes of your application. 1, join: IngotSQL copies the running server and follows it. 2, compare: it checks every table while people write. 3, take-over: you stop PostgreSQL 19, IngotSQL takes over, and the application connects again. 4, follow: PostgreSQL 19 follows IngotSQL and is the way back.">
</picture>
</p>

```sh
# on the new machine
ingotsql-switch join "host=db1 user=postgres" /data/ingotsql
ingotsql-switch compare "host=db1 user=postgres" "host=db2 user=postgres"
ingotsql-switch take-over /data/ingotsql
# on the old one
ingotsql-switch follow /var/lib/postgresql/19/main "host=db2 user=postgres"
```

In our test eight clients wrote all the while, there and back: 604,688 confirmed transactions, none lost, none done twice
([raw data](evidence/2026-12-27-nine-patches-switch.json)). At step 3 the old server closes every connection, as in any
restart, so an application has to connect again and ask whether its last transaction arrived.
[The guide](docs/switch.md) has every step.

- **Do my applications change?** Only the connection string, which names both servers. The JavaScript driver `pg` takes one
  address, and the guide says what to do. Other drivers and extensions are not tested yet.
- **Could data differ, and nobody notices?** Step 2 compares the tables while people write, and nobody waits. Unlogged tables
  arrive empty, because PostgreSQL never sends their rows. `join` names them.
- **What if I stop halfway?** Before step 3 the old server still does all the work: stop IngotSQL and delete the copy. Between
  steps 3 and 4 do not start the old server, or two servers accept changes. After step 4 it gets every new change.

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

## What we measured

<p>
<picture>
  <source media="(max-width: 1279px) and (prefers-color-scheme: dark)" srcset="pictures/power-cuts-narrow-dark.svg">
  <source media="(max-width: 1279px)" srcset="pictures/power-cuts-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/power-cuts-dark.svg">
  <img src="pictures/power-cuts-light.svg" alt="After 400 power cuts on a disk that forgets its last 20 flushes, PostgreSQL 19.0 came back wrong without an error 206 times, wrong but reported 17 times, with an error or not at all 68 times, right with a false alarm 6 times and right 103 times. IngotSQL came back right 399 times, and gave 1 error: it asked for a decision before it started.">
</picture>
</p>

Both had a synchronous standby with every confirmed transaction. After 206 cuts PostgreSQL gave wrong answers and no reason
to ask it. Over all cuts 11% of the confirmed transactions were gone. IngotSQL: 399 right, 1 error, nothing lost. In that 1
case the disk had forgotten the first start, the data looked like an old copy, and IngotSQL asked for a decision ([raw
data](evidence/claims.md#a-disk-that-forgets-what-it-confirmed)).

This was with four of our ten patches. With later builds 1,170 of 1,175 more cuts came back right, and none lost a
transaction: 772 of 775 with nine patches ([first](evidence/2026-12-27-nine-patches-forgetful-disk-try-1.json),
[second](evidence/2026-12-27-nine-patches-forgetful-disk-try-2.json),
[third](evidence/2026-12-27-nine-patches-forgetful-disk-try-3.json) try) and 398 of 400 with ten
([raw data](evidence/claims.md#proven)). The other 5 asked for a decision too.

<p>
<picture>
  <source media="(max-width: 1279px) and (prefers-color-scheme: dark)" srcset="pictures/databases-narrow-dark.svg">
  <source media="(max-width: 1279px)" srcset="pictures/databases-narrow-light.svg">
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
  <source media="(max-width: 1279px) and (prefers-color-scheme: dark)" srcset="pictures/read-narrow-dark.svg">
  <source media="(max-width: 1279px)" srcset="pictures/read-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/read-dark.svg">
  <img src="pictures/read-light.svg" alt="A page comes from the disk and does not fit its fingerprint, which is kept outside the page. The right copy comes from the standby, the query gets the right answer, and the page on the disk is repaired.">
</picture>
</p>

When a page from the disk does not fit its fingerprint, the query waits for the right copy from the standby, and the disk is
repaired. A standby repairs itself from the primary. After a power cut the server first fetches what is missing from its
synchronous standby.

You can check a stopped server without its own programs. [docs/format.md](docs/format.md) describes byte by byte what we add
to a data folder, and [read_map.py](bench/damage/read_map.py) follows it. With nine damaged pages it named all nine,
`pg_checksums` of PostgreSQL 19.0 three ([output](evidence/2026-12-28-file-format.txt)).

## What it costs

<p>
<picture>
  <source media="(max-width: 1279px) and (prefers-color-scheme: dark)" srcset="pictures/cost-narrow-dark.svg">
  <source media="(max-width: 1279px)" srcset="pictures/cost-narrow-light.svg">
  <source media="(prefers-color-scheme: dark)" srcset="pictures/cost-dark.svg">
  <img src="pictures/cost-light.svg" alt="Extra time against PostgreSQL 19.0, median: checkpoint after 300 new tables +14.3% in memory and +0.1% on a disk, scan of a table +5.7% in memory and +6.2% on a disk, 300 new tables +3.5% in memory and +5.6% on a disk, read +1.5% in memory and +3.0% on a disk, write +1.3% in memory and +2.3% on a disk, load +0.9% in memory and −7.5% on a disk.">
</picture>
</p>

On an idle rented server IngotSQL handled 309,554 new orders per minute and PostgreSQL 19.0 322,694. That is 4% less, within
the spread of the rounds ([raw data](evidence/2026-12-27-transactions.json)). Single operations show the map. Scanning a
table took 5.7% longer in memory and 6.2% on a disk, a write transaction 1.3% and 2.3%, a read transaction 1.5% and 3.0%,
300 new tables 3.5% and 5.6%. The largest cost is a checkpoint right after them: 14.3% in memory (13.5 to 15.4), 0.1% on a
disk. Loading a table took 7.5% less time on a disk, and in memory about the same
([memory](evidence/2026-12-27-map-cost-memory.json), [disk](evidence/2026-12-27-map-cost-disk.json)).

A start after a power cut takes [14.9 s instead of 7.3 s](evidence/2026-12-26-margin.json), with a small database [546
ms](evidence/2026-12-26-powercut-ours-repeat.json) instead of [173 ms](evidence/2026-12-26-powercut-postgresql-repeat.json).
More WAL stays on the disk, in one run [2,016 MB against 864 MB](evidence/2026-12-26-margin-warm.json).

## Break it yourself

What the build needs on Ubuntu 24.04 or Debian 12:

```sh
sudo apt-get install build-essential bison flex perl pkg-config patch curl bzip2 \
  libicu-dev libssl-dev liblz4-dev libzstd-dev libxml2-dev libreadline-dev zlib1g-dev
```

As a normal user:

```sh
sh build.sh /path/on/a/scratch/disk
sh bench/demo.sh /path/on/a/scratch/disk
```

This builds PostgreSQL 19.0 with and without `patches/`, loses one write in each and asks for the balance.

[The commands for all other tests](evidence/claims.md#repeat-it)

## Set it up

The map is on by default. To repair pages, run `CREATE EXTENSION pg_selfheal` on the primary and set this on both servers:

```
shared_preload_libraries = 'pg_selfheal'
pg_selfheal.source = 'host=one.example,two.example dbname=postgres'
```

Add `synchronous_standby_names = '*'`. With it, [1,175 power cuts](#what-we-measured) on a disk that forgot its last 20
flushes cost no confirmed transaction. The rest is in [docs/setup.md](docs/setup.md).

## Open source

Everything we have built so far is in this repository under the LGPL, free for every business.
[What the license means for you](LICENSING.md). We plan a paid edition with more features, and none of it exists yet. What
others keep for paying customers is [on our roadmap](ROADMAP.md#what-others-keep-for-paying-customers).

## What is missing

- No outside review, and no production data so far.
- No failover of its own: your tools have to switch to the standby.
- Thousands of connections need a pooler. 10,000 direct ones took [29 GB of
  memory](evidence/claims.md#the-same-rows-with-huge-pages) with huge pages, here and in PostgreSQL, and more than 32 GB
  without them. Vitess took 6.7 GB.
- Analytics are slow. ClickBench takes [3,488 s](evidence/2026-12-27-clickbench.json), against 2,967 s with PostgreSQL, 34.0
  s with DuckDB and 15.8 s with ClickHouse.
- The map does not cover WAL, the control file, the commit log and the free space map.
- Power cuts were tested in virtual machines with ext4, not on real hardware.

More under [Not proven](evidence/claims.md#not-proven).

## Where it goes

We want to beat PostgreSQL, CockroachDB, YugabyteDB, TiDB, Vitess, ClickHouse and DuckDB, with tests that anyone can repeat.
[ROADMAP.md](ROADMAP.md) says how far we are and what counts as a win.

## License

[LGPLv3](COPYING.LESSER) for our own code and [the PostgreSQL License](patches/COPYRIGHT) for what comes from PostgreSQL.
IngotSQL is not affiliated with the PostgreSQL project.
