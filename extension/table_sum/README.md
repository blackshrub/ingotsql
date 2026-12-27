# table_sum

One number per table. Two servers that hold the same rows give the same number, whatever their version, the order of the rows or the layout of the files.
So you can check a standby, a restored backup, an upgraded server or a logical copy against the original. It is an extension, PostgreSQL itself stays as it is.

    make PG_CONFIG=/path/to/pg_config install
    CREATE EXTENSION table_sum;
    SELECT * FROM table_sums();
    SELECT count(*), row_sum(t.*) FROM t;

The first query lists all tables with their rows and their sum, from one snapshot. `table_sums('public')` lists one schema. The second reads one table, and
`row_sum` also works on the result of any other query. A line looks like this: `public.p | 20 | dac43aa9fcfe6199560d39209f8ab27b`.

Run it on both sides while they hold the same state, and compare the two outputs with `diff`. For a dump, use the snapshot that `pg_dump --snapshot` used.
`add_sums(sum)` adds the numbers of shards or partitions: the result is the number of the whole table, if their columns stand in the same order as in the table.

## What it proves
The same rows and the same sum mean the same content. A lost row, a doubled row, a changed bit, a NULL in place of an empty text or two swapped values change the
sum. Every row gets a 128-bit hash (SipHash-2-4), and the hashes are added up. [FORMAT.md](FORMAT.md) says exactly how, so another program can compute the same number.

Without a key this protects against accidents. Somebody who wants to hide a change could look for other rows with the same sum. To rule that out, draw a new key for every comparison and give it to both sides.
Nobody knew it when the rows were written. Make the key on a machine that you do not check:

```sql
SELECT gen_random_uuid();
```

Then use it on both sides:

```sql
SELECT * FROM table_sums(key => 'the uuid from above');
```

## What it does not prove
- The server that you ask computes the number. If somebody has changed the server program itself, it can lie about the number as well as about the rows.
- It reads tables, not indexes. An index that misses rows is a job for `amcheck`.
- It does not know whether a value is right. A wrong value that was copied well gives the same number.
- It leaves out sequences, materialized views, large objects, table definitions and permissions.
- It reads and unpacks every value of every table on both sides, and holds a read lock on all tables until the end of the transaction, as `pg_dump` does.

## What counts
- Columns count by their place. Their names and types do not count, so `text` and `varchar` give the same number. Dropped columns, compression and TOAST do not count.
- Enums count by label, `regclass` and the like by the name of the object, text in UTF-8. All NaN are the same. 1.0 and 1.00 are different, so are 0 and -0: a dump keeps both apart.
- `EUC_JP`, `EUC_TW` and `EUC_JIS_2004` have two codes for some characters. A text with the second code counts by its bytes, so a change from one to the other is found.
- Stored generated columns count, because queries read them. Virtual ones do not: nothing is stored.
- Partitions have a line of their own and count under every parent.
- Unlogged and foreign tables are listed without a number, and so is the parent of such a partition. A standby cannot read the first, and the rows of the second are elsewhere.

## What is left
In these cases the same content can give two numbers:
- Types that the extension does not know count by the text of their output function: geometric types, `tsvector`, `jsonpath`, and the types of other extensions. Both sides have to print the same text.
- `jsonb` with letters outside ASCII in databases with different encodings, any text in `SQL_ASCII`, and the second codes named above count by their bytes.
- `char(n)` is filled up to n bytes in `SQL_ASCII` and to n characters elsewhere.
- A column of type `oid` counts as a number, also when it points to a large object.

Bytes that stand for no character, such as 0x81 in `WIN1252`, stop the run with an error that names them.

A table that was dropped, truncated, rewritten or renamed after the snapshot gives an error, and so does a table that got other columns or got or lost a partition. Then run it again.
PostgreSQL itself gives no error there: after a `TRUNCATE`, a query with an older snapshot finds no rows.
A schema can get another name at any moment, and no lock stops that. So every query also says which table it has read, and another one than that of the snapshot is an error.

Do not run it as a superuser on tables of people whom you do not trust. The planner of PostgreSQL can run a function that the
owner of a table has put into an index, with the rights of whoever reads the table. This is so for every `SELECT`. A role with
`pg_read_all_data` is enough to read all tables. If some have row level security, the role also needs `BYPASSRLS`, or you get an error.

A row of more than 1 GB gives an error, as it does in `COPY`. On big-endian machines the extension does not compile.

## Tests
`make installcheck` tests the numbers themselves. `test/equal.sh WORKDIR BINDIR [OLD_BINDIR]` copies a database in six ways and changes it in six.
`test/recompute.py --compare` computes every number of a database a second time without the extension, from the printed values and FORMAT.md, with a SipHash of its own.
`test/recompute.sql` makes tables with every type for it.
`test/changed.sh WORKDIR BINDIR` changes tables after the snapshot was taken and expects the error.
All of them pass on PostgreSQL 15.20, 16.16, 17.12, 18.7 and 19.0, and `equal.sh` also from each of them to 19.0 and from 15.20 to each newer one.
