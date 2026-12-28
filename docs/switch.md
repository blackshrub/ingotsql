# Switch to IngotSQL, and back

IngotSQL is PostgreSQL 19 with patches. It reads the same data directory, speaks the same protocol and runs the same
extensions once they are built for it. So nothing has to be converted, and you can go back.

It is early work. Try it with a copy first, and do not keep production data on it yet. Drivers and extensions that do not come
with PostgreSQL are not tested.

| You run | The way | Writers stop for | Way back |
| --- | --- | --- | --- |
| PostgreSQL 19 | [Next to the old server](#next-to-the-old-server) | one restart of the server that they talk to | yes, with everything written since |
| PostgreSQL 19 | [On the same files](#on-the-same-files) | one restart | yes, with everything written since |
| PostgreSQL 15 to 18 | [From PostgreSQL 15 to 18](#from-postgresql-15-to-18) | the last changes to arrive. The tool prints how long that took | yes, with everything written since |
| PostgreSQL 15 to 18 | [pg_upgrade](#with-pg_upgrade) | the upgrade | the old files, if you upgrade a copy |
| PostgreSQL at a cloud provider | `pg_dump`, see [What to look at](#what-to-look-at) | the dump and the restore | the old server, without later changes |
| Oracle, SQL Server, MySQL, Db2 | nothing yet, see the [roadmap](../ROADMAP.md) | | |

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

**1. `join`: IngotSQL follows the old server.** This copies all files while everybody works. It leaves nothing behind on the old
server, no slot and no setting. It stops with a reason if an extension, a library or lz4 is missing here, and it names the
unlogged tables, because PostgreSQL never sends their rows to another server.

```sh
ingotsql-switch join "host=db1 user=postgres" /data/ingotsql
```

Before the first start `join` reads every page of the copy and keeps its fingerprint in the integrity map, so old pages are
protected too. This takes as long
as your disk needs to read them all. The new machine collects the changes of that time.

**2. `compare`, while people write.** Both servers compute one number from the content of every table, for the same moment.
Equal numbers mean equal tables. Nobody waits for it: the new server takes over the list of running transactions from the old
one, so both count the same ones.

```sh
ingotsql-switch compare "host=db1 user=postgres" "host=db2 user=postgres"
```

That needs a superuser on both servers, and it never locks a table against writers. While a transaction with more than 64
savepoints is running, PostgreSQL has no complete list. Then `compare` waits for a better moment, and after a minute it gives up.

Run your own reports against IngotSQL now. It answers queries while it follows.

**3. `take-over`: they change places.** Start this on the new machine. It asks you to stop the old server, checks that nothing
is missing, and opens.

```sh
ingotsql-switch take-over /data/ingotsql
```

The old server closes every connection when it stops, as in any restart. The application connects again and has to ask whether
its last transaction arrived.

It opens only if the last thing that the old server wrote is the checkpoint of an orderly stop. After a kill or a power cut it
refuses and changes nothing: start the old server, and everything is as before. Run `CHECKPOINT` on the old server just before
you stop it, then the stop is short.

**4. `follow`: the old server becomes the way back.** On the old machine, with its own programs:

```sh
ingotsql-switch follow /var/lib/postgresql/19/main "host=db2 user=postgres"
```

From now on PostgreSQL follows IngotSQL and gets every change. To go back, run `take-over` on the old machine and
`follow` on the new one. Do not start the old server before `follow`, or two servers accept changes.

If somebody started it all the same, `follow` refuses. See what the old server has that the new one does not have: when nobody
writes, `SELECT * FROM table_sums()` on each of them shows which tables differ. Then `pg_rewind --write-recovery-conf` can throw
its changes away, and it follows when you start it. `pg_rewind` also copies `postgresql.auto.conf` from the new server, so look at
the settings there first, such as the port.

## On the same files

```sh
/usr/lib/postgresql/19/bin/pg_ctl -D /data stop
/opt/ingotsql/inst/ours/bin/pg_checksums --map -D /data
/opt/ingotsql/inst/ours/bin/pg_ctl -D /data start
```

The second line reads every page and keeps its fingerprint in the integrity map. Without it the map learns a page when IngotSQL
writes it, and until then the page has only its checksum, as in PostgreSQL.

And back the same way. Remove `pg_selfheal` from `shared_preload_libraries` first, PostgreSQL does not have that library.
Try it with a copy first. [`ingotsql-clone`](clone.md#try-ingotsql-with-your-data) makes one out of the running server.

## From PostgreSQL 15 to 18

The files of these versions are different. So `join` makes a new server here and gets the rows by logical replication, and
nobody has to stop a server to change places. Build it with `sh build.sh /opt/ingotsql`. The options of the old server do not
matter here, because the rows arrive one by one.

**Before you start.** The old server needs `wal_level = logical`. With another value that takes one restart. You need a superuser
on both servers, and the extension [table_sum](../extension/table_sum) on the old one, as above. Write addresses that work from both
machines, because each server follows the other one with them: no `localhost`, no list of hosts and no connection pooler.

`join` looks at the old server first. If something is missing it changes nothing and prints what to run. It also refuses what
logical replication does not carry, or what fails with it: large objects, prepared transactions, and tables without a key as long as
they do not have `REPLICA IDENTITY FULL`.

**1. `join` and 2. `compare`, while people write:**

```sh
ingotsql-switch join "host=db1 user=postgres" /data/ingotsql
ingotsql-switch compare "host=db1 user=postgres" "host=db2 user=postgres"
```

The new server gets the roles, settings, tables and functions of the old one, then the rows, and from then on every change of a
row. Logical replication does not carry a change of a table, a view, a function or a role. If you have to make one before you are
done, make it on both servers. `take-over` compares the structure of both, looks for everything else that was changed on only one of
them since `join`, and stops with the names. If it names something that is right as it is, it also prints how to accept that. What
was changed on both it prints too, because only you can see whether it was the same change.

The same change on both servers can still give them different rows. Each server fills a new column by itself, so `now()`, a random
value or a number from a sequence is another one on each. `take-over` stops and names such a column. An empty one or one with a
constant as its default, such as `DEFAULT true`, is the same on both and passes. If the table has a primary key, an UPDATE of all its
rows on the open server sends the values to the other one. Then run `compare`.

A new table is the same: make it on both, and `take-over` copies its rows. Until then `compare` calls it different. `take-over`
needs each new table for a moment without a transaction that has written to it. It tries that for 30 seconds, then it stops and
names the table. PostgreSQL before 15.13, 16.9 and 17.5 would lose later rows of the table otherwise.

Do not give a table another name while people write to it. Changes go to the table that has the name at that moment. A row that is
written after your change on one server and before the change on the other one gets lost or lands in another table. `take-over`
notices the new name and stops. Then `compare` tells whether the rows are still right.

`compare` never locks a table. For a moment it needs a free replication slot and a free WAL sender on the old server. It waits
there until the transactions that are open have ended, and gives up after a minute. It refuses two servers that do not follow each
other, because they never show the same moment.

**3. `take-over`: they change places.** You stop nothing. Name the server that has to open:

```sh
ingotsql-switch take-over "host=db2 user=postgres"
```

The old server becomes read-only, its last changes arrive, the new one opens, and the old one follows it. The tool prints how
long nobody could write. It ends every connection to the old server, so the application connects again and has to ask whether its
last transaction arrived. If the tool is stopped halfway, run the same command again.

Before it closes anything it checks that each address leads to the right server, also from the other machine. If not, it says so and
changes nothing.

It does not wait for a server that has stopped answering. When one answer takes longer than `--wait` (30 seconds if you do not
set it), it gives up and says which server may be closed. Run the same command again when both servers can be reached. For the
login your own `connect_timeout` counts, if you have set one.

To go back, name the old server: `ingotsql-switch take-over "host=db1 user=postgres"`. It has everything that was written since.
PostgreSQL before version 18 does not count a change that found no row on the server that follows, so run `compare` before you go
back to one.

**4. `finish`, when you are sure or when you give up:**

```sh
ingotsql-switch finish "host=db2 user=postgres"
```

Until then the server that is open keeps its log for the other one. If that one is gone, the disk fills up.

`finish` says which server is read-only and what to run there to open it. It works on one server when the other one is gone. If
it stops halfway, run it again. It refuses when a take-over was stopped and both servers are closed. Then run the same
`take-over` again first.

What to know about this way:

- One process of the server that follows applies the changes of a database, one after the other. If people write faster than
  that, it stays behind. `take-over` closes nothing until it has caught up. After `--wait` it gives up and says how far behind
  the other server is. Nothing has changed then, so try again when less is written.
- The closed server is read-only by its setting `default_transaction_read_only`. PostgreSQL lets a session write all the same when it
  asks for `READ WRITE`. So every table there also has a trigger, `ingotsql_switch`, that refuses INSERT, UPDATE, DELETE and
  TRUNCATE as long as the server is closed. It does not see new tables, sequences and large objects, and it lets a session pass that
  switches the setting off in its connection options. It runs once per statement, on the open server too, until `finish` removes it.
  There it refuses a session that switches the setting on in its connection options and then asks for `READ WRITE`. On a closed
  server the trigger stays after `finish`, so that nobody writes there by mistake.
- If somebody still got a change into the closed server at the last moment, `take-over` says `CAREFUL` and names the table or the
  sequence. That change is only there. When a `take-over` was killed, the next one names the tables, and so does `finish`.
- A standby that takes the place of the closed server is closed too, and it goes on following. What it had not received by then is
  missing there, so run `compare` before you go back to it.
- When a server opens again on the way back, sessions that are idle there end, because they began while it was read-only and would
  stay so. One that works at that moment stays read-only until it connects again.
- `compare` is the only one that sees a difference like 1.0 and 1.00 in a table without a key. A change there goes to the first row
  that is equal to the old one.
- Until `finish` the old server refuses `ALTER TABLE ... SET UNLOGGED`, because PostgreSQL does not allow it for a table that it
  replicates.
- Materialized views are computed when you join. Refresh them after you change places. Rows of unlogged tables do not come along.
- From `join` to `finish` the server that follows keeps the connection string of the other one, with its password if it has one. Only
  superusers can read it. The tool shows no password, and keeps it out of command lines and out of the logs of both servers.
- Settings from the command line of the old server come along too, except `listen_addresses`, which `join` names.
- `take-over` refuses as long as a database accepts no connections (`ALLOW_CONNECTIONS false`), because nobody can look into it.
- Two servers on one machine use the same folder for a tablespace, each its own part of it. `join` says which part belongs to whom.
- When the old server follows, `compare` needs the extension `pg_walinspect` there. It comes with PostgreSQL's contrib package.
- Not tested: two machines with a slow network between them, managed services, and other tools that replicate from the same server.

### With pg_upgrade

`pg_upgrade` works as between two versions of PostgreSQL. Before version 18 `initdb` did not switch on checksums, so say the
same here:

```sh
bin=/opt/ingotsql/inst/ours/bin
$bin/initdb -D /data/new --no-data-checksums
$bin/pg_upgrade -b /usr/lib/postgresql/16/bin -B $bin -d /data/old -D /data/new --copy
$bin/pg_checksums --enable -D /data/new
$bin/pg_checksums --map -D /data/new
$bin/pg_ctl -D /data/new start
```

With `--copy` the old files stay as they are. `--swap` is faster and uses up the old ones. `--enable` reads and writes every
page, and `--map` reads them all once more, so both take as long as your disk needs for that. If the old server had checksums,
leave out the line with `--enable` and also `--no-data-checksums`.

## Turn on the repair

From its first start IngotSQL refuses a page that is not the one it wrote last, and the query gets an error. To get the right
page instead it asks a second IngotSQL server. Your old PostgreSQL cannot send one. So add a standby that runs IngotSQL, the way
you always make one, and [set up both](setup.md). When a page was repaired, the log says `repaired block`, with the number of the
block and the name of its file.

## What to look at

- **Another version of the operating system** can sort text differently. Then indexes on text miss rows. `join` and `take-over`
  say so, with the commands to repair it. This is the same for every PostgreSQL.
- **Logical replication slots** do not come along. `join` lists them. Their readers have to start again.
- **Synchronous standbys** of the old server have to follow the new one, or commits wait for them. `join` says so.
- **Managed services** such as Amazon RDS let no other server follow their files. Use `pg_dump`. Nobody has tried `join` with one.

## How this was tested

[switch.py](../bench/switch/switch.py) moves a server there and back while eight clients write, and tries what has to be
refused: 604,688 confirmed transactions, none lost, none twice ([raw data](../evidence/2026-12-27-nine-patches-switch.json)).
[moment.py](../bench/switch/moment.py) compares both servers 100 times while 32 clients write. The numbers were equal every
time, and no client waited ([raw data](../evidence/2026-12-27-eight-patches-moment.json)).
[older.py](../bench/switch/older.py) moves PostgreSQL 15.20, 16.16, 17.12 and 18.7 there and back while clients write, and
28 times something goes wrong in the middle: the tool is stopped, a server is killed or does not answer, a login is refused.
1,087,645 confirmed transactions, none lost, none twice, and never did both servers accept changes (from [15](../evidence/2026-12-28-switch-from-15.txt), [16](../evidence/2026-12-28-switch-from-16.txt), [17](../evidence/2026-12-28-switch-from-17.txt) and [18](../evidence/2026-12-28-switch-from-18.txt)).
The same test passes with an unmodified PostgreSQL 19 as the new server (from [15](../evidence/2026-12-28-switch-from-15-to-postgresql-19.txt) and [17](../evidence/2026-12-28-switch-from-17-to-postgresql-19.txt)),
so you can use the tool without our patches. `compare` was equal 30 of 30 times on each of the four versions while 32 clients
wrote, and no client waited for it ([raw data](../evidence/2026-12-28-older-versions-moment.json)).
[obstacles.py](../bench/switch/obstacles.py) puts five things in its way, such as a second subscription or a table that is still
being copied. Then `compare` is right, or it stops and says why ([raw data](../evidence/2026-12-28-older-versions-obstacles.json)).
[mistakes.py](../bench/switch/mistakes.py) does what people do by mistake: an address that leads to another server, two
`take-over` at once, a table or a view changed on one server only. It also looks for rows that get lost without a word: in a table
made after `join`, after the same change on both servers, when the tool is killed at the worst moment, or when a standby takes the
place of the closed server. All 94 checks passed on each of the four versions and on 17.4, which has a bug that loses such rows
([raw data](../evidence/2026-12-28-older-versions-mistakes.txt)).

[package.sh](../bench/switch/package.sh) does both ways on an empty Ubuntu 24.04 machine, with PostgreSQL 19 from
apt.postgresql.org and with the PostgreSQL 16 of Ubuntu as the old server: all 37 steps passed, with German messages on both
servers ([raw data](../evidence/2026-12-28-switch-packages.txt)).
