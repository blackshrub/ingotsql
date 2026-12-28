---
title: 'PostgreSQL data checksums: turn them on, and what they miss'
description: 'How to turn on data checksums in PostgreSQL 15 to 19, what to do when pg_upgrade refuses, and which damage pg_checksums and pg_amcheck do not find.'
published: '2026-12-28'
---

# PostgreSQL data checksums: how to turn them on, and what they miss

A checksum is a number that PostgreSQL computes from the content of a page and writes into it. When it reads the page back, it computes the number again. If the two differ, you get an error instead of a wrong answer. Since version 18 a new cluster has checksums by itself. Before that you had to ask for them, so many older servers run without:

```sql
SHOW data_checksums;
```

- **They are off, and the server may stop for a while:** [turn them on](#turn-them-on).
- **They are off, and it may stop only for a moment:** [turn them on at a standby first](#with-a-short-stop-at-a-standby-first).
- **`pg_upgrade` says “old cluster does not use data checksums but the new one does”:** there are [two ways out](#pg_upgrade-old-cluster-does-not-use-data-checksums-but-the-new-one-does).
- **They are on:** see [how to look for failures](#look-for-failures-in-a-running-server), and [what they miss](#what-they-find-and-what-they-miss).

We ran every command below on PostgreSQL 19.0, and the upgrade from 17.12: [the test](../../../bench/damage/guides.py) and [what the servers answered](../../../evidence/2026-12-28-guides.txt).

## Turn them on

**First look for damage that is already there.** The command below writes a fitting checksum on every page, also on a damaged one. We changed one byte and then turned checksums on: after that `pg_checksums --check` found nothing wrong, and the wrong value was read without an error. So read every table once, compare the tables with their indexes, and keep your last backup:

```sh
pg_dumpall -f /dev/null
pg_amcheck --all --install-missing --heapallindexed
```

A changed letter in a text is found by neither of them.

Then stop the server and run this. The program is there since version 12, on Debian and Ubuntu in `/usr/lib/postgresql/19/bin`:

<!-- changes every page of the server -->

```sh
pg_checksums --enable -D /var/lib/postgresql/19/main
```

It reads every page and writes it again, so allow the time for reading and writing the whole data folder once. While the server runs it only says `cluster must be shut down`. If it is stopped halfway, nothing is broken: run it again.

If you have standbys, [the manual](https://www.postgresql.org/docs/19/app-pgchecksums.html) recommends to stop all servers, and to run it on each of them before you start one again.

## With a short stop: at a standby first

Every server has checksums for itself. A standby can use them while its primary does not, so your work only stops for the change of roles. Look for old damage first, [as above](#turn-them-on).

**At the standby:** stop it, turn them on, and start it again. It fetches what it has missed, so the primary has to keep that WAL meanwhile. A replication slot sees to that.

```sh
pg_checksums --enable -D /var/lib/postgresql/19/main
```

**The change:** stop the primary in the usual way, and see that nothing starts it again. It waits until a connected standby has received everything. Compare the two to be sure. The second place must not be before the first:

```sh
pg_controldata -D /var/lib/postgresql/19/main | grep 'Latest checkpoint location'
psql -h standby -c "SELECT pg_last_wal_replay_lsn()"
```

Then, at the standby, change the roles and make a slot, so that the new primary keeps the WAL for the old one:

<!-- changes which server takes the writes -->

```sql
SELECT pg_promote();
```

```sql
SELECT pg_create_physical_replication_slot('old_primary');
```

**At the old primary:** turn them on too, and let it follow the new one. Before you start it, write the address of the new primary into `primary_conninfo`, and `old_primary` into `primary_slot_name`:

```sh
pg_checksums --enable -D /var/lib/postgresql/19/main
touch /var/lib/postgresql/19/main/standby.signal
```

In our test all rows that were changed on the way arrived, and in the end `pg_checksums --check` found nothing wrong on either server. Do not run `pg_rewind` while only one of the two has checksums. It copies pages as they are, and the manual warns that their checksums are then wrong.

## PostgreSQL 19 cannot do it in a running server

Many posts from 2026 say that it can, with `pg_enable_data_checksums()`. The feature was there during the beta. On 16 September 2026, before the release, the developers [took it out again](https://www.postgresql.org/message-id/E1x6lbC-00000000Yw0-3JVv@gemulon.postgresql.org), because it had needed a number of repairs and more bugs were feared. PostgreSQL 19.0 answers:

```text
ERROR:  function pg_enable_data_checksums() does not exist
```

If you are going to move to version 19 anyway, do both at once: a new server has checksums from the start, and logical replication brings the rows over while people work. IngotSQL has [a program for this](https://ingotsql.com/switch#from-postgresql-15-to-18), which also compares every table.

## pg_upgrade: “old cluster does not use data checksums but the new one does”

The new cluster has checksums by itself and the old one has none, so they do not fit together. There are two ways out, and `pg_upgrade --check` accepted both of them from 17.12 to 19.0.

**Turn them on in the old cluster first,** with its own program and the old server stopped. This needs version 12 or newer, and [a look for old damage](#turn-them-on):

```sh
/usr/lib/postgresql/17/bin/pg_checksums --enable -D /var/lib/postgresql/17/main
```

**Or make the new cluster without them,** and turn them on some day after the upgrade:

```sh
/usr/lib/postgresql/19/bin/initdb -D /var/lib/postgresql/19/main --no-data-checksums
```

The folder has to be empty for this. On Debian and Ubuntu the package has already made an empty cluster there. See with `pg_lsclusters` that `19 main` is really this new one, because `pg_dropcluster 19 main` deletes it for good. Then make it again with `pg_createcluster 19 main --` and, behind these two hyphens, the option `--no-data-checksums`. We have not run these three commands of Debian ourselves.

## What they cost

**The WAL gets larger.** When somebody reads new rows for the first time, PostgreSQL marks on their page that the transaction has ended. With checksums the first such mark after a checkpoint puts the whole page into the WAL. We loaded a table of about 5 MB, made a checkpoint, and ran one `SELECT count(*)`. With checksums it wrote 4.3 MB of WAL, and without them none. The archive and the standbys get this too.

## Look for failures in a running server

PostgreSQL counts the failures of each database, so let your monitoring ask for this:

```sql
SELECT datname, checksum_failures, checksum_last_failure FROM pg_stat_database
WHERE checksum_failures > 0;
```

It only counts pages that somebody has read. This reads every page of the running server, writes nothing, and works from version 15 on:

```sh
pg_basebackup --target=blackhole -X none
```

It names the file and the page, up to five for each file, and ends with an error if a checksum does not fit. An ordinary backup with `pg_basebackup` looks at them in the same way.

## What they find, and what they miss

A disk can give back a wrong page in more ways than one. We damaged ten pages of a table and ten pages of its index in each of six ways. Then we ran two programs of PostgreSQL 19.0 and ten queries:

| What the disk returns | `pg_checksums` | `pg_amcheck`, table | `pg_amcheck`, index | Ten queries on the table |
| --- | --- | --- | --- | --- |
| A page with one wrong bit | 10 of 10 | finds it | finds it | 10 errors |
| A page of which only a part was written | 10 of 10 | finds it | finds it | 10 errors |
| Another page of the same file | 10 of 10 | finds it | finds it | 10 errors |
| A page of another file | 0 of 10 | finds it | finds it | 10 wrong answers |
| Only zeros | 0 of 10 | finds nothing | finds it | 10 wrong answers |
| The page from before the last write | 0 of 10 | finds nothing | finds it | 10 wrong answers |

The checksum is inside the page, made from its content and its number. The page from before the last write still has the checksum of that time, so it fits. Zeros count as a page that nobody has used yet. A page of another file fits when it had the same number there.

`pg_amcheck` looks in a B-tree index for every row of the table. That is how it found the damaged indexes, and `REINDEX` repairs those. In a table it found the page of another file, because the rows on it were not in the index. It does not look the other way, from the index to the table, so it does not notice that the rows of an emptied page are gone. The old page had the same rows with their older values, and no index contradicts that.

This was the command, and people can work while it runs:

```sh
pg_amcheck --all --install-missing --heapallindexed
```

With `--parent-check` it looks at more, and holds up the writes to each table meanwhile. In this test that found nothing else.

## The damage that none of them finds

An emptied or an old page of a table looks right in itself. Only something outside the page can show that it is wrong, for example a second server that still has the right one. PostgreSQL has no program that compares the two.

IngotSQL is PostgreSQL 19 that keeps a fingerprint of every page in a second place and compares it at every read. We damaged {{tried}} pages in the six ways above. PostgreSQL 19.0 gave {{wrong}} wrong answers and {{errors}} errors. IngotSQL gave {{right}} right answers with a standby, and {{alone}} errors and no wrong answer without one. It is free and still early work. [Try it on one machine](https://ingotsql.com/#try), or look at [the test](https://ingotsql.com/evidence).

If a query already ends with an error, here is how to [fix “invalid page in block”](https://ingotsql.com/invalid-page-in-block).
