# A second server from a running one

`ingotsql-clone` makes a second server out of a running PostgreSQL or IngotSQL, on the same machine, with the content of that
moment. The file system lets both servers share every block until one of them changes it, so the copy takes almost no space at
first, and the source goes on working.

Try an upgrade script, a new index or a large `UPDATE` with your real data, and throw the copy away afterwards. You can also
[open the copy with IngotSQL](#try-ingotsql-with-your-data).

PostgreSQL has a way of its own since version 18: `CREATE DATABASE new TEMPLATE old STRATEGY file_copy` with
`file_copy_method = clone`. It shares blocks too, and it refuses while anybody is connected to the old database. The new
one is in the same server, with the same roles, memory and WAL.

[ingotsql-clone](../clone/ingotsql-clone) is one Python file without dependencies. [build.sh](../build.sh) puts it beside
`psql`. For a PostgreSQL that you already have, copy the file to the machine. Run it as the user who runs the source:

```sh
ingotsql-clone "host=/var/run/postgresql port=5490" /x/v/deb16c --port 5491
```

This is what it printed for PostgreSQL 16 of Ubuntu 24.04 with `pg_cron`. The rest of the first line, left out here, says how
long each step took.

```
Shared 0.02 GB in 972 files.
The second server has what the source had on 2026-12-28 03:55:47+00. Unlogged tables are empty.
Not loaded there, because it could run jobs or speak to other servers: pg_cron. With --set shared_preload_libraries=... you decide yourself.
When both servers change everything, they need 0.02 GB more. 23.23 GB are free.
Connect:  psql "host=/var/run/postgresql port=5491 user=postgres"
Stop it:  /usr/lib/postgresql/16/bin/pg_ctl -D /x/v/deb16c stop    Then delete /x/v/deb16c
```

## What the second server has

- Every database, role and password, and the same rules in `pg_hba.conf`. Protect it like the source.
- The settings of the source, with a port of its own and at most 512 MB of `shared_buffers`. It listens on this machine only.
  `--set NAME=VALUE` changes a setting.
- A number of its own (`system_identifier`), so that no standby and no backup tool takes it for the source.

It does not have these:

- Jobs. A library that could run some, such as `pg_cron`, is not loaded.
- Archiving, replication slots and a server that it follows. Subscriptions are there, but they do not run.
- The rows of unlogged tables. These tables are empty, as after a crash.
- Transactions that wait for `COMMIT PREPARED`. They are rolled back there, and the tool names them.

## What it needs

- The same machine and the same file system as the source. A tablespace on another disk gets its copy on that disk, and
  `--tablespace OLD=NEW` says where.
- XFS with `reflink=1` (`xfs_info` shows it, and `mkfs.xfs` has made it so for years) or Btrfs. Elsewhere, on ext4 for example,
  the tool says so and changes nothing. With `--copy` it makes a full copy there, with the time and the space for all data.
- PostgreSQL 15 or later, a superuser, and a source that accepts changes. A standby is refused.

It was tried on XFS with PostgreSQL 16 of Ubuntu 24.04, an unmodified PostgreSQL 19.0 and IngotSQL. Nobody has tried Btrfs or
the versions 15, 17 and 18 yet.

A database of 5,107 MB took 102 MB more on the disk. `pg_basebackup` took 5,356 MB for the same one ([raw data](../evidence/2026-12-28-clone.txt)). From then on every block
that one of the servers changes needs its own place, so keep an eye on the free space. `VACUUM` changes blocks too: when the
source had cleaned a newly loaded table for the first time, the two servers shared nothing of it any more.

## Try IngotSQL with your data

The copy of a PostgreSQL 19 opens with IngotSQL, and your own server stays as it is:

```sh
ingotsql-clone "host=/var/run/postgresql port=5432" /var/lib/postgresql/trial --port 5433
/usr/lib/postgresql/19/bin/pg_ctl -D /var/lib/postgresql/trial stop
/opt/ingotsql/inst/ours/bin/pg_checksums --map -D /var/lib/postgresql/trial
/opt/ingotsql/inst/ours/bin/pg_ctl -D /var/lib/postgresql/trial start
```

The third line reads every page and keeps its fingerprint in the integrity map.

## Throw it away

Stop it and delete its directory. The last line of the output has both, with the directories of tablespaces if there are any.
The source notices nothing.

```sh
/usr/lib/postgresql/16/bin/pg_ctl -D /x/v/deb16c stop
rm -r /x/v/deb16c
```

## What can go wrong

- The tool is interrupted, or the machine loses power before it has ended. Then the copy does not start, and its log says `NOT
  COMPLETE, delete this directory and run ingotsql-clone again`. Do that. If you give such a copy settings from elsewhere, with
  `-c config_file=...` or `pg_createcluster`, it can start with wrong data.
- Somebody ends the tool with `kill -9` during the first start of the second server. That server goes on. It lets nobody in and
  does not wait for the disk. Stop it with `pg_ctl -D DIRECTORY stop`, then delete the directory and `/tmp/ingotsql-clone-...`.
- The source gets slower for a moment. The tool begins with a checkpoint there. At its end the file system writes everything to
  the disk that it still has in memory, also for the source and for other programs.
- Foreign tables and `dblink` lead to the same servers as before. What you change through them in the second server changes
  there for real.
- We have not tried a disk that reports an error at the end, or Linux before 5.8. On such a Linux the first start waits for the
  disk with every file, which takes longer.

## Test it yourself

[clone.py](../bench/clone/clone.py) clones a server while eight clients move money in it, kills the source and the tool, and
compares every sum. [power.sh](../bench/clone/power.sh) takes the power away from the file system during and right after a clone.
