# Claims

A claim counts only when it has a row here with its test and its raw data. Every number below was measured from 2026-12-26
to 2026-12-28 on one machine (Xeon Gold 6138, 64 threads, shared with other work), with data checksums on. What the integrity
map costs and the transactions were measured on a rented server that did nothing else.

## Proven

600 pages were damaged on the disk while both servers were stopped, 100 for each kind in the list below. Then the servers
started again, and every row on those pages was asked for by primary key.

| # | Claim | IngotSQL | PostgreSQL 19.0 | pgrust 0.4-beta | Raw data |
| --- | --- | --- | --- | --- | --- |
| 1 | Without a standby, no damaged page gives a wrong answer | 600 errors, 0 wrong | 300 errors, 300 wrong | 300 errors, 300 wrong | [damage](2026-12-26-damage.json) |
| 2 | With a standby, the query gets the right answer | 600 right | 300 errors, 300 wrong | 300 errors, 300 wrong | [damage](2026-12-26-damage.json) |
| 3 | The repair is on disk: right answers with the standby off again, and `pg_checksums` finds no bad page | 600 right, 0 bad | 0 repaired, 300 bad | 0 repaired, `pg_checksums` not available | [damage](2026-12-26-damage.json) |
| 4 | 68 rounds of `kill -9` during transactions and DDL lose no confirmed transaction and raise no false alarm | 17,345 confirmed, 0 lost, 0 false alarms | not run | not run | [crash](2026-12-26-crash.json) |
| 5 | After those kills the map still works: 600 zeroed pages | 600 caught, 600 healed | not run | not run | [crash](2026-12-26-crash.json) |
| 6 | A PostgreSQL 19 data directory opens in our build and goes back, also after a kill, and `pg_upgrade` works with copy, link and swap | 10 starts and 3 upgrades, same content, 0 false alarms | is the other half of the test | not run | [swap](2026-12-26-swap.json) |
| 7 | Passes the core, isolation and contrib tests of PostgreSQL 19.0 | 600 of 600 | 600 of 600 | not run | [regress](2026-12-26-regress.txt) |
| 8 | Passes PostgreSQL's own tests for recovery, replication, backup, upgrade and tools, with internal assertions on | 36 of 37 groups, and the last one with `crash_recovery_margin = 0` | 37 of 37 groups | not run | [ours](2026-12-28-ten-patches-tap.txt), [PostgreSQL](2026-12-26-tap.txt) |
| 9 | A power cut at a random moment loses no confirmed transaction | 400 cuts, 0 lost | 400 cuts, 0 lost | 194 cuts, 0 lost | ours [1](2026-12-26-powercut-ours-1.json) [2](2026-12-26-powercut-ours-2.json), PostgreSQL [1](2026-12-26-powercut-postgresql-1.json) [2](2026-12-26-powercut-postgresql-2.json), [pgrust](2026-12-26-powercut-pgrust.json) |
| 10 | After a power cut no healthy page is called damaged | 0 of 400 cuts | 6 of 400 cuts | 4 of 194 cuts | the same files |

Row 8 was measured with all ten patches. With [four](2026-12-26-tap-repeat.txt), [five](2026-12-27-tap.txt),
[six](2026-12-27-six-patches-tap.txt), [seven](2026-12-27-seven-patches-tap.txt),
[eight](2026-12-27-eight-patches-tap.txt) and [nine](2026-12-27-nine-patches-tap.txt) it gave the same. With the default
settings 12 checks in 6 of the 60 files of `src/test/recovery` fail, and 33 checks did not run because two of those files stop
at a failure. All 12 expect that old WAL is removed at once, or that a replication slot becomes invalid because its WAL is
gone. `crash_recovery_margin` keeps that WAL a minute longer.

IngotSQL is PostgreSQL 19.0 with ten patches, which came one after another. The other rows show the first measurements: rows 1 to 7 with one patch, rows 9 and 10 with three, rows 11 to 15 with four.
The tests ran again with every later patch. The files of row 7 hold only names and results, so they are the same for every
version.

| Test | Four patches | Five patches | Six patches | Seven patches | Eight patches | Nine patches | Ten patches |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Rows 1 to 3, 600 damaged pages | [0 wrong answers](2026-12-26-damage-repeat.json) | [0 wrong answers](2026-12-27-damage.json) | [0 wrong answers](2026-12-27-six-patches-damage.json) | [0 wrong answers](2026-12-27-seven-patches-damage.json) | [0 wrong answers](2026-12-27-eight-patches-damage.json) | [0 wrong answers](2026-12-27-nine-patches-damage.json) | [0 wrong answers](2026-12-28-ten-patches-damage.json) |
| Rows 4 and 5, `kill -9` | 73 kills, [0 of 9,707 lost](2026-12-26-crash-repeat.json) | 32 kills, [0 of 3,843 lost](2026-12-27-crash.json) | 35 kills, [0 of 5,951 lost](2026-12-27-six-patches-crash.json) | 71 kills, [0 of 8,875 lost](2026-12-27-seven-patches-crash.json) | 64 kills, [0 of 9,455 lost](2026-12-27-eight-patches-crash.json) | 64 kills, [0 of 7,816 lost](2026-12-27-nine-patches-crash.json) | 86 kills, [0 of 12,622 lost](2026-12-28-ten-patches-crash.json) |
| Row 6, to PostgreSQL 19 and back | [same content](2026-12-26-swap-repeat.json) | [same content](2026-12-27-swap.json) | [same content](2026-12-27-six-patches-swap.json) | [same content](2026-12-27-seven-patches-swap.json) | [same content](2026-12-27-eight-patches-swap.json) | [same content](2026-12-27-nine-patches-swap.json) | [same content](2026-12-28-ten-patches-swap.json) |
| To the build with one patch less and back | not run | [same content](2026-12-27-swap-four-patches.json) | [same content](2026-12-27-six-patches-swap-five-patches.json) | [same content](2026-12-27-seven-patches-swap-six-patches.json) | [same content](2026-12-27-eight-patches-swap-seven-patches.json) | [same content](2026-12-27-nine-patches-swap-eight-patches.json) | [same content](2026-12-28-ten-patches-swap-nine-patches.json) |
| Row 7, PostgreSQL's 600 tests | [600 pass](2026-12-26-regress-repeat.txt) | [600 pass](2026-12-27-regress.txt) | [600 pass](2026-12-27-six-patches-regress.txt) | [600 pass](2026-12-27-seven-patches-regress.txt) | [600 pass](2026-12-27-eight-patches-regress.txt) | [600 pass](2026-12-27-nine-patches-regress.txt) | [600 pass](2026-12-28-ten-patches-regress.txt) |
| Rows 9 and 10, 200 power cuts | [0 of 24,810 lost](2026-12-26-powercut-ours-repeat.json) | [0 of 26,381 lost](2026-12-27-powercut-ours.json) | [0 of 24,680 lost](2026-12-27-six-patches-powercut.json) | [0 of 24,419 lost](2026-12-27-seven-patches-powercut.json) | [0 of 23,717 lost](2026-12-27-eight-patches-powercut.json) | [0 of 19,225 lost](2026-12-27-nine-patches-powercut.json) | [0 of 26,663 lost](2026-12-28-ten-patches-powercut.json) |
| Rows 11 to 13, 400 power cuts on a disk that forgets | see there | 0 of 16,714 lost, 399 starts right: [1](2026-12-27-forgetful-disk-ours-1.json) [2](2026-12-27-forgetful-disk-ours-2.json) [3](2026-12-27-forgetful-disk-ours-3.json) [4](2026-12-27-forgetful-disk-ours-4.json) | 0 of 16,221 lost, 397 starts right: [1](2026-12-27-six-patches-forgetful-disk-1.json) [2](2026-12-27-six-patches-forgetful-disk-2.json) [3](2026-12-27-six-patches-forgetful-disk-3.json) [4](2026-12-27-six-patches-forgetful-disk-4.json) | 0 of 14,752 lost, 399 starts right: [1](2026-12-27-seven-patches-forgetful-disk-1.json) [2](2026-12-27-seven-patches-forgetful-disk-2.json) [3](2026-12-27-seven-patches-forgetful-disk-3.json) [4](2026-12-27-seven-patches-forgetful-disk-4.json) | 0 of 19,065 lost, 400 starts right: [1](2026-12-27-eight-patches-forgetful-disk-1.json) [2](2026-12-27-eight-patches-forgetful-disk-2.json) [3](2026-12-27-eight-patches-forgetful-disk-3.json) [4](2026-12-27-eight-patches-forgetful-disk-4.json) | 775 cuts, 0 of 29,200 lost, 772 starts right: [1](2026-12-27-nine-patches-forgetful-disk-try-1.json) [2](2026-12-27-nine-patches-forgetful-disk-try-2.json) [3](2026-12-27-nine-patches-forgetful-disk-try-3.json) | 400 cuts, 0 of 19,253 lost, 398 starts right: [1](2026-12-28-ten-patches-forgetful-disk-1.json) [2](2026-12-28-ten-patches-forgetful-disk-2.json) [3](2026-12-28-ten-patches-forgetful-disk-3.json) [4](2026-12-28-ten-patches-forgetful-disk-4.json) |
| Row 15, 60 staged failures | see there | [60 right](2026-12-27-staged-failures-ours.json) | [60 right](2026-12-27-six-patches-staged-failures.json) | [60 right](2026-12-27-seven-patches-staged-failures.json) | [60 right](2026-12-27-eight-patches-staged-failures.json) | [60 right](2026-12-27-nine-patches-staged-failures.json) | [60 right](2026-12-28-ten-patches-staged-failures.json) |

None of these runs called a healthy page damaged. With nine patches every try on the forgetful disk is counted. The test
machines shared a busy server, and 9 of 40 of them did not start or confirmed nothing, so those parts ran again. In 3 of the 775
cuts the server asked for a decision first, for the reason given under "Not proven". The 200 power cuts with eight patches are the second try. In the [first](2026-12-27-eight-patches-powercut-first-try.json) the kernel
of the test machine itself crashed, so 2 of its 200 cuts have no result. The other 198 were right, with 0 of 25,118 lost. In the 1 start with five patches, the 3 with six and the 1 with seven that
were not right, the server asked for a decision first, for the reason given under "Not proven". When row 9 was repeated,
PostgreSQL lost 0 of 25,622 in 200 cuts and had no false alarm this time ([power
cut](2026-12-26-powercut-postgresql-repeat.json)). pgrust was not part of the repeats.

Two of the staged failures blamed servers that were right, so we corrected them. One read from a server that was still
recovering from its archive. The other restarted a standby that then asks for no new WAL, and unmodified PostgreSQL 19 does
the same there.

The kinds of damage:

| Kind | What the disk did | Caught by checksums |
| --- | --- | --- |
| bitflip | Changed one bit | yes |
| torn | Wrote half of the page | yes |
| misplaced_same_table | Put a page in the place of another page of the table | yes |
| misplaced_other_table | Put the page with the same number from another table there | no |
| zeroed | Returned zeroes | no |
| lost_write | Said the write was done and kept the old page | no |

How the power is cut: the database runs in a virtual machine with Linux 6.12 and ext4. Its disk is a program that keeps
every write and every flush in order, so any moment of the recording can be the moment of the cut. What was flushed before
that moment is on the disk. Of everything later a random part is lost, down to single sectors. Four clients move money
between accounts while tables are created, dropped and vacuumed. Then the database starts on what is left, and the test
looks for every confirmed transaction, compares every account with the journal, checks the indexes and reads all pages.
`shared_buffers` is 2 MB, a WAL file 1 MB and `max_wal_size` 8 MB, with a checkpoint every 30 s, so that much happens in a
short recording.

The 400 cuts of row 9 are 40 moments in each of 10 recordings, with 3,018 confirmed transactions for our build and 3,010 for
PostgreSQL. In 27 and 25 of the cuts nothing had been confirmed yet, so there was nothing to lose. Where this page gives a
sum over the cuts, such as 24,680, it counts a transaction again in every later cut of its recording.

In 20 of our 400 cuts, and in 20 of PostgreSQL's, a second virtual machine mounted the disk. For the others `e2fsck`
replayed the journal of the file system and the database ran without a virtual machine, on files copied out of the disk. Our
build knows `pg_control` by its inode and birth time and would see that this is a copy. So the test checks that they are
right on the disk, and then enters those of the copied file. Six disks with pgrust gave no result in the virtual machine:
three ran into the time limit of the test, one was not reached because the machine had stopped before it, and two did not
start because of an old lock file. They are not counted.

In 5 of the 6 setups of row 4 `fsync` was off, because a killed process loses nothing that the kernel already has. 11 of its
68 rounds killed one process of the server and not the whole server.

The alarms in row 10 are about the free space map. Recovery can read a page of it that is half written, shortly before it
restores that page. We log this as a debug message, the other two as a damaged page.

### A disk that forgets what it confirmed

Some disks say that a flush is done while the data is still in their cache. In this test the disk forgets its last 20
flushes at the moment of the power cut. Both databases have a synchronous standby on a disk that tells the truth, and both
primaries start again on what is left.

| # | Claim | IngotSQL | PostgreSQL 19.0 |
| --- | --- | --- | --- |
| 11 | No confirmed transaction is lost | 400 cuts, 0 of 16,772 lost | 400 cuts, 2,174 of 19,093 lost |
| 12 | The primary starts and all its answers are right | 399 of 400 | 109 of 400 |
| 13 | The standby follows the primary again without being rebuilt | 399 of 400 | 45 of 400 |
| 14 | After the start, no table or index that a query can read holds a change from after the end of the WAL | 0 of 399 starts | 100 of 389 starts |

Raw data: ours [1](2026-12-26-forgetful-disk-ours-1.json) [2](2026-12-26-forgetful-disk-ours-2.json)
[3](2026-12-26-forgetful-disk-ours-3.json) [4](2026-12-26-forgetful-disk-ours-4.json), PostgreSQL
[1](2026-12-26-forgetful-disk-postgresql-1.json) [2](2026-12-26-forgetful-disk-postgresql-2.json)
[3](2026-12-26-forgetful-disk-postgresql-3.json) [4](2026-12-26-forgetful-disk-postgresql-4.json).

The 400 cuts are 25 moments in each of 16 recordings. In these recordings 1,611 transactions were confirmed with our build
and 1,613 with PostgreSQL. A transaction is looked for again in every later cut of its recording, and that adds up to the
16,772 and 19,093 in row 11. In 56 of our cuts and in 50 of PostgreSQL's nothing had been confirmed yet, so there was
nothing to lose.

For row 14 the test reads every page right after recovery and compares it with the end of the WAL. A page that is newer
holds a change that the rest of the database knows nothing about. In 1 of our 399 starts such pages were left in files that
no table uses. With six patches it was 2 of 397.

The other 291 cuts with PostgreSQL: 206 gave wrong answers and no error, 17 gave wrong answers with an error in the log, in
57 a query failed, and in 11 the server did not start. Whenever the primary started, the test also asked the standby. With
both databases it still had every confirmed transaction, so switching to it would have lost nothing. In those 206 cuts
PostgreSQL gave no reason to switch. One client prepares its transactions first. The standby shows them only after the
commit, so up to 13 of them are not counted as missing there.

What our build did in the 400 cuts: it fetched missing WAL from the standby in 364, and went without a small state file that
the disk had lost in 2. In 1 it did not start and asked for a decision. The data directory had been copied to that disk just
before, and the disk had forgotten its first start there. The server cannot tell this from an old copy that somebody starts by
mistake. No transaction had been confirmed yet at that moment.

In runs 2 and 4 `crash_recovery_margin` had its default of 60 s, in runs 1 and 3 it was 5 s. In runs 3 and 4 the standby
answered 20 ms later. One of the four clients recorded positions of a replication origin.

### Failures staged one at a time

Random cuts seldom hit a rare moment. `recovery.py` therefore builds 60 situations one by one. It takes away WAL, pages or
state files that the disk had confirmed, stops a start halfway, lets the standby come late, be promoted or lose its own
WAL, restores a backup, or starts a copy of the data directory. Each situation has one right end. In 46 the server runs
with every confirmed transaction and the standby follows it. In 9 the start is refused, also at the second try. In 5
transactions are gone, because nobody has them or because the owner decided to go on without them, and the log must say so.

| # | Claim | IngotSQL | PostgreSQL 19.0 |
| --- | --- | --- | --- |
| 15 | Every staged failure ends as it should | 60 of 60 | 29 of 60 |

Raw data: [ours](2026-12-26-staged-failures-ours.json), [PostgreSQL](2026-12-27-staged-failures-postgresql.json),
[PostgreSQL before the test was corrected](2026-12-26-staged-failures-postgresql.json). In 16 of its other 31 situations
PostgreSQL refused to start, so nothing was lost as long as the standby was there. In 8 it started without changes that it
had confirmed, and gave no error. In 2 it started although WAL was missing and nobody had told it to go on without the
standby. The test ends there and does not count what is gone. In 3 the old primary could not become a standby of the
promoted one, in one of them not even with `pg_rewind`. In 1 it did, but answered queries before its data was consistent. In
1 it wrote pages with changes that the standby did not have yet.

Many of these situations come from three reviews of our own code. The version before the first review had passed 400 random
cuts with 0 of 17,905 transactions lost, though in 2 of them it called pages of a system index damaged that were not
([1](2026-12-26-forgetful-disk-first-version-1.json) [2](2026-12-26-forgetful-disk-first-version-2.json)
[3](2026-12-26-forgetful-disk-first-version-3.json) [4](2026-12-26-forgetful-disk-first-version-4.json)). It ended 41 of the
60 situations wrong, some of them without an error ([staged](2026-12-26-staged-failures-first-version.json)).

### A damaged page on the standby

A standby repairs a page with a copy from its primary. The primary is ahead, so its page can hold changes that the standby
has not replayed yet. The copy therefore counts from the point in the WAL at which the primary made it. A query waits until
the standby has replayed that far. If recovery itself needs the page, it skips the changes of this one page until it gets
there, and then puts the copy in its place.

`standby.py` builds 22 situations. The disk of the standby damages a page of a table, an index, a sequence or a visibility
map, or keeps an old one. The primary changes the page meanwhile, is down, drops or shortens the table, or has the same
damage. The standby is killed or promoted while it waits, or it was the primary before. In three situations many clients
change the same few pages for 12 seconds while the disk damages one after the other. In 14 situations the standby has to get
its page back. In 4 the page is not needed any more and recovery has to go on. In 3 nobody can give the right page, and
queries have to say so. In 1 a sequence must not give a value twice.

| # | Claim | IngotSQL | PostgreSQL 19.0 |
| --- | --- | --- | --- |
| 16 | Every situation with a damaged page on the standby ends as it should | 22 of 22 | 3 of 22 |

Raw data: [ours](2026-12-27-damaged-standby-ours.json), [ours with internal
assertions](2026-12-27-damaged-standby-ours-assertions.json), [PostgreSQL](2026-12-27-damaged-standby-postgresql.json). With
the seventh patch it is 22 of 22 again ([ours](2026-12-27-seven-patches-damaged-standby.json), [with
assertions](2026-12-27-seven-patches-damaged-standby-assertions.json)), and with the eighth
([ours](2026-12-27-eight-patches-damaged-standby.json), [with assertions](2026-12-27-eight-patches-damaged-standby-assertions.json)), the ninth
([ours](2026-12-27-nine-patches-damaged-standby.json), [with assertions](2026-12-27-nine-patches-damaged-standby-assertions.json)) and the tenth
([ours](2026-12-28-ten-patches-damaged-standby.json), [with assertions](2026-12-28-ten-patches-damaged-standby-assertions.json)). PostgreSQL has no repair, so in 14 of the situations
an error is the best that it can do. In 14 of its other 19 the standby stopped. In 3 a query got an error and the page
stayed damaged. In 1, a sequence, the page was not repaired. In 1, with an old page, the query got wrong rows and no error.

### The same damage in other databases

`rivals.py` loads 100,000 rows, changes every row once, and stops the database. Then it damages one block in the files of
the table, in one of the six ways above, starts the database again and asks for all rows: 200 questions by primary key and
one scan of the whole table. It does this 600 times for each database, every time on a fresh copy. An answer counts as wrong
when rows are different or missing and there was no error.

| # | Claim | IngotSQL | CockroachDB | YugabyteDB | TiDB | ClickHouse | DuckDB | PostgreSQL | MySQL |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 17 | 600 damaged blocks, one at a time, without a replica: wrong answers without an error | 0 | 0 | 0 | 0 | 1 | 56 | 196 | 200 |

So this is a tie with CockroachDB, YugabyteDB and TiDB ([raw data](2026-12-27-damaged-files-eight-databases.json)). The
wrong answers of the others:

| Damage, 100 times each | ClickHouse | DuckDB | PostgreSQL | MySQL |
| --- | --- | --- | --- | --- |
| torn | 1 | 0 | 0 | 0 |
| misplaced_same_table | 0 | 21 | 0 | 0 |
| misplaced_other_table | 0 | 30 | 47 | 100 |
| zeroed | 0 | 0 | 49 | 0 |
| lost_write | 0 | 5 | 100 | 100 |

- Versions: CockroachDB 26.4.3, YugabyteDB 2026.1.3.3, TiDB 8.5.8, ClickHouse 26.12.8.12, DuckDB 2.0.1, PostgreSQL 19.0,
  MySQL 8.4.13. MySQL stands for Vitess, which keeps its tables in MySQL. All of them ran as one server with the checks that
  they have by default.
- The rest was noticed, or it had no effect on any answer: 267 times with CockroachDB, 3 times with YugabyteDB, once with
  TiDB, 118 times with DuckDB, 104 times with PostgreSQL. Many of these blocks hold only old versions of rows, which nobody
  reads. IngotSQL calls such a page damaged too.
- When MySQL and CockroachDB notice the damage, the whole server stops. IngotSQL, PostgreSQL and YugabyteDB give an error
  and go on with other queries. ClickHouse had not answered all questions after ten times the usual time in 211 of its 599
  cases. We count that as noticed. TiDB had not answered all questions after ten times the usual time in 2 of its 599 cases.
  We count that as noticed.
- With a page of another table MySQL writes the wrong page number to its log, all 100 times, and still sends the wrong rows
  without an error. For a lost write its log says nothing. PostgreSQL's log says nothing about any of its wrong answers.
- ClickHouse has a checksum for every compressed block, but it does not say to which version of the file the block belongs.
  In the one wrong case a small column file was half old. We then damaged that file on purpose ([raw
  data](2026-12-27-clickhouse-old-columns.json)): with its second half old, 68 of 200 questions got old values without an
  error and 34 got an error. With the whole file old, all 200 got old values and there was no error.
- Several of these databases can repair or replace a damaged copy when they have replicas. That was not measured.

### A WAL file whose name is not safe yet

A new WAL file is filled under another name and then renamed. An old file that is used again gets its new name the same way.
From then on everybody can write to it, but a power cut can still take the name back until the file system has saved it. The
`fdatasync()` that confirms a commit does not save it on ext4 ([test](2026-12-27-ext4-new-name.txt)). At the next start the
file is then missing, and with it the commits in it.

`newname.py` stops one process right after it has renamed such a file. Then it writes rows, one commit each, until three of
them are in that file or a commit has to wait, kills all processes, gives the file its old name back and starts the server
again ([raw data](2026-12-27-new-wal-name.json)).

| # | Claim | IngotSQL | PostgreSQL 19.0 |
| --- | --- | --- | --- |
| 18 | No confirmed transaction is lost when the power goes in that moment | 0 of 75 with an old file, 0 of 17 with a file made in advance. The commit waits | 3 of 74 lost with an old file |

The moment is staged. On a real machine it lasts as long as one or two syncs, and none of the cuts in row 9 hit it. The
seventh patch closes the gap. Before it our build lost 3 of 39 like PostgreSQL.

### Connections that somebody records today

Whoever records an encrypted connection can decrypt it once there is a large quantum computer, unless both sides agreed on
their key with ML-KEM (FIPS 203). OpenSSL 3.5 does this by itself. The default of `ssl_groups` in PostgreSQL 19 switches it
off, and our eighth patch switches it on. All cryptography comes from OpenSSL. Both servers ran with the settings that
`initdb` leaves, and with OpenSSL 3.5.10 on both sides.

| # | Claim | IngotSQL | PostgreSQL 19.0 | Raw data |
| --- | --- | --- | --- | --- |
| 19 | The key exchange uses ML-KEM without any setting | X25519MLKEM768, also when the client offers it only as its second choice | X25519 | [connections](2026-12-27-eight-patches-connections.json) |
| 20 | Password logins work with every kind of server certificate | 4 of 4: RSA, Ed25519, ML-DSA-65, ML-DSA-87 | 1 of 4: RSA. The others end with "could not find digest for NID UNDEF" | the same file |
| 21 | Somebody in the middle is noticed when a certificate of the server can be bound to the login, and the client checks no certificate | 3 of 3 attacks | 3 of 3 attacks | [attacks](2026-12-27-eight-patches-attacks.json) |

ML-KEM needs OpenSSL 3.5 on both sides. Ubuntu 24.04 and Debian 12 have older versions, so there the key exchange stays as it
was. A client with OpenSSL 3.0 still gets in with an RSA certificate. PostgreSQL's own TLS tests and the new ones pass with
OpenSSL 3.5.10, 3.3.2, 3.0 and 1.1.1w and with LibreSSL 4.0.0 ([counts](2026-12-27-eight-patches-tls.txt)). Not tested: OpenSSL in FIPS mode.

If all certificates of a server are Ed25519 or ML-DSA, a login cannot be bound to them. Then a client that checks no certificate
does not notice somebody in the middle, as the fourth attack in the file shows. Use `sslmode=verify-full` with them. In
PostgreSQL 19 no password login works with such a server unless the client switches channel binding off.

### Moving a running server here and back

[ingotsql-switch](../docs/switch.md) moves PostgreSQL 19 to our build while eight clients transfer money. Their connection string names
both servers. Our build joins as a standby, both compute one number per table for the same moment, they change places, and
PostgreSQL follows. Then the same way back. A ninth client writes without waiting for the disk. PostgreSQL keeps its settings
outside the data directory, as on Debian and Ubuntu. This ran on the shared machine, so the pauses in the file say nothing
about speed. For row 27 the clients use savepoints, rollbacks and transactions in two phases. Its file also has three faults that
we planted in the tool, and the test noticed all of them.

| # | Claim | Result | Raw data |
| --- | --- | --- | --- |
| 22 | No confirmed transaction is lost or done twice on the way there and back | 0 of 604,688 lost, 0 twice, total balance right | [switch](2026-12-27-nine-patches-switch.json) |
| 23 | Both servers have the same content, while people write | equal 3 of 3 times, and one changed row was found | the same file |
| 24 | The tool refuses where going on would lose data | 6 of 6: another major version, a missing extension, a role that sees less, an old server that still runs, one that was killed, one that went on alone | the same file |
| 25 | `pg_upgrade` from PostgreSQL 15.20, 16.16, 17.12 and 18.7 keeps every table as it was | 4 of 4, one number per table | [upgrade](2026-12-27-seven-patches-upgrade.txt) |
| 26 | It works with the packages that people have: PostgreSQL 19 from apt.postgresql.org and PostgreSQL 16 from Ubuntu 24.04, there and back, and an upgrade from that 16 | 37 of 37 steps, with German messages on both servers | [packages](2026-12-28-switch-packages.txt) |
| 27 | Comparing makes nobody wait | equal 100 of 100 times while 32 clients committed 125,130 transactions. The test looked 9,751 times for a client that waits for the tool, and there was none. No client got an error | [moment](2026-12-27-eight-patches-moment.json) |
| 28 | An old page is noticed after the move, even if nobody has changed it since. `join` fills the map before the first start | 1 of 1. In PostgreSQL its checksum is right (rows 1 to 3) | [switch](2026-12-27-nine-patches-switch.json) |

The tool is newer than these files, because it has learned the way from version 15 to 18 since. The version that is here now
gave the same: [0 of 111,790 lost, 0 twice](2026-12-28-switch-same-version.json), and equal
[100 of 100 times](2026-12-28-switch-same-version-moment.json) while 32 clients committed 70,104 transactions.
In the same test the disk of the PostgreSQL 19 standby loses one write. PostgreSQL reads that table without an error, and
`compare` names it.

### From PostgreSQL 15 to 18, and back

The files of these versions are different, so `ingotsql-switch` uses logical replication. [older.py](../bench/switch/older.py) moves PostgreSQL
15.20, 16.16, 17.12 and 18.7 to our build, back, and to our build again, while clients transfer money. They connect again by themselves
and ask whether their last transaction arrived. 28 times something goes wrong in the middle: a signal stops the tool, a server is
killed or does not answer, a login is refused, a client holds a lock. Then `take-over` has to finish the move, or everything
has to be as before. The longest pause in these files is 22.8 s, on the shared machine and with these faults. It says nothing
about speed. Two of the runs (from 16, and from 15 to an unmodified 19) are second runs. In the first ones the test itself failed:
once it wanted to stop a process that had just ended, once it put `psql` back before the tool missed it.

| # | Claim | Result | Raw data |
| --- | --- | --- | --- |
| 29 | No confirmed transaction is lost or done twice | 0 of 1,087,645 lost, 0 twice | from [15](2026-12-28-switch-from-15.txt), [16](2026-12-28-switch-from-16.txt), [17](2026-12-28-switch-from-17.txt) and [18](2026-12-28-switch-from-18.txt) |
| 30 | At no moment do both servers accept changes | 0 of 77,768 looks | the same files |
| 31 | After something went wrong in the middle, one server accepts changes and the other one follows, at once or after the next `take-over` | 28 of 28 times on each version | the same files |
| 32 | Comparing makes nobody wait here too, and locks no table | equal 30 of 30 times on each version while 32 clients wrote. The test looked 59,905 times for a client that waits for the tool, and there was none. Four mistakes that we planted in the tool were noticed in 36 of 36 comparisons | [moment](2026-12-28-older-versions-moment.json) |
| 33 | `compare` says equal only when it can know it. Its login may not replicate, a second subscription runs, a table is still being copied, no slot is free, a prepared transaction stays open | 30 of 30 checks on each version | [obstacles](2026-12-28-older-versions-obstacles.json) |
| 34 | A client that begins its transactions with `READ WRITE`, as `lib/pq` does, writes nothing on the server that is closed. The setting `default_transaction_read_only` alone does not stop it | every write refused, there and on the way back, and every confirmed row on both servers | [mistakes](2026-12-28-older-versions-mistakes.txt) |
| 35 | What people do by mistake does no harm: an address that leads to another server, two `take-over` at once, a table, view, role or grant changed on one server only. The tool refuses and names it, and nothing has changed | 94 of 94 checks on each version, with the rows above and below | the same file |
| 36 | A table made after `join` loses no rows either, while somebody's transaction that wrote to it is open. PostgreSQL before 15.13, 16.9 and 17.5 forgets its later changes then, and says nothing | every confirmed row is there, on 17.4 too. Without the lock that the tool takes for a moment, 250 of 280 rows were missing there | the same file |
| 37 | The same change on both servers can still give them different rows: a new column that each one fills with `now()` or a random value, or a table that gets another name while somebody writes to it. `take-over` stops and names the column or the table | it named the four columns and the table, and none of the four columns that are the same on both: empty, with a constant, or only longer | the same file |
| 38 | A standby that takes the place of the closed server refuses every write too, also from a session that was there before. It goes on following, and `take-over` back to it works | every write refused, and a later row arrived | the same file |
| 39 | When `take-over` is killed at the worst moment and somebody still writes on the old server, the next `take-over` or `finish` names the tables | both named them, and the old server refused every write from then on | the same file |
| 40 | This is no advantage over PostgreSQL 19: with an unmodified 19.0 as the new server the test of rows 29 to 31 passes too | 0 of 608,888 lost, 0 twice | from [15](2026-12-28-switch-from-15-to-postgresql-19.txt) and [17](2026-12-28-switch-from-17-to-postgresql-19.txt) |

### Rows that a copy of a running server must not lose

A program that copies a running server for logical replication makes a slot and reads all tables through its snapshot, which shows
them as they were at that moment. In PostgreSQL 19.0 there is an instant in which nothing protects the old rows: the slot has given
up its protection, and the session does not count yet. A `VACUUM` in that instant removes rows that the snapshot still has to show,
and the copy gets no error. The tenth patch changes the order of these two steps. [gap.py](../bench/switch/gap.py) stops the server
there with a debugger, deletes 100 of 1,000 rows, changes 100 others and runs `VACUUM`. How often this happens without a debugger
we do not know. The first copy of a table in PostgreSQL's own logical replication does not use such a snapshot.

| # | Claim | IngotSQL | PostgreSQL 19.0 | Raw data |
| --- | --- | --- | --- | --- |
| 41 | The snapshot of a new slot shows every row as it was | 1,000 of 1,000 rows right | 100 rows missing and 100 with their later value, without an error. Through the index 200 are missing | [snapshot](2026-12-28-exported-snapshot.txt) |

### A stopped server, checked without its own programs

[docs/format.md](../docs/format.md) describes byte by byte what we add to a data folder. [read_map.py](../bench/damage/read_map.py)
follows it in Python, without other packages, and compares every page of a stopped server with the map.
[read_map_test.py](../bench/damage/read_map_test.py) makes tables of 1 to 5,000 pages, indexes, a second tablespace, copied
databases and a table of two files. Then it damages nine pages: an old version put back, two pages of other tables, three
emptied and three with a flipped bit. At the end PostgreSQL 19.0 reads our WAL and recovers from it after a crash. The two
older layouts on that page come from our code and were not tested.

| # | Claim | IngotSQL | PostgreSQL 19.0 | Raw data |
| --- | --- | --- | --- | --- |
| 42 | A program of 168 lines that shares no code with the server finds every damaged page of a stopped one | 9 of 9 named, and none of the 20,495 others with an entry | `pg_checksums` names 3 of 9, those with a flipped bit | [output](2026-12-28-file-format.txt) |

### What the programs of PostgreSQL find by themselves

Two guides on the website are for people with plain PostgreSQL: [fix "invalid page in
block"](https://ingotsql.com/invalid-page-in-block) and [data checksums](https://ingotsql.com/data-checksums).
[guides.py](../bench/damage/guides.py) runs every command in them on PostgreSQL 19.0. It fails when a guide has a command, an
answer or a row of its table that is not from this run. It also damages ten pages of a table and ten pages of its index in each
of six ways, and asks `pg_checksums`, `pg_amcheck` and ten queries.

| # | Claim | IngotSQL | PostgreSQL 19.0 | Raw data |
| --- | --- | --- | --- | --- |
| 43 | The programs of PostgreSQL do not find a lost write or an emptied page in a table | not asked here, see row 1 and 2 | `pg_checksums` names 0 of 20 pages, `pg_amcheck` finds nothing, and 20 of 20 queries give a wrong answer. In an index `pg_amcheck` finds both | [output](2026-12-28-guides.txt) |

### A second server from a running one

[`ingotsql-clone`](../docs/clone.md) makes a second server on the same machine, and the file system lets both share their
blocks. In [clone.py](../bench/clone/clone.py) eight clients move money between three tables all the time and know what the
server has confirmed. [power.sh](../bench/clone/power.sh) takes the power away from the file system. All of it ran on XFS in
one virtual machine.

| # | Claim | With `ingotsql-clone` | What PostgreSQL 19.0 has itself | Raw data |
| --- | --- | --- | --- | --- |
| 44 | A server is cloned while people work, and the clone has all money and the last transaction of every client | 20 of 20 from IngotSQL, 5 of 5 from an unmodified 19.0 | `CREATE DATABASE` with `file_copy_method = clone` refuses while one session is open. With none it made a second database in the same server. `pg_basebackup` copies a running server, and every block of it | [IngotSQL](2026-12-28-clone.txt), [PostgreSQL](2026-12-28-clone-of-postgresql.txt) |
| 45 | It takes little space at first | 102 MB more on the disk for a database of 5,107 MB | `pg_basebackup` took 5,356 MB for the same one | the first file |
| 46 | The source is killed while the tool copies. It loses nothing, and the half copy does not start | 8 of 8 | not run | the first file |
| 47 | The power goes right after the tool has ended, and the clone is whole | 3 of 3. Without the last flush of the tool 2 of 2 were wrong, and `pg_amcheck` found nothing | not run | [power](2026-12-28-clone-power.txt) |
| 48 | IngotSQL opens the clone of an unmodified PostgreSQL 19.0, and every row is as before | 1 of 1 | not asked | the second file |

## What it costs

Extra time with the map on, compared with the same build with the map off and with PostgreSQL 19.0. All three ran at the
same moment on one processor of a rented server that did nothing else (Intel Xeon Gold 6336Y @ 2.40GHz, Ubuntu 24.04.5 LTS,
[details](2026-12-27-map-cost-machine.txt)), with all nine patches. In each of 20 rounds they started with new data, whose
files were once in memory and once on a disk. The table has 3,000,000 rows and does not fit in `shared_buffers`, so nearly
every page is checked again when it is read. Each server makes the same 60,000 write transactions. Median and 95% interval.
A minus means less time.

| | In memory, against the map off | In memory, against PostgreSQL | On a disk, against the map off | On a disk, against PostgreSQL |
| --- | --- | --- | --- | --- |
| Read transactions | +0.5% (-0.4% to +1.0%) | +1.5% (-0.2% to +3.1%) | +0.9% (-0.4% to +2.0%) | +3.0% (+1.7% to +3.3%) |
| CPU time of the server for one of them | +0.6% (-0.1% to +1.3%) | +2.9% (+1.0% to +3.8%) | +2.2% (+1.2% to +3.0%) | +4.8% (+3.7% to +5.7%) |
| Write transactions | -0.7% (-1.1% to +1.9%) | +1.3% (+0.5% to +2.4%) | -0.0% (-2.2% to +1.4%) | +2.3% (+1.5% to +4.3%) |
| CPU time of the server for one of them | +1.1% (+0.4% to +2.3%) | +4.3% (+3.5% to +4.8%) | +0.9% (-0.2% to +1.7%) | +6.1% (+5.0% to +7.1%) |
| Scan of a whole table | +5.7% (+4.3% to +7.2%) | +5.7% (+4.5% to +6.5%) | +6.0% (+4.9% to +7.2%) | +6.2% (+5.5% to +7.8%) |
| Loading 700,000 rows and an index | +1.3% (-3.4% to +3.2%) | +0.9% (-2.1% to +3.6%) | +1.7% (-0.8% to +4.0%) | -7.5% (-7.9% to -5.8%) |
| Creating 300 tables | +3.2% (+2.6% to +3.6%) | +3.5% (+3.1% to +4.0%) | +4.4% (+3.0% to +5.9%) | +5.6% (+5.3% to +6.3%) |
| Checkpoint right after that | +15.5% (+13.9% to +18.5%) | +14.3% (+13.5% to +15.4%) | +4.8% (+4.7% to +4.9%) | +0.1% (+0.0% to +0.1%) |

With the data in memory the map costs time in writes (CPU time), the scan of a table, creating 300 tables and a checkpoint
with 300 new tables. For the other 4 the interval includes zero. With the data on a disk the map costs time in reads (CPU
time), the scan of a table, creating 300 tables and a checkpoint with 300 new tables. For the other 4 the interval includes
zero. The checkpoint on the disk took 1.31 s with the map, 1.25 s without it and 1.31 s with PostgreSQL. Raw data:
[memory](2026-12-27-map-cost-memory.json), [disk](2026-12-27-map-cost-disk.json).

Earlier versions of our build ran on the other processor at the same time, next to this one and all with the map on. The
fifth patch keeps parts of the map in memory and gives small tables shared files. The seventh lets a background process make
WAL files in advance. Without it a session that needs a new file makes it and waits, and `crash_recovery_margin` causes more
of that than PostgreSQL has, because it keeps old files that PostgreSQL would use again.

| | In memory, nine patches against four | In memory, nine against six | On a disk, nine against four | On a disk, nine against six |
| --- | --- | --- | --- | --- |
| Read transactions | -0.3% (-1.3% to +0.5%) | -0.8% (-2.1% to +0.1%) | -0.5% (-2.2% to +0.1%) | -0.3% (-2.3% to +0.8%) |
| CPU time of the server for one of them | -0.0% (-1.1% to +0.5%) | -1.1% (-2.8% to -0.5%) | -0.9% (-2.6% to -0.1%) | -1.2% (-2.8% to -0.3%) |
| Write transactions | +0.4% (-1.7% to +1.5%) | +0.4% (-1.1% to +2.7%) | -8.2% (-9.8% to -7.4%) | -7.6% (-10.1% to -5.7%) |
| CPU time of the server for one of them | +0.3% (-0.8% to +1.6%) | -0.3% (-0.9% to +0.6%) | +0.6% (-0.1% to +1.6%) | +1.0% (-0.6% to +2.9%) |
| Scan of a whole table | +0.8% (-0.3% to +2.0%) | -0.1% (-7.0% to +1.2%) | +0.6% (-0.1% to +1.5%) | +0.2% (-0.5% to +1.6%) |
| Loading 700,000 rows and an index | -1.5% (-3.1% to -0.9%) | -0.7% (-1.0% to -0.3%) | -13.6% (-14.6% to -11.7%) | -13.1% (-14.8% to -10.6%) |
| Creating 300 tables | -2.0% (-2.3% to -1.7%) | -0.0% (-0.2% to +0.2%) | -7.1% (-8.4% to -5.8%) | -0.1% (-0.7% to +0.3%) |
| Checkpoint right after that | -4.6% (-6.5% to -3.3%) | -5.1% (-6.4% to -4.6%) | -19.2% (-19.7% to -19.0%) | +0.0% (-0.0% to +0.0%) |

The newest version is not slower than the older ones in anything. In memory, creating 300 tables takes 2.0% less time than
with four patches, the checkpoint after that 4.6% less, and loading a table 1.5% less.

On a disk it saves more, because a session no longer makes WAL files itself. A write transaction takes 8.2% less time than
with four patches and 7.6% less than with six, and loading a table 13.6% and 13.1% less. The checkpoint with 300 new tables
takes 19.2% less than with four.

In a measurement before this one, with seven patches, the scan of a table on a disk took 5.2% longer than with four. Every
version wrote for two seconds there, so the faster one had changed more pages when the scan began. With the same number of
write transactions for all the difference is gone: +0.6% (-0.1% to +1.5%).

Raw data: [memory](2026-12-27-map-cost-earlier-memory.json), [disk](2026-12-27-map-cost-earlier-disk.json).

Files made in advance have a price too. With `synchronous_commit = off` a crash can take the commits of the last three
`wal_writer_delay` (0.6 s), as in PostgreSQL, and in addition those from the time in which the WAL writer fills a new file.
And a disk that is nearly full is full up to four files (64 MB) earlier.

Two changes and a test came after this measurement ([difference](2026-12-27-after-the-cost.diff)). One change is about an
error while a file gets its name, the other about how `pg_waldump` looks for a file.

The first measurement, with four patches and on the machine that the tests above share with other work, is replaced by this
one ([memory](2026-12-26-overhead-memory.json), [disk](2026-12-26-overhead-disk.json)). Its CPU times were wrong in single
rounds, because the test missed processes that had just ended.

What it costs not to trust the disk, compared with PostgreSQL 19.0. Both have a synchronous standby. 16 clients write, in
slices of 3 seconds that run at the same moment for both. The difference is the median over these pairs of slices, so it is
not the ratio of the two columns before it. The interval holds 95%, or it is the lowest and the highest of 3 runs. Raw data:
[first minute and starts](2026-12-26-margin.json), [after 100 s of load](2026-12-26-margin-warm.json).

| Situation | PostgreSQL 19.0 | IngotSQL | Difference | Interval |
| --- | --- | --- | --- | --- |
| Transactions per second, first minute | 493 | 488 | -3.2% | -4.7% to -0.5% |
| The same after 100 s of load | 603 | 599 | -2.5% | -4.9% to +0.5% |
| Median time of a transaction, after 100 s | 21.6 ms | 21.0 ms | +0.6% | -1.9% to +4.4% |
| 99th percentile, first minute | 151 ms | 175 ms | +18.0% | +10.2% to +49.2% |
| 99th percentile, after 100 s | 94 ms | 103 ms | +11.0% | -4.7% to +34.1% |
| Loading 350,000 rows and an index, first minute | 2.24 s | 2.50 s | +11.4% | +8.6% to +19.6% |
| The same after 100 s | 2.16 s | 2.29 s | +6.9% | +1.6% to +19.6% |
| WAL on disk, first minute | 560 MB | 992 MB | +77% | +55% to +130% in 3 runs |
| WAL on disk, after 100 s | 864 MB | 2,016 MB | +133% | one run |
| Start after `kill -9` | 14.4 s | 14.3 s | -13% | -29% to -1% in 3 runs |
| Start after a power cut | 7.3 s | 14.9 s | +103% | +102% to +148% in 3 runs |
| Start after a power cut, small database without a standby | 173 ms | 546 ms | +216% | +197% to +255% |

Our build starts recovery further back than PostgreSQL, so it has more WAL to replay. The last row comes from the 200 power
cuts on an honest disk ([ours](2026-12-26-powercut-ours-repeat.json),
[PostgreSQL](2026-12-26-powercut-postgresql-repeat.json)).

`ALTER DATABASE SET TABLESPACE` takes about two minutes longer. It waits before it commits, until no recovery can start from
before the copy. Canceling it leaves the database where it was. The standby then keeps the copied files until the command
runs again. PostgreSQL leaves them there too, if it is canceled in the shorter time that it needs.

After a power failure the primary waits until its synchronous standby answers, because it cannot know whether confirmed
transactions are missing. It answers no queries during that time. The log says how to start it without the standby.
PostgreSQL starts, answers queries, and every commit then waits for the standby. Our build does not wait for a standby that
has `hot_standby` off or that needs the primary before it can answer. It starts with a warning then. After a planned restart
of the machine it waits for `pg_selfheal.startup_wait` (60 s) at most.

A page is written only when the standby has its changes. If the standby is gone, or not yet back after a start, the first
checkpoint takes up to 10 s longer. Then the log says that data is written without the standby.

If the disks of both servers forget the same transactions, nobody has them, and nothing shows the loss. The standby has to
be on another machine with its own power.

## Transactions on one server

Every database got 16 CPUs and 32 GB of one processor of the rented server ([details](2026-12-27-rented-machine.txt)). The
clients ran on the other processor and are not counted. They took turns in 3 rounds, and the order changed every round.
Every commit waits for the disk, nothing that protects the data is turned off, and all of them use READ COMMITTED. Raw data:
[transactions](2026-12-27-transactions.json).

The first load is derived from TPC-C: its mix of transactions on 200 warehouses, sent by
[go-tpc](https://github.com/pingcap/go-tpc) over 128 connections. The results cannot be compared with published TPC results.
We measured 5 minutes after 5 minutes of warm-up, so that a whole checkpoint of PostgreSQL is in them. The second load reads
or changes one of 10,000,000 rows, with [sysbench](https://github.com/akopytov/sysbench).

Median and range of the rounds. "Ahead" and "behind" mean that all rounds of the one were better than all rounds of the
other. A database that failed in most rounds is behind one that never failed.

| | PostgreSQL 19.0 | IngotSQL | Vitess 24.0.6 | IngotSQL against PostgreSQL | IngotSQL against Vitess |
| --- | --- | --- | --- | --- | --- |
| New orders per minute | 322,694 (320,816 to 332,947) | 309,554 (305,642 to 327,204) | 75,984 (75,744 to 76,172) | tie | ahead |
| 99th percentile of a new order, ms | 35.7 (31.5 to 35.7) | 41.9 (35.7 to 44) | 126 (126 to 130) | tie | ahead |
| CPU time per transaction, µs | 1,184 (1,184 to 1,190) | 1,209 (1,180 to 1,212) | 5,136 (5,133 to 5,137) | tie | ahead |
| Reads per second, 16 connections | 421,701 (418,561 to 428,469) | 420,013 (403,348 to 421,883) | 36,347 (36,067 to 36,452) | tie | ahead |
| 99th percentile, ms | 0.05 (0.04 to 0.05) | 0.05 (0.04 to 0.05) | 0.94 (0.92 to 0.95) | tie | ahead |
| CPU time per row, µs | 27.8 (27.2 to 28) | 27.9 (27.7 to 29.5) | 291 (290 to 294) | tie | ahead |
| Reads per second, 256 connections | 367,089 (361,708 to 368,091) | 361,389 (349,314 to 365,009) | 66,675 (66,675 to 66,764) | tie | ahead |
| 99th percentile, ms | 1.08 (1.08 to 1.12) | 1.08 (1.06 to 1.18) | 7.56 (7.43 to 7.56) | tie | ahead |
| CPU time per row, µs | 43.9 (43.7 to 44.5) | 44.6 (44.1 to 46.1) | 220 (220 to 221) | tie | ahead |
| Reads per second, 10,000 connections | 119,210 (81,190 to 157,229), 1 of 3 failed | 114,611, 2 of 3 failed | 20,276 (15,133 to 24,415) | both failed | behind |
| 99th percentile, ms | 268 (51.9 to 484), 1 of 3 failed | 89.2, 2 of 3 failed | 282 (282 to 282) | both failed | behind |
| CPU time per row, µs | 160 (109 to 212), 1 of 3 failed | 153, 2 of 3 failed | 252 (252 to 252) | both failed | behind |
| Writes per second, 16 connections | 120,592 (108,149 to 138,006) | 137,555 (107,861 to 138,816) | 17,347 (17,331 to 17,386) | tie | ahead |
| 99th percentile, ms | 0.29 (0.16 to 0.61) | 0.16 (0.15 to 0.62) | 2.07 (2.07 to 2.11) | tie | ahead |
| CPU time per row, µs | 61.8 (60.5 to 65.6) | 60.5 (60.2 to 65.3) | 642 (641 to 643) | tie | ahead |
| Writes per second, 256 connections | 159,010 (154,915 to 159,207) | 158,128 (155,151 to 158,165) | 31,984 (31,760 to 32,195) | tie | ahead |
| 99th percentile, ms | 4.41 (4.41 to 4.57) | 4.49 (4.41 to 4.49) | 15.8 (15.8 to 16.1) | tie | ahead |
| CPU time per row, µs | 96.9 (96.8 to 98.8) | 97.4 (97.2 to 98.8) | 440 (439 to 440) | tie | ahead |
| Writes per second, 10,000 connections | no result, 3 of 3 failed | no result, 3 of 3 failed | 32,915 (13,299 to 33,018) | both failed | behind |
| 99th percentile, ms | no result, 3 of 3 failed | no result, 3 of 3 failed | 370 (363 to 383) | both failed | behind |
| CPU time per row, µs | no result, 3 of 3 failed | no result, 3 of 3 failed | 448 (446 to 450) | both failed | behind |
| Memory of the server with 10,000 connections, GB | 33.5 (33.4 to 33.6), 1 of 3 failed | 33.4, 2 of 3 failed | 10.1 (10 to 10.9) | both failed | behind |

Against PostgreSQL 15 of these 22 numbers are a tie, in 7 both failed, and we are ahead in 0 and behind in 0. Against Vitess
we are ahead in 15 and behind in 7, all of them with 10,000 connections. New orders per minute: 0.96 times those of
PostgreSQL and 4.07 times those of Vitess.

- Vitess 24.0.6 is made for tables that are spread over many servers. Here it has one shard, with one MySQL 8.4.13, one
  vttablet, one vtgate and etcd. We tried pools of 64, 128 and 256 connections first ([raw
  data](2026-12-27-transactions-pools.json)) and took the fastest: 256 for reads, and at most 600 transactions at once.
- PostgreSQL and our build start one process for each connection. With 10,000 connections they needed more than their 32 GB,
  and Linux stopped PostgreSQL in 4 of 6 runs and our build in 5 of 6. In the runs that finished, the longest answer took 25
  s. Vitess has a pool of its own. It finished all 6 with 10 to 11 GB, and its longest answer took 0.83 s. Most
  installations put a pooler in front of PostgreSQL when there are thousands of connections. We did not.
- The server had no huge pages, so PostgreSQL and our build did not get what they can do with this many connections. Each
  process needs a table of the memory that it shares with the others, and with pages of 4 KB this table alone grew to more
  than 1 MB in a test of ours. PostgreSQL's manual recommends huge pages for a large `shared_buffers`. [The same
  rows with them](#the-same-rows-with-huge-pages) are below.
- After the last round four conditions that the tables of TPC-C have to meet were checked in every database. None was
  broken.

### The same rows with huge pages

The second load again, on the same machine with the same limits. Now Linux had set aside 4,756 huge pages of 2 MB for
PostgreSQL and for our build, which had the first eight patches. The tables of TPC-C were not loaded. No run failed. Raw data:
[connections](2026-12-28-huge-pages-connections.json), [machine](2026-12-28-huge-pages-machine.txt).

| | PostgreSQL 19.0 | IngotSQL | Vitess 24.0.6 | IngotSQL against PostgreSQL | IngotSQL against Vitess |
| --- | --- | --- | --- | --- | --- |
| Reads per second, 16 connections | 437,546 (435,209 to 439,240) | 432,805 (432,175 to 435,334) | 36,925 (36,796 to 36,971) | tie | ahead |
| 99th percentile, ms | 0.04 (0.04 to 0.04) | 0.04 (0.04 to 0.04) | 0.92 (0.92 to 0.92) | tie | ahead |
| CPU time per row, µs | 26.3 (26.1 to 26.4) | 26.6 (26.5 to 26.6) | 282 (282 to 283) | behind | ahead |
| Reads per second, 256 connections | 427,416 (427,209 to 428,610) | 422,511 (420,779 to 426,427) | 66,625 (66,402 to 66,701) | behind | ahead |
| 99th percentile, ms | 0.87 (0.86 to 0.89) | 0.89 (0.87 to 0.92) | 7.56 (7.43 to 7.7) | tie | ahead |
| CPU time per row, µs | 37.5 (37.4 to 37.5) | 38 (37.6 to 38.1) | 220 (220 to 220) | behind | ahead |
| Reads per second, 10,000 connections | 58,641 (52,793 to 74,533) | 122,153 (60,956 to 148,530) | 18,834 (17,211 to 19,313) | tie | ahead |
| 99th percentile, ms | 121 (113 to 121) | 63.3 (49.2 to 115) | 282 (282 to 282) | tie | ahead |
| CPU time per row, µs | 101 (100 to 102) | 88.2 (79.8 to 99.8) | 252 (252 to 254) | ahead | ahead |
| Writes per second, 16 connections | 144,971 (139,468 to 145,168) | 142,256 (140,516 to 143,348) | 17,421 (17,256 to 17,437) | tie | ahead |
| 99th percentile, ms | 0.14 (0.14 to 0.14) | 0.15 (0.14 to 0.15) | 2.07 (2.03 to 2.07) | tie | ahead |
| CPU time per row, µs | 55.9 (55.8 to 57.1) | 57.1 (56.9 to 57.1) | 640 (640 to 641) | tie | ahead |
| Writes per second, 256 connections | 185,671 (176,371 to 185,953) | 181,108 (177,248 to 187,389) | 31,938 (31,891 to 32,103) | tie | ahead |
| 99th percentile, ms | 3.75 (3.68 to 4.1) | 4.41 (3.62 to 4.57) | 16.1 (15.6 to 16.4) | tie | ahead |
| CPU time per row, µs | 82.1 (81.1 to 82.1) | 81.5 (81.3 to 82.7) | 439 (439 to 439) | tie | ahead |
| Writes per second, 10,000 connections | 25,904 (25,764 to 41,240) | 31,424 (18,839 to 66,885) | 11,823 (11,298 to 29,358) | tie | tie |
| 99th percentile, ms | 720 (682 to 3,152) | 760 (720 to 1,051) | 363 (363 to 376) | tie | behind |
| CPU time per row, µs | 255 (252 to 368) | 258 (252 to 264) | 449 (447 to 452) | tie | ahead |
| Memory of the server with 10,000 connections, GB | 29.1 (28.9 to 30.4) | 29.2 (28.2 to 29.6) | 6.65 (6.3 to 6.9) | tie | behind |

Against PostgreSQL 15 of these 19 numbers are a tie, we are ahead in 1 and behind in 3: reading one row takes about 1% more
processor time here. Against Vitess we are ahead in 16 and behind in 2, and 1 is a tie.

- PostgreSQL and our build now finish with 10,000 connections, and they still take four times the memory of Vitess: about
  1.9 MB for each connection.
- Some connections wait very long. With 10,000 of them the longest answer took 52 s from our build, 49 s from PostgreSQL
  and 0.81 s from Vitess. The rounds differ a lot too, so the higher number of reads is a tie by our rule.

## How far we are behind in analytics

ClickBench asks 43 questions about one table with 99,997,497 rows of web traffic. Every database got 16 CPUs and 32 GB of
memory, the size of the machine that ClickBench uses most, and the settings and load commands that ClickBench has for it.
They ran one after the other. Raw data: [clickbench](2026-12-27-clickbench.json).

| | ClickHouse 26.12.8.12 | DuckDB 2.0.1 | PostgreSQL 19.0 | IngotSQL |
| --- | --- | --- | --- | --- |
| All 43 queries, first run, s | 26.1 | 65.6 | 3,109.6 | 3,598.5 |
| All 43 queries, the faster of two more runs, s | 15.8 | 34.0 | 2,966.7 | 3,488.4 |
| CPU time, the lower of these two runs, s | 220 | 474 | 12,408 | 13,239 |
| Times as long as the fastest, first run | 1.05 | 2.06 | 198.76 | 239.69 |
| Times as long as the fastest, the faster of two more runs | 1.23 | 1.62 | 448.37 | 539.34 |
| Load, s | 180 | 122 | - | - |
| Table on disk, MB | 9,082 | 19,498 | 72,099 | 72,099 |
| WAL on disk after the load, MB | none | none | 15,351 | 31,407 |
| Failed queries | 0 | 0 | 0 | 0 |

**We lose this one.** ClickHouse answers the 43 questions in 15.8 s and DuckDB in 34.0 s. PostgreSQL needs 2,967 s and our
build 3,488 s, 221 times as long as ClickHouse. PostgreSQL and our build keep whole rows, uncompressed, and read nearly the
whole table for most queries: 69 GB per run on average ([disk](2026-12-27-clickbench-disk.json)). ClickHouse and DuckDB read
only the columns that a query asks for.

Our build is also slower than the PostgreSQL it comes from. A query took 1.20 times as long (95% interval 1.15 to 1.26) and
1.06 times the CPU time (1.03 to 1.10). The extra CPU time is about what the integrity map adds to the scan of a whole table
in [What it costs](#what-it-costs). This test cannot tell whether the rest comes from our build or from other work on the
same disk: an [earlier run](2026-12-26-clickbench-postgresql-earlier.json) of PostgreSQL took 0.96 to 1.74 times as long as
this one for the six queries in it that write nothing. The comparison has to be repeated with both databases in turns.

What to know about these numbers:

- Other databases on this machine share the storage, and a large flush of our disk delayed their commits. So writes were
  limited to 250 MB/s for everyone, and a small program flushed the disk after every 8 MB, except while DuckDB ran. The limit
  slows down the load and every query that needs temporary files. PostgreSQL was within 10% of it for 328 of 9,453 s and our
  build for 362 of 10,948 s, most of that in queries 34 and 35.
- When a commit of another database took 300 ms or longer, the limit was halved. If that happened during a query of
  PostgreSQL or our build, the query was stopped and repeated with the full limit: query 43 of PostgreSQL and queries 5, 19,
  24, 33 and 41 of ours. In the last eight minutes of ClickHouse the limit was 125 MB/s, and the whole disk wrote at most
  17 MB/s in that time.
- The limit changed while PostgreSQL and our build were loaded, so their load times are not in the table.
- Our build has twice as much WAL on the disk after the load, because `crash_recovery_margin` keeps the WAL of one more
  checkpoint.
- Reads were not limited. The disk can read 8 GB/s, over 30 times what the disk of ClickBench's machine can do, so our
  numbers cannot be compared with published ones.
- "Times as long as the fastest" is how ClickBench ranks databases: (time + 10 ms) / (best time + 10 ms) for each query, and
  the geometric mean of all 43.
- Before the first run of a query the database restarts and its files leave the cache of the kernel. The host of this virtual
  machine may still have them in memory.
- Each query runs three times. ClickBench starts DuckDB again for every run. Here one process does all three, which is
  faster for DuckDB.
- PostgreSQL and our build give the same answer to 42 queries, byte for byte. Query 25 sorts by a time that several rows
  share, so more than one answer is right.
- Where ClickHouse or DuckDB differ from PostgreSQL, we know why. Query 18 has no order, and 25, 31 to 33 and 39 to 42 sort
  by a value that several rows share. In 28 and 29 PostgreSQL counts the length of a text in characters and the other two
  count bytes. In 29 the dot in DuckDB's pattern does not match a line break. In query 4 ClickHouse returns a wrong average,
  because its sum does not fit in 64 bits.

## Not proven

- Speed. Only the loading of a table took less time than with PostgreSQL. Transactions of 128 clients are a tie. The map
  makes single reads, writes on a disk and scans a little slower, and ClickBench took 18% longer in total. How much of that
  is the shared disk is not known. pgrust was not part of these measurements.
- A disk that forgets, without a synchronous standby. Nobody else has the missing transactions then.
  In 100 cuts for each database confirmed transactions were gone in 67 with our build and in 71 with PostgreSQL. In 67 and
  45 of them no query gave an error. In 4 other cuts our build refused to start, because it could see that WAL was missing.
  PostgreSQL did not start in 6
  ([ours](2026-12-26-powercut-lying-disk-ours.json), [PostgreSQL](2026-12-26-powercut-lying-disk-postgresql.json)).
- The same disk in these cases: it forgets more than `crash_recovery_margin`, the power goes out seconds after a clean
  shutdown, the standby was not connected at that moment, or `wal_level` is `minimal`. A power failure shortly after a
  failover was only staged, not cut at random moments.
- Cases in which our build asks for a decision although nothing is wrong. After a snapshot of the whole disk was restored,
  or on a file system that gives files new inode numbers at a restart, the server stops if the standby is further, until
  `pg_selfheal.fetch_wal` is set to `on` or `off`. The same happens if the power fails right after the first start of a
  copied data directory and the disk forgets that start, as in 1 of the 400 cuts above. A `kill -9` followed by a power
  failure within seconds can end in a refused start too.
- Several standbys, any of which may confirm a commit. Our build asks the one in `pg_selfheal.source`, which may not be the
  one that has the newest transaction. It writes a warning then. It gives no warning if several standbys share one name in
  `synchronous_standby_names`, and `walreceiver` is the name of every standby that sets none.
- Three things that such a disk can still take. A logical replication slot whose file was lost has to be created again.
  Settings changed with `ALTER SYSTEM` in the last minute can be gone. A table file that lost its end is not noticed. The
  last two are the same in PostgreSQL.
- Power loss on real hardware, and on another file system than ext4. Only a clone was tested on XFS (row 47).
- How much slower the source gets while `ingotsql-clone` works. It does get slower for a moment.
- Damage on a standby at random moments. Row 16 has only staged situations.
- What the repair of a standby cannot do. If a file has lost pages at its end, recovery stops, as in PostgreSQL. With
  `recovery_min_apply_delay` a page can stay unreadable for as long as that delay. A query gives up after
  `pg_selfheal.timeout` (5 s) and may work when it is tried again. If the standby is promoted while it still waits for a copy,
  the page is lost, and what the disk had there is overwritten. The primary does not give away the page of a sequence
  while that hands out values without WAL.
- Damage to WAL, the control file, the commit log or the free space map. The map does not cover them.
- Pages that nobody has written since the map was started, if nobody ran `pg_checksums --map` before, for example on a new
  standby from `pg_basebackup`. Until their next write only the checksum protects them.
- How long `pg_checksums --map` takes on a large database. It reads one page after the other.
- Moving from PostgreSQL 15 to 18 between two machines or over a slow network, from a managed service, or next to other tools that
  replicate from the same server. How long nobody can write was seen only on the shared machine.
- Other machines, other disks, larger databases and longer runs.

## Repeat it

`build.sh` downloads PostgreSQL 19.0, checks its SHA-256 and builds it with and without `patches/`. The tests need root
only to start a sandbox. They run as `nobody`, without network.

```sh
W=/path/on/a/scratch/disk; I=$W/inst; T=bench/damage; PGRUST=/path/to/pgrust-0.4-beta/bin
sh build.sh $W
sh $T/sandbox.sh $T/run.py $W/run/damage --client $I/pg19/bin \
  --engine postgresql-19.0=$I/pg19/bin --engine pgrust-0.4-beta=$PGRUST --engine ours=$I/ours/bin \
  --conf "pgrust-0.4-beta=io_method = sync" --conf "pgrust-0.4-beta=max_stack_depth = 60000" \
  --env "pgrust-0.4-beta=RUST_MIN_STACK=33554432" \
  --conf "ours=shared_preload_libraries = 'pg_selfheal'" --conf "ours=pg_selfheal.source = '{peer}'" \
  --sql "ours=CREATE EXTENSION pg_selfheal"
sh $T/sandbox.sh $T/crash.py $W/run/crash --engine $I/ours/bin --client $I/pg19/bin
CPUS=12 MEMORY=20 LIMIT=290 sh $T/sandbox.sh $T/powercut.py $W/run/powercut --name ours --engine $I/ours/bin --client $I/pg19/bin --seed 11
sh $T/sandbox.sh $T/swap.py $W/run/swap --vanilla $I/pg19/bin --ours $I/ours/bin --client $I/pg19/bin
sh $T/sandbox.sh $T/newname.py $W/run/newname --vanilla $I/pg19/bin --ours $I/ours/bin --client $I/pg19/bin   # row 18
python3 $T/ext4name.py $W/run/ext4name                                                                      # needs root
CPUS=20 MEMORY=24 sh $T/sandbox.sh $T/overhead.py $W/run/overhead --vanilla $I/pg19/bin --ours $I/ours/bin --client $I/pg19/bin
```

`bench/machine.sh` sets up an empty server with Ubuntu 24.04 or Debian 12 and two processors, and runs the speed tests on
it. DISK is formatted. The analytics that it knows too have not been measured there yet:

```sh
bench/machine.sh prepare DISK
bench/machine.sh cost
bench/machine.sh transactions
bench/machine.sh connections
```

Rows 11 to 17, and the cost of not trusting the disk. `$MYSQL` is the folder of the unpacked MySQL. `rivals.py --help` names
the other databases that it knows. `clickhouse_columns.py --clickhouse PROGRAM` damages the small files of ClickHouse:

```sh
FORGET="--client $I/pg19/bin --machines 4 --cuts 25 --confirm 100 --lie 20 --standby"
CPUS=16 MEMORY=28 LIMIT=290 sh $T/sandbox.sh $T/powercut.py $W/run/forget-ours --name ours --engine $I/ours/bin $FORGET \
  --peer pg_selfheal.source --sql "CREATE EXTENSION pg_selfheal" \
  --options "-c shared_preload_libraries=pg_selfheal" --seed 42
CPUS=16 MEMORY=28 LIMIT=290 sh $T/sandbox.sh $T/powercut.py $W/run/forget-postgresql --name postgresql \
  --engine $I/pg19/bin $FORGET --seed 42
CPUS=16 MEMORY=16 sh $T/sandbox.sh $T/recovery.py $W/run/staged-ours --engine $I/ours/bin
CPUS=16 MEMORY=16 sh $T/sandbox.sh $T/recovery.py $W/run/staged-postgresql --name postgresql --engine $I/pg19/bin
CPUS=16 MEMORY=16 sh $T/sandbox.sh $T/standby.py $W/run/standby-ours --engine $I/ours/bin
CPUS=16 MEMORY=16 sh $T/sandbox.sh $T/standby.py $W/run/standby-postgresql --name postgresql --engine $I/pg19/bin
for seed in 1 2 3 4 5 6 7 8 9 10; do
  CPUS=4 MEMORY=14 LIMIT=10800 TASKS=8000 sh $T/sandbox.sh $T/rivals.py $W/run/mysql-$seed --name mysql --engine mysql:$MYSQL --client $MYSQL --trials 60 --seed $seed
done
python3 $T/rivals.py --report $W/run/rivals.json $W/run/mysql-*/rivals.json
CPUS=24 MEMORY=24 LIMIT=600 sh $T/sandbox.sh $T/margin.py $W/run/margin --vanilla $I/pg19/bin --ours $I/ours/bin \
  --client $I/pg19/bin
```

Rows 19 to 21 need OpenSSL 3.5 in both builds, and `$OLD` is a folder with a `libpq` that uses an older one. Rows 22 to 24,
27 and 29 to 40 need the extension in both, `$PG17` is a server of another version, and so are `$PG15` to `$PG18`. `package.sh` installs packages and changes servers, so
run it as root on an empty Ubuntu 24.04 that you can throw away:

```sh
sh $T/sandbox.sh bench/connections/quantum.py $W/run/connections --vanilla $I/pg19/bin --ours $I/ours/bin --older $OLD --openssl $(command -v openssl)
sh $T/sandbox.sh bench/connections/middle.py $W/run/attacks --engine postgresql=$I/pg19/bin --engine ours=$I/ours/bin
for v in pg19 ours; do make -C extension/table_sum PG_CONFIG=$I/$v/bin/pg_config clean install; done
CPUS=8 LIMIT=280 sh $T/sandbox.sh bench/switch/switch.py $W/run/switch --vanilla $I/pg19/bin --ours $I/ours/bin --earlier $PG17/bin --seconds 6
CPUS=8 LIMIT=200 sh $T/sandbox.sh bench/switch/moment.py $W/run/moment --vanilla $I/pg19/bin --ours $I/ours/bin --times 100
LIMIT=600 sh $T/sandbox.sh $T/read_map_test.py $W/run/format --vanilla $I/pg19/bin --ours $I/ours/bin
LIMIT=600 sh $T/sandbox.sh $T/guides.py $W/run/guides --vanilla $I/pg19/bin --older $I/pg17/bin --guides $PWD/site/src/guides
for old in $PG15 $PG16 $PG17 $PG18; do
  LIMIT=900 sh $T/sandbox.sh bench/switch/older.py $W/run/from-${old##*/} --old $old/bin --ours $I/ours/bin --seconds 1
  LIMIT=500 sh $T/sandbox.sh bench/switch/moment.py $W/run/moment-${old##*/} --old $old/bin --ours $I/ours/bin --times 30
  LIMIT=300 sh $T/sandbox.sh bench/switch/obstacles.py $W/run/obstacles-${old##*/} --old $old/bin --ours $I/ours/bin
  LIMIT=500 sh $T/sandbox.sh bench/switch/mistakes.py $W/run/mistakes-${old##*/} --old $old/bin --ours $I/ours/bin
done
bash bench/switch/package.sh "$HOME/result"
```

The clones need XFS. As root, on a machine that you can throw away:

```sh
truncate -s 40G /x.img && mkfs.xfs /x.img && mkdir /x && mount -o loop /x.img /x && chown postgres: /x
su postgres -c "python3 bench/clone/clone.py --work /x/a --ours $I/ours/bin --vanilla $I/pg19/bin money kill flush blocks size"
su postgres -c "python3 bench/clone/clone.py --work /x/b --ours $I/ours/bin --vanilla $I/pg19/bin --times 5 plain blocks inside money"
useradd -M crash; bash bench/clone/power.sh /p $I/ours/bin crash
```

The seeds of runs 1 to 4 were 41, 42, 51 and 61. Runs 1 and 3 had `-c crash_recovery_margin=5` in `--options`, runs 3 and 4
had `--standby-lag 20`. The costs after 100 s of load come from `margin.py` with `--warmup 100 --runs 1 --rounds 24`.

`powercut.py` needs QEMU and `gcc`. `bench/regress.sh` runs row 7 on a build
directory, and `bench/tap.sh` runs row 8 on one that was configured with `--enable-tap-tests --enable-cassert
--enable-injection-points`. The settings for pgrust are the ones its README gives for starting
the server.

ClickBench belongs to ClickHouse, Inc. and has its own licence, so its queries are not in this repository. `$DATA` holds
`hits_0.parquet` to `hits_99.parquet` and `hits.tsv`, which `lib/download-hits-parquet-partitioned` and
`lib/download-hits-tsv` of ClickBench fetch. `$ETC` is the folder `etc/clickhouse-server` from the package `clickhouse-server`.

```sh
git clone https://github.com/ClickHouse/ClickBench $W/ClickBench
git -C $W/ClickBench checkout 7db0cb30bc69443c9bdc0577dafaf53ab2f9537b
for e in clickhouse=clickhouse:$CLICKHOUSE duckdb=duckdb:$DUCKDB postgresql=postgresql:$I/pg19/bin ours=postgresql:$I/ours/bin; do
  WRITE=250M CPUS=16 MEMORY=32 LIMIT=21600 sh $T/sandbox.sh bench/analytics/clickbench.py $W/run/${e%%=*} \
    --bench $W/ClickBench --data $DATA --clickhouse-config $ETC --engine $e
done
python3 bench/analytics/clickbench.py --compare $W/run/clickbench.json $W/run/clickhouse $W/run/duckdb $W/run/postgresql $W/run/ours
```
