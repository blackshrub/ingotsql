# Switch to IngotSQL, and back

IngotSQL is PostgreSQL 19 with patches. It reads the same data directory, speaks the same protocol and runs the same
extensions once they are built for it. So nothing has to be converted, and you can go back.

It is early work. Try it with a copy first, and do not keep production data on it yet. Drivers and extensions that do not come
with PostgreSQL are not tested.

| You run | The way | Writers stop for | Way back |
| --- | --- | --- | --- |
| PostgreSQL 19 | [Next to the old server](#next-to-the-old-server) | one restart of the server that they talk to | yes, with everything written since |
| PostgreSQL 19 | [On the same files](#on-the-same-files) | one restart | yes, with everything written since |
| PostgreSQL 15 to 18 | [pg_upgrade](#from-postgresql-15-to-18) | the upgrade | the old files, if you upgrade a copy |
| Oracle, SQL Server, MySQL, Db2 | not yet, see the [roadmap](../ROADMAP.md) | | |

## Build it like the server that you have

A package from Debian, Ubuntu or apt.postgresql.org is built with many options. PostgreSQL 19 compresses long values with lz4
if it can, and a server without lz4 cannot read them. So let the build take over the options of your server:

```sh
sudo apt-get build-dep postgresql-19
LIKE=/usr/lib/postgresql/19/bin/pg_config sh build.sh /opt/ingotsql
```

The programs are then in `/opt/ingotsql/inst/ours/bin`, and `ingotsql-switch` is one of them. Build your extensions for it as
well, with that `pg_config`.

```sh
export PATH=/opt/ingotsql/inst/ours/bin:$PATH
```

## Next to the old server

[ingotsql-switch](../switch/ingotsql-switch) is one Python file without dependencies. Copy it to the old machine too, for the
way back. The old server goes on working until you are sure, and you can stop at every step.

**Before you start.** The old server needs its defaults (`wal_level = replica`, `max_wal_senders` above 0) and no restart. Its
`pg_hba.conf` has to let the new machine in for `replication`, and later the other way round. The new machine needs room for a
copy. To compare, the old server needs the extension [table_sum](../extension/table_sum) as well. IngotSQL brings it. Install
it there with `make PG_CONFIG=/usr/lib/postgresql/19/bin/pg_config install`, and run `CREATE EXTENSION table_sum` in each
database.

**Give the application both addresses.** This is the only line that changes, and you can change it days before:

```
host=db1,db2 port=5432,5432 target_session_attrs=read-write
```

It takes the server that accepts changes. Every driver that uses libpq knows this, and so do pgx for Go, asyncpg for Python,
tokio-postgres for Rust and Postgres.js. Others write it in their own way:

- Java: `jdbc:postgresql://db1,db2/books?targetServerType=primary`
- .NET: `Host=db1,db2;Target Session Attributes=primary`
- The JavaScript driver `pg` takes one address. Give it a name that you can point to the other server, or a proxy.

**1. Let IngotSQL follow the old server.** This copies all files while everybody works. It leaves nothing behind on the old
server, no slot and no setting. It stops with a reason if an extension, a library or lz4 is missing here, and it names the
unlogged tables, because PostgreSQL never sends their rows to another server.

```sh
ingotsql-switch join "host=db1 user=postgres" /data/ingotsql
```

**2. Compare them while people write.** Both servers compute one number from the content of every table, for the same moment.
Equal numbers mean equal tables. Nobody waits for it: the new server takes over the list of running transactions from the old
one, so both count the same ones.

```sh
ingotsql-switch compare "host=db1 user=postgres" "host=db2 user=postgres"
```

That needs a superuser on both servers. Another role needs `pg_read_all_data` and `pg_maintain`, and `BYPASSRLS` if tables have
row level security. Then writers wait until both servers have a snapshot, at most two seconds, and after three tries it gives
up. Run `GRANT SET ON PARAMETER deadlock_timeout` for this role too. Without it PostgreSQL can end one of your transactions
with `deadlock detected`, if it uses the tables in another order. A superuser needs these locks too if, for some seconds, there
is always a transaction with more than 64 savepoints.

Run your own reports against IngotSQL now. It answers queries while it follows.

**3. Change places.** Start this on the new machine. It asks you to stop the old server, checks that nothing is missing, and
opens.

```sh
ingotsql-switch take-over /data/ingotsql
```

The old server closes every connection when it stops, as in any restart. The application connects again and has to ask whether
its last transaction arrived.

It opens only if the last thing that the old server wrote is the checkpoint of an orderly stop. After a kill or a power cut it
refuses and changes nothing: start the old server, and everything is as before. Run `CHECKPOINT` on the old server just before
you stop it, then the stop is short.

**4. Keep the way back.** On the old machine, with the programs of the old server:

```sh
ingotsql-switch follow /var/lib/postgresql/19/main "host=db2 user=postgres"
```

From now on PostgreSQL follows IngotSQL and gets every change. To go back, run `take-over` on the old machine and
`follow` on the new one. Do not start the old server before `follow`, or two servers accept changes.

## On the same files

```sh
/usr/lib/postgresql/19/bin/pg_ctl -D /data stop
/opt/ingotsql/inst/ours/bin/pg_ctl -D /data start
```

And back the same way. Remove `pg_selfheal` from `shared_preload_libraries` first, PostgreSQL does not have that library.
Copy the directory before you try it.

## From PostgreSQL 15 to 18

`pg_upgrade` works as between two versions of PostgreSQL. Before version 18 `initdb` did not switch on checksums, so say the
same here:

```sh
bin=/opt/ingotsql/inst/ours/bin
$bin/initdb -D /data/new --no-data-checksums
$bin/pg_upgrade -b /usr/lib/postgresql/16/bin -B $bin -d /data/old -D /data/new --copy
$bin/pg_checksums --enable -D /data/new
$bin/pg_ctl -D /data/new start
```

With `--copy` the old files stay as they are. `--swap` is faster and uses up the old ones. `pg_checksums` reads and writes every
page, so it takes as long as your disk needs for that. If the old server had checksums, leave out that line and
`--no-data-checksums`.

## What to look at

- **Old pages have only their checksum at first.** The map learns a page when IngotSQL writes it. A page that nobody has changed
  since the switch is protected as in PostgreSQL.
- **Another version of the operating system** can sort text differently. Then indexes on text miss rows. `join` and `take-over`
  say so, with the commands to repair it. This is the same for every PostgreSQL.
- **Logical replication slots** do not come along. `join` lists them. Their readers have to start again.
- **Synchronous standbys** of the old server have to follow the new one, or commits wait for them. `join` says so.
- **Managed services** such as Amazon RDS let no other server follow their files. Use `pg_dump`, or logical replication.

## How this was tested

[switch.py](../bench/switch/switch.py) moves a server there and back while eight clients write, and tries what has to be
refused: 787,087 confirmed transactions, none lost, none twice ([raw data](../evidence/2026-12-27-eight-patches-switch.json)).
[moment.py](../bench/switch/moment.py) compares both servers 100 times while 32 clients write. The numbers were equal every
time, and no client waited ([raw data](../evidence/2026-12-27-eight-patches-moment.json)).
[package.sh](../bench/switch/package.sh) does the same on an empty Ubuntu 24.04 machine, with PostgreSQL 19 from
apt.postgresql.org as the old server, and upgrades a PostgreSQL 16 from there: all 19 steps passed
([raw data](../evidence/2026-12-27-eight-patches-switch-packages.txt)).
