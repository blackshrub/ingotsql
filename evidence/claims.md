# Claims

A claim counts only when it has a row here with its test and its raw data. Every number below was measured on
2026-12-26 on one machine (Xeon Gold 6138, 64 threads, shared with other work), with data checksums on.

## Proven

600 pages were damaged on the disk of a running setup, 100 for each kind in the list below. Then every row on those pages
was asked for by primary key.

| # | Claim | Ours | PostgreSQL 19.0 | pgrust 0.4-beta | Raw data |
| --- | --- | --- | --- | --- | --- |
| 1 | Without a standby, no damaged page gives a wrong answer | 600 errors, 0 wrong | 300 errors, 300 wrong | 300 errors, 300 wrong | [damage](2026-12-26-damage.json) |
| 2 | With a standby, the query gets the right answer | 600 right | 300 errors, 300 wrong | 300 errors, 300 wrong | [damage](2026-12-26-damage.json) |
| 3 | The repair is on disk: right answers with the standby off again, and `pg_checksums` finds no bad page | 600 right, 0 bad | 0 repaired, 300 bad | 0 repaired, `pg_checksums` not available | [damage](2026-12-26-damage.json) |
| 4 | 68 rounds of `kill -9` during transactions and DDL lose no confirmed transaction and raise no false alarm | 17,345 confirmed, 0 lost, 0 false alarms | not run | not run | [crash](2026-12-26-crash.json) |
| 5 | After those kills the map still works: 600 zeroed pages | 600 caught, 600 healed | not run | not run | [crash](2026-12-26-crash.json) |
| 6 | A PostgreSQL 19 data directory opens in our build and goes back, also after a kill, and `pg_upgrade` works with copy, link and swap | 10 starts and 3 upgrades, same content, 0 false alarms | is the other half of the test | not run | [swap](2026-12-26-swap.json) |
| 7 | Passes the core, isolation and contrib tests of PostgreSQL 19.0 | 600 of 600 | 600 of 600 | not run | [regress](2026-12-26-regress.txt) |

The kinds of damage:

| Kind | What the disk did | Caught by checksums |
| --- | --- | --- |
| bitflip | Changed one bit | yes |
| torn | Wrote half of the page | yes |
| misplaced_same_table | Put a page in the place of another page of the table | yes |
| misplaced_other_table | Put the page with the same number from another table there | no |
| zeroed | Returned zeroes | no |
| lost_write | Said the write was done and kept the old page | no |

## What it costs

Extra time with the map on, compared with the same build with the map off. Median and 95% interval.

| Situation | Cost | Interval | Raw data |
| --- | --- | --- | --- |
| Read transactions, every page comes from the kernel cache | +6.1% | -3.8% to +10.5% | [memory](2026-12-26-overhead-memory.json) |
| CPU time of those transactions | +5.7% | +1.4% to +16.6% | [memory](2026-12-26-overhead-memory.json) |
| Write transactions, same setup | +2.0% | -1.6% to +6.7% | [memory](2026-12-26-overhead-memory.json) |
| Scan of a whole table, same setup | +6.6% | +0.5% to +18.3% | [memory](2026-12-26-overhead-memory.json) |
| Read transactions, data fits in `shared_buffers` | -0.7% | -4.1% to +1.1% | [disk](2026-12-26-overhead-disk.json) |
| Write transactions, data fits in `shared_buffers` | -1.9% | -3.0% to +2.9% | [disk](2026-12-26-overhead-disk.json) |
| Creating 300 tables | +15% | +10% to +50% | [disk](2026-12-26-overhead-disk.json) |
| Checkpoint right after creating 300 tables, 5.6 s becomes 8.2 s | +43% | +40% to +48% | [disk](2026-12-26-overhead-disk.json) |

The checkpoint syncs one extra file for each small table. The CPU time of write transactions on disk varied too much to
say anything (-2% to +97%).

## Not proven

- Speed. Nothing here shows that we are faster than PostgreSQL or pgrust. The map makes us a little slower.
- Power loss. A killed process keeps what the kernel already has. A machine that loses power does not.
- A damaged standby. The same check runs there, but it was not tested and the standby is not repaired.
- Damage to WAL, the control file, the commit log or the free space map. The map does not cover them.
- Pages that nobody has written since the map was started, for example right after moving from PostgreSQL 19 or on a new
  standby. Until their next write only the checksum protects them.
- PostgreSQL's TAP tests for recovery and replication. They have not been run.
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
sh $T/sandbox.sh $T/swap.py $W/run/swap --vanilla $I/pg19/bin --ours $I/ours/bin --client $I/pg19/bin
CPUS=20 MEMORY=24 sh $T/sandbox.sh $T/overhead.py $W/run/overhead --vanilla $I/pg19/bin --ours $I/ours/bin --client $I/pg19/bin
```

`bench/regress.sh` runs row 7 on a build directory. The settings for pgrust are the ones its README gives for starting
the server.
