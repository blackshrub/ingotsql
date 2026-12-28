---
title: 'PostgreSQL error "invalid page in block": how to fix it'
description: 'Find out which table or index is damaged, keep all other rows, and get the lost ones back from a standby or a backup. Every command was run on PostgreSQL 19.0.'
published: '2026-12-28'
---

# PostgreSQL error “invalid page in block”: how to fix it

```text
ERROR:  invalid page in block 5 of relation "base/5/16384"
```

PostgreSQL read a page of 8 KB from the disk, and its content does not fit its checksum, or its header makes no sense. Every query that needs this page ends with the error. All other pages can still be read, and people can go on working with them. Since version 18 one message can stand for several pages, `3 invalid pages among blocks 31..46`, and the log of the server names each of them.

If it says `could not read block`, the file is too short. Then stop everything that writes to this table first, and [read why](#could-not-read-block-the-file-is-too-short).

Begin with [a copy](#make-a-copy-first), and find out [which table or index it is](#which-table-or-index-is-it). Then take your way:

- **An index:** [rebuild it](#an-index-rebuild-it). No row is lost.
- **A table, and you have a streaming standby:** [move to the standby](#a-table-move-to-the-standby). It has all rows on a disk of its own.
- **A table, and you have a backup and all WAL since then:** [make a standby of it](#a-table-move-to-the-standby), and move there.
- **A table, and you have a backup only:** [list the missing rows](#a-table-list-the-missing-rows), [fetch them](#fetch-the-missing-rows), and [put them back](#put-the-rows-back).
- **A table, and none of these:** [look at the damaged page itself](#no-standby-and-no-backup).

At the end [look for more damage](#look-for-more-damage). We damaged pages on purpose and ran every command below on PostgreSQL 19.0: [the test](../../../bench/damage/guides.py) and [what the server answered](../../../evidence/2026-12-28-guides.txt).

## Make a copy first

```sh
pg_basebackup --no-verify-checksums --format=tar -D /mnt/other-disk/damaged
```

This copies the whole server to another disk while people work, the damaged pages too. Do not leave out `--no-verify-checksums`. Without it the program ends with an error, and we could not start the copy that it left.

Then look at every page of the server. This writes nothing, and works from version 15 on:

```sh
pg_basebackup --target=blackhole -X none
```

It names the file and the page, `checksum verification failed in file "./base/5/16384", block 5`, up to five for each file, and then how many there are. If it names many files, do not repair them one by one: move to the standby, or restore the backup.

- **Ask `SHOW data_checksums`.** If it says `off`, this look finds nothing, and PostgreSQL only notices a page whose header makes no sense. There may be more damage than you see.
- **Stop the job that deletes old backups and old WAL.** The newer backups may already hold the damaged page.
- **Look at the disk:** the log of the kernel (`journalctl -k`) and the SMART values. A disk that returned one wrong page may return more, so plan to replace it.
- **If a provider runs the database for you,** make a snapshot, keep the older ones, and open a ticket. Some steps below need a superuser.

Next: [which table or index is it?](#which-table-or-index-is-it)

## Which table or index is it?

The error names a file. In `base/5/16384` the first number is the database and the second one the file.

<!-- your: error -->

```sql
SELECT datname FROM pg_database WHERE oid = 5;
```

Connect to that database, and let the programs in the shell go there too:

<!-- your: database -->

```sh
export PGDATABASE=shop
```

Then ask what the file belongs to:

```sql
SELECT oid::regclass AS name, relkind FROM pg_class
WHERE oid = pg_filenode_relation(1663, 16384);
```

- `i` is an index: [rebuild it](#an-index-rebuild-it).
- `r` is a table: [move to the standby](#a-table-move-to-the-standby), or [list the missing rows](#a-table-list-the-missing-rows).
- `t` is a TOAST table: it holds the [long values of another table](#long-values-a-toast-table).
- `m` is a materialized view: `REFRESH MATERIALIZED VIEW` fills it again.

If the path begins with `pg_tblspc/`, write the number after it in place of 1663. If it begins with `global/`, write 1664: this table belongs to all databases together.

Other names that begin with `pg_` belong to PostgreSQL itself. Such an index can be rebuilt too, with `REINDEX INDEX` and without `CONCURRENTLY`. Do not repair such a table by hand: move to the standby, or restore a backup.

## An index: rebuild it

<!-- changes the index -->

```sql
REINDEX INDEX CONCURRENTLY accounts_pkey;
```

An index only repeats what is in its table, so no row is lost, and people can go on reading and writing meanwhile. If this ends with the same error, the table is damaged too. A `REINDEX` that did not end well leaves an index `accounts_pkey_ccnew`, which you can drop.

Next: [look for more damage](#look-for-more-damage), because the tables are on the same disk.

## A table: move to the standby

This is the safest way, because you repair nothing on a disk that has just failed. If Patroni or another program looks after your servers, let it make the change. Otherwise ask the primary whether the standby is connected and not behind:

```sql
SELECT state, pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn) AS bytes_behind
FROM pg_stat_replication;
```

Read the whole table on the standby once. This must end without an error:

<!-- your: table -->

```sh
pg_dump -h standby -t accounts -f /dev/null
```

A busy standby may stop it with `canceling statement due to conflict with recovery`. Then set `max_standby_streaming_delay = -1` there for this time.

Stop the primary in the usual way, and see that nothing starts it again. It waits until a connected standby has received everything. Compare the two to be sure:

```sh
pg_controldata -D /var/lib/postgresql/19/main | grep 'Latest checkpoint location'
psql -h standby -c "SELECT pg_last_wal_replay_lsn()"
```

The second place must not be before the first. After that, on the standby:

<!-- changes which server takes the writes -->

```sql
SELECT pg_promote();
```

Lead your programs to it, and build the old server again as a new standby, on a good disk.

**A backup with all WAL since then becomes such a standby.** Restore it on another disk as a standby of this server, with `restore_command` and `primary_conninfo`. When it has caught up, go on as above. In our test it had every row and the last change.

If you cannot change over, [fetch the rows of the damaged pages](#fetch-the-missing-rows) from the standby.

## A table: list the missing rows

This is for the way with a backup. With a standby you only need the numbers of the damaged pages. The [look at every page](#make-a-copy-first) names up to five of them, and the function below names all. Then [fetch the rows](#fetch-the-missing-rows).

Write your table for `accounts` and its primary key for `id`. A key of several columns is written with commas. If the table is a partition, take its own name and not that of the whole table. If it has no primary key, take the columns of a unique index. Without one there is no list, and you need the whole table from the backup.

<!-- your: table key -->

This function reads the keys page by page, and names the pages that cannot be read:

```sql
CREATE UNLOGGED TABLE known_rows AS SELECT id FROM accounts WITH NO DATA;

CREATE FUNCTION readable_rows() RETURNS SETOF known_rows LANGUAGE plpgsql AS $$
BEGIN
  FOR p IN 0 .. pg_relation_size('accounts') / 8192 - 1 LOOP
    BEGIN
      RETURN QUERY SELECT id FROM accounts
        WHERE ctid >= format('(%s,0)', p)::tid AND ctid < format('(%s,0)', p + 1)::tid;
    EXCEPTION WHEN data_corrupted OR io_error THEN
      RAISE NOTICE 'page %: %', p, SQLERRM;
    END;
  END LOOP;
END $$;
```

```sql
BEGIN ISOLATION LEVEL REPEATABLE READ;
INSERT INTO known_rows SELECT * FROM readable_rows();
COMMIT;
```

```text
NOTICE:  page 5: invalid page in block 5 of relation "base/5/16384"
```

The primary key has a file of its own and still knows the rows of the damaged page. So the missing rows are those that the key has and the function did not find:

```sql
BEGIN;
SET LOCAL enable_seqscan = off;
SET LOCAL enable_bitmapscan = off;
CREATE UNLOGGED TABLE missing_rows AS
  SELECT id FROM accounts EXCEPT SELECT id FROM known_rows;
COMMIT;
```

```sql
SELECT count(*) FROM missing_rows;
```

In our test it was 141 of 100,000 rows. These steps change nothing in your table. Do not turn on `zero_damaged_pages` before you have this list: the index forgets each lost row that a query asks for meanwhile. They need PostgreSQL 14 or newer, and free space for the keys. On a large table let them run overnight.

Next: [fetch the missing rows](#fetch-the-missing-rows).

### If the list ends with the same error

Then the page was changed after the last `VACUUM`, and the index alone cannot say which of its rows still exist. Let the backup say what is missing. [Start it as a second server](#fetch-the-missing-rows), and then:

```sh
pg_dump -h primary -t known_rows | psql -q -h backup
psql -h backup -c "CREATE UNLOGGED TABLE missing_rows AS
    SELECT id FROM accounts EXCEPT SELECT id FROM known_rows"
```

Go on with the [last command for a backup](#fetch-the-missing-rows). It then also brings rows that were deleted after the backup, so look through `found_rows` before you put them back.

## Fetch the missing rows

```sql
CREATE UNLOGGED TABLE found_rows (LIKE accounts);
```

**From a backup.** Restore one from before the damage as a second server. Before you start it, give it another port and `archive_mode = off`, so that it does not write into the archive of the first.

Its rows are as old as the backup. A balance of last night looks right and is not, so let it replay the WAL as far as you have it. Then send it the list, and get the rows:

```sh
pg_dump -h primary -t missing_rows | psql -q -h backup
```

```sh
psql -h backup -c "COPY (SELECT * FROM accounts
    WHERE (id) IN (SELECT id FROM missing_rows)) TO STDOUT" |
  psql -h primary -c "COPY found_rows FROM STDIN"
```

**From a streaming standby.** It has every row at the same place as the primary. So ask for the damaged page, from `(5,0)` up to the begin of the next one. Do this for each damaged page, or for a range that has all of them: rows that you still have are left alone later.

```sh
psql -h standby -c "COPY (SELECT * FROM accounts
    WHERE ctid >= '(5,0)' AND ctid < '(6,0)') TO STDOUT" |
  psql -h primary -c "COPY found_rows FROM STDIN"
```

A logical replica has its rows at other places. Use the way for a backup there.

Next: [put the rows back](#put-the-rows-back).

## Put the rows back

So far nothing has been changed. See first that you have [the copy](#make-a-copy-first) and that the rows are in `found_rows`. This writes the table anew without the damaged pages and puts the rows in. It does all of it or nothing:

<!-- changes the table -->

```sql
BEGIN;
SET LOCAL zero_damaged_pages = on;
CLUSTER accounts USING accounts_pkey;
INSERT INTO accounts OVERRIDING SYSTEM VALUE
  SELECT * FROM found_rows ON CONFLICT DO NOTHING;
COMMIT;
```

`accounts_pkey` stands for the index of the primary key, and `\d accounts` shows its name. The box needs free space for the table and its indexes, and nobody can use the table until it ends. Permissions, policies, triggers, foreign keys and views stay as they were.

**If it ends with an error, restart the server in the usual way before anybody writes to the table, and run the same box again.** The table is unchanged, but until the restart the server takes the damaged page for an empty one. Keep the helper tables. In our test the index had forgotten the lost rows after the first try, so a new list was empty.

- **If a column is generated** (`GENERATED ALWAYS AS (…) STORED`), name all other columns: `INSERT INTO accounts (id, owner) OVERRIDING SYSTEM VALUE SELECT id, owner FROM found_rows ON CONFLICT DO NOTHING`.
- **If triggers send mails or write elsewhere,** write `SET LOCAL session_replication_role = replica;` before the `INSERT`. It turns them off for this transaction only, and the checks of foreign keys with them.
- **If the table is in a publication,** its subscribers still have these rows, and a second copy would stop them. Write `ALTER PUBLICATION name DROP TABLE accounts;` before the `INSERT` and `ALTER PUBLICATION name ADD TABLE accounts;` after it. If it publishes all tables, delete these rows at the subscriber first.

Is a row still missing? This should give none:

```sql
SELECT id FROM missing_rows EXCEPT SELECT id FROM accounts;
```

Rows that are listed here were newer than the backup. You may find them in [the damaged page itself](#no-standby-and-no-backup). If you made the list with `known_rows` at the backup, it is only there, and it cannot name rows that were newer. If the rows came from a standby, there is no list: compare `count(*)` of the two servers.

If a row stays lost, rows of other tables may still refer to it. PostgreSQL does not say so, but a later restore of a `pg_dump` fails there. Here `payments` refers to `accounts`:

```sql
SELECT * FROM payments p
WHERE NOT EXISTS (SELECT FROM accounts a WHERE (a.id) = (p.account));
```

When everything is back, remove the helpers:

```sql
DROP FUNCTION IF EXISTS readable_rows;
DROP TABLE IF EXISTS missing_rows, known_rows, found_rows;
```

Then make a new backup. `pg_basebackup` looks at the checksum of every page, so it ends with an error if a damaged one is left.

Next: [look for more damage](#look-for-more-damage).

## No standby and no backup

The page may still be readable when its checksum is ignored. Unpack [the copy](#make-a-copy-first) as a server of its own:

```sh
mkdir -m 700 /var/lib/postgresql/19/copy
tar -xf /mnt/other-disk/damaged/base.tar -C /var/lib/postgresql/19/copy
tar -xf /mnt/other-disk/damaged/pg_wal.tar -C /var/lib/postgresql/19/copy/pg_wal
```

Give it another port and `archive_mode = off`, start it, and ask there:

```sql
SET ignore_checksum_failure = on;
SELECT * FROM accounts WHERE ctid >= '(5,0)' AND ctid < '(6,0)';
```

In our test this gave all 141 rows, and one of them was wrong: `bustomer 1412` where `customer 1412` had been. So compare every row with what you know from elsewhere, and write the right ones into `found_rows`. If the header of the page is broken, the error stays the same.

### The WAL may still have the page

The first change of a page after a checkpoint writes the whole page into the WAL. Since version 16 `pg_waldump` can save these pages. Give it the oldest and the newest WAL file that you have. An error at the very end of the WAL is normal:

```sh
pg_waldump --quiet --save-fullpage=/mnt/other-disk/pages \
  --relation=1663/5/16384 --block=5 --path=/var/lib/postgresql/19/main/pg_wal \
  000000010000000000000001 000000010000000000000003
```

Each file in `pages` whose name ends with `_main` is the page at one moment, and the last one is the newest. Stop the server of the copy, put that page in the place of the damaged one, start it again, and ask as above:

<!-- changes the copy only -->

```sh
dd if="$(ls /mnt/other-disk/pages/*_main | tail -n 1)" bs=8192 seek=5 conv=notrunc \
  of=/var/lib/postgresql/19/copy/base/5/16384
```

The rows are as they were at that moment. In our test all 141 were right. A table has a new file after each 131,072 pages, so page 200,000 is page 68,928 of `base/5/16384.1`.

Next: [put the rows back](#put-the-rows-back).

## Long values: a TOAST table

Values that are too long for a page are kept in a TOAST table beside the table. Ask which table it belongs to:

```sql
SELECT oid::regclass AS name FROM pg_class
WHERE reltoastrelid = pg_filenode_relation(1663, 16384);
```

With a streaming standby, [move to it](#a-table-move-to-the-standby). Otherwise list the rows whose long value cannot be read. All others are fine:

<!-- your: table key -->

```sql
CREATE UNLOGGED TABLE missing_rows AS SELECT id FROM accounts WITH NO DATA;
DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT ctid, id FROM accounts LOOP
    BEGIN
      PERFORM length(a::text) FROM accounts a WHERE a.ctid = r.ctid;
    EXCEPTION WHEN data_corrupted OR io_error THEN
      INSERT INTO missing_rows SELECT id FROM accounts a WHERE a.ctid = r.ctid;
    END;
  END LOOP;
END $$;
```

[Fetch these rows from the backup](#fetch-the-missing-rows). Then put the values back, here in the column `body`, and write the table anew:

<!-- changes the table -->

```sql
SET zero_damaged_pages = on;
UPDATE accounts a SET body = f.body FROM found_rows f WHERE (a.id) = (f.id);
VACUUM FULL accounts;
RESET zero_damaged_pages;
```

If `VACUUM` ends with `missing chunk number`, a value is still lost, because the backup did not have its row. Put something in its place that you will recognize, and run the box again:

<!-- changes the table -->

```sql
UPDATE accounts SET body = '(lost)' WHERE (id) IN
  (SELECT id FROM missing_rows EXCEPT SELECT id FROM found_rows);
```

If triggers send mails, run `SET session_replication_role = replica;` before the `UPDATE`. In the end remove the helpers with the last command of [Put the rows back](#put-the-rows-back).

## “could not read block”: the file is too short

```text
ERROR:  could not read blocks 709..709 in file "base/5/16384": read only 0 of 8192 bytes
```

**Stop everything that writes to this table now.** New rows take the places of the lost ones, and the index then leads queries for a lost row to a new one. In our test a query for account 200,000 gave the row of account 301,300, without an error.

Up to version 16 it says `could not read block 709 in file`. If [the file belongs to an index](#which-table-or-index-is-it), rebuild it. If it belongs to a table, **do not rebuild the index yet**, because it may be the last one that knows about the missing rows. We cut the last 10 pages off the file of a table, and this is what we saw:

- `SELECT count(*)` gave 98,700 instead of 100,000, without an error. In a table with longer rows it even gave the full number, because PostgreSQL had counted in the index.
- `pg_checksums` found nothing wrong.
- The error came only when the index led a query to a missing row.
- After `REINDEX TABLE accounts` the error was gone, and so was the last trace of 1,300 rows.

The way back: [list the missing rows](#a-table-list-the-missing-rows), and [fetch them](#fetch-the-missing-rows). When they are in `found_rows`, the index has done its work. Rebuild it, and only then [put the rows back](#put-the-rows-back):

<!-- changes the indexes -->

```sql
REINDEX TABLE accounts;
```

In our test all 1,300 returned. If the list is empty, the table has every row that its key knows, and you can rebuild the indexes.

If the message ends with `Input/output error`, the disk refuses to read. Copy what you can to a good disk before anything else. This case is not in our test.

## Settings that hide the damage

You may find the advice to turn on one of these two settings and go on working. In our test each of them changed what other people’s queries saw.

**`zero_damaged_pages`** takes the damaged page for an empty one. The count was 99,859, with a warning in this session only. After that every other session got 99,859 too, without a warning and without an error, until the server was restarted. The index also forgot each lost row that a query asked for meanwhile, and that stayed after the restart.

**`ignore_checksum_failure`** reads the page as it is, with the wrong row in it. Here too the other sessions then read the damaged page without an error until a restart.

In the box of [Put the rows back](#put-the-rows-back) the first one does no harm if the box ends well: nobody else can use the table meanwhile, and afterwards the damaged file is gone.

## Look for more damage

This compares all tables with their B-tree indexes while people work:

```sh
pg_amcheck --all --install-missing --heapallindexed
```

The [look at every page](#make-a-copy-first) does the same for the checksums of a running server. For a server that is stopped there is this program:

```sh
pg_checksums --check -D /var/lib/postgresql/19/main
```

Both look at the files of one server only: a clean standby says nothing about the disk of the primary.

These programs find different damage, and some of it none of them finds: [what data checksums miss](https://ingotsql.com/data-checksums#what-they-find-and-what-they-miss).

## When there is no error at all

With this error PostgreSQL has at least noticed. A disk can also return zeros, a page of another table, or the page from before the last write. Then the checksum fits, and the query gives a wrong answer without an error.

IngotSQL is PostgreSQL 19 with a fingerprint of every page kept outside the page. It notices these cases too, and answers with the right page from the standby. We damaged {{tried}} pages in six ways: PostgreSQL 19.0 gave {{wrong}} wrong answers and {{errors}} errors, IngotSQL gave {{right}} right answers. It is free and still early work. [Try it on one machine](https://ingotsql.com/#try), or look at [the test](https://ingotsql.com/evidence).
