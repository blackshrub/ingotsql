# Roadmap

IngotSQL starts from PostgreSQL 19. The goal is to beat it, and also CockroachDB, YugabyteDB, TiDB, Vitess, ClickHouse and
DuckDB: in speed, in keeping data safe, in staying up, in security and after a disaster.

That is a goal. So far all seven have been measured with damaged files (R1), ClickHouse and DuckDB in analytics (A1), and
Vitess with transactions on one server (T1, T2). **Against CockroachDB, YugabyteDB and TiDB nothing else is measured yet, so
we claim nothing else about them.**

## What counts as a win

1. Same machines, same data, same promise. A confirmed transaction survives the same failures and has the same isolation
   level. A fast result with weaker promises does not count, for us or for them.
2. The rival runs its newest stable version, with the settings its own documentation recommends for that load. The settings
   are published.
3. Many runs, median and 95% interval. We win when the whole interval is on our side. Anything else is a tie or a loss.
4. The script and the raw data are in this repository, in [evidence/claims.md](evidence/claims.md). Losses are listed too.
5. All protections are on when we measure our speed.
6. The loads for transactions and analytics are derived from TPC-C and TPC-H. The results cannot be compared with
   published TPC results, and we do not use the names of TPC metrics for them.

## What we know about the rivals

Read on 2026-12-26 in their own documents. It decides how we have to test.

- CockroachDB's documentation says that [one node](https://docs.cockroachlabs.com/docs/stable/cockroach-start-single-node)
  is not meant for performance tests. A win on one server proves little there, so T3 and T4 count. Its
  [license](https://github.com/cockroachdb/cockroach/blob/master/LICENSE) asks for everything that is needed to repeat a
  published test, and we publish that anyway.
- The highest isolation level of TiDB is
  [snapshot isolation](https://docs.pingcap.com/tidb/stable/transaction-isolation-levels/). YugabyteDB can
  [fall back to it](https://docs.yugabyte.com/stable/architecture/transactions/isolation-levels/), depending on how it was
  installed. Every run checks the level first.
- Vitess can commit across shards as a whole, but
  [without isolation](https://vitess.io/docs/24.0/reference/features/distributed-transaction/): other queries can see half
  of it.
- Analytics is the widest gap. In the published results of [ClickBench](https://github.com/ClickHouse/ClickBench), which
  ClickHouse maintains, the fastest of the repeated runs of all 43 queries add up to 9 s for ClickHouse, 25 s for DuckDB
  and 11,875 s for PostgreSQL with default settings, all on a c6a.4xlarge machine. The sums are ours.

## The measurements

The rival named first is expected to be the hardest one. "Open" means that nobody has been measured yet.

### Data stays right

| # | Measurement | Rivals | Now |
| --- | --- | --- | --- |
| R1 | Wrong answers after 600 damaged pages | all seven | A tie with CockroachDB, YugabyteDB and TiDB: 0. ClickHouse 1, DuckDB 56, PostgreSQL 196, MySQL for Vitess 200 |
| R2 | Confirmed transactions lost in 400 power cuts | all seven, DuckDB with one writer because it has no server | 0 for us, 0 for PostgreSQL |
| R3 | The same with a disk that forgets what it confirmed, and one replica | CockroachDB, YugabyteDB, TiDB, Vitess, PostgreSQL | 0% of the confirmed transactions for us, 11% for PostgreSQL |
| R4 | Broken promises under faults, with the workloads that Jepsen uses: node kills, network splits, wrong clocks, full disks | CockroachDB, YugabyteDB, TiDB, Vitess | open |

### The service stays up

| # | Measurement | Rivals | Now |
| --- | --- | --- | --- |
| U1 | Seconds without writes after the main server dies, with no confirmed transaction lost | CockroachDB, YugabyteDB, TiDB, Vitess | open |
| U2 | The same for a slow disk, a full disk and a cut network | the same four | open |
| U3 | Longest pause of writes during a version upgrade and during a schema change on a large table | the same four | open |

### After a disaster

| # | Measurement | Rivals | Now |
| --- | --- | --- | --- |
| D1 | A whole site is gone: transactions lost and seconds until writes work again | CockroachDB, YugabyteDB, TiDB, Vitess | open |
| D2 | Restore of 1 TB to a chosen second: minutes, and whether a damaged backup is noticed | all seven | open |

### Transactions

| # | Measurement | Rivals | Now |
| --- | --- | --- | --- |
| T1 | One server, TPC-C workload: new orders per minute and 99th percentile | PostgreSQL, Vitess, then the others | PostgreSQL: tie in 3 of 3 numbers. Vitess: ahead in 3 of 3 numbers. The others are open |
| T2 | One server, single-row reads and writes: 99th percentile at 16, 256 and 10,000 connections | PostgreSQL, Vitess, then the others | With huge pages. PostgreSQL: tie in 15, ahead in 1, behind in 3 of 19 numbers. Vitess: ahead in 16, tie in 1, behind in 2 of 19 numbers. The others are open |
| T3 | Three servers with every commit on two of them: the same numbers | Vitess, TiDB, YugabyteDB, CockroachDB | open |
| T4 | 3, 9 and 27 servers: how much of the added power arrives | TiDB, Vitess, YugabyteDB, CockroachDB | open |

### Analytics

| # | Measurement | Rivals | Now |
| --- | --- | --- | --- |
| A1 | ClickBench, all 43 queries, cold and hot | ClickHouse, DuckDB | Lost. Hot: 3,488 s for us, 2,967 s for PostgreSQL, 34.0 s for DuckDB, 15.8 s for ClickHouse |
| A2 | The TPC-H queries on 100 GB | DuckDB, ClickHouse, TiDB | open |
| A3 | Loading 100 GB: time, and size on disk afterwards | ClickHouse, DuckDB | open |
| A4 | Analytics on data that transactions are changing, and how old the answers are | TiDB | open |

### Security

| # | Measurement | Rivals | Now |
| --- | --- | --- | --- |
| S1 | A fresh installation: open ports, logins without a password, traffic and files without encryption | all seven | open |
| S2 | Changed or deleted rows in the audit log that nobody notices | all seven | open |
| S3 | Crashes per CPU-year of fuzzing the network protocol and the SQL parser | all seven | open |
| S4 | A release that a third party can rebuild bit for bit, with signature and list of parts | all seven | open |

### Still a good choice in ten years

| # | Measurement | Rivals | Now |
| --- | --- | --- | --- |
| P1 | Share of PostgreSQL's own 600 tests that pass | YugabyteDB, CockroachDB | 600 for us |
| P2 | Way out: the data opens in another product without an export | all seven | yes for us, in PostgreSQL 19 |
| P3 | Work per CPU second, memory per connection, bytes per stored row | all seven | open |

## Order

Each step ends with rows in [evidence/claims.md](evidence/claims.md). A step that does not win gets fixed or gets listed as
lost.

1. **Disks that lie.** Done for a primary with a synchronous standby: nothing confirmed is lost when a disk forgets what it
   confirmed. The cases that are left are under "Not proven" in the claims.
2. **Know the gap.** Run R1 to R3, T1, T2 and A1 to A3 once against all seven on one machine. This decides how much work
   steps 5 to 7 need.
3. **Repair on the standby too, and a cheaper map.** The sixth patch repairs pages on the standby. The fifth keeps the map
   in memory and puts small tables in shared files. The seventh makes WAL files in advance, and no commit goes into a file
   whose name is not safe on disk yet. All pass the same tests as before. [What it costs](evidence/claims.md#what-it-costs)
   says how much time each of them saves. The ninth
   fills the map for data that came from PostgreSQL, so old pages are protected from the first start.
4. **Failover without loss** (R4, U1 to U3, D1, D2). It has to be faster than the elections of the distributed databases.
5. **Transactions on one server** (T1, T2). Today [level with PostgreSQL](evidence/claims.md#transactions-on-one-server).
   Next are thousands of direct connections. Each one is a process in PostgreSQL and here, so 10,000 of them take
   [29 GB of memory](evidence/claims.md#the-same-rows-with-huge-pages) with huge pages, and more than 32 GB without them.
   Vitess takes 6.7 GB. So connections have to share processes, without a pooler in front and without losing what a session
   holds.
6. **Analytics** (A1 to A4). ClickHouse and DuckDB store columns and PostgreSQL stores rows, so this needs a second storage
   format next to the first, and a query engine that works on batches.
7. **Many servers** (T3, T4). Tables spread over servers, with transactions across them.

Security (S1 to S4) and compatibility (P1 to P3) are part of every step.

## What others keep for paying customers

Everything we have built so far is in this repository, open source [under the LGPL](LICENSING.md). Features that other
databases keep for paying customers are on our list too. We plan a paid edition, and have not decided which of them go into it:

1. Encryption on disk. Not built yet. S1 measures it.
2. An audit log. Not built yet. S2 measures it.
3. Limits for each user. Not built yet.

Connections that somebody records today stay closed to a quantum computer: [done](evidence/claims.md#connections-that-somebody-records-today)
with the eighth patch, for servers and clients with OpenSSL 3.5. Backups and receipts for the content of tables come next.

## Switch from what you have

Moving is what keeps people with a database, also when they know a better one. So we want the same way for every source: run
both side by side, prove that both hold the same rows, change places, and keep the old one as the way back.

| You run | Today | Next |
| --- | --- | --- |
| PostgreSQL 19 | [Four commands](docs/switch.md#next-to-the-old-server) and one restart, with a way back | Measure the pause on a machine that does nothing else |
| PostgreSQL 15 to 18 | [Three commands](docs/switch.md#from-postgresql-15-to-18) and one pause, with a way back | Measure the pause on a machine that does nothing else, and move between two machines |
| PostgreSQL at a cloud provider | `pg_dump` | The same commands, as far as the provider allows logical replication |
| Oracle | Nothing | PL/SQL and Oracle's types, then a tool that compares both |
| SQL Server, MySQL, Db2 | Nothing | Not started |

## What nobody can win

A commit that waits for another site takes at least one round trip to it, for every database. With the same promise the best
result there is a tie. A cluster of one kind of server will also not lead every row above at the same moment: the engine for
analytics costs memory that transactions could use. Where we have to choose, correct data comes first.
