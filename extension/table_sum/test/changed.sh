#!/bin/bash
# Changes tables after the snapshot was taken: table_sums() has to give a clear error, never the number of something else.
# Usage, not as root: changed.sh WORKDIR BINDIR
set -u
work=$1 bin=$2
export LC_ALL=C PGHOST=$work PGUSER=postgres PGDATABASE=postgres PGPORT=5501
failed=0
mkdir -p "$work" && cd "$work" || exit 1
trap '[ -f c/postmaster.pid ] && "$bin/pg_ctl" -s -m immediate -D c stop' EXIT
q() { "$bin/psql" -XAtq -v ON_ERROR_STOP=1 "$@" 2>&1; }
sums="SELECT * FROM table_sums('x')"
says() { case $3 in *"$2"*) echo "ok: $1";; *) echo "NOT OK: $1, expected: $2"; echo "$3" | head -12; failed=1;; esac; }
tables() { q > /dev/null <<'SQL'
SET client_min_messages = warning;
DROP SCHEMA IF EXISTS x, y CASCADE;
CREATE SCHEMA x;
CREATE TABLE x.t (a int, b int);
INSERT INTO x.t VALUES (1, 2), (3, 4);
CREATE TABLE x.n (a int, b int);
CREATE TABLE x.root (k int, v int) PARTITION BY LIST (k);
CREATE TABLE x.mid PARTITION OF x.root FOR VALUES IN (1, 2) PARTITION BY LIST (k);
CREATE TABLE x.leaf PARTITION OF x.mid FOR VALUES IN (1);
CREATE TABLE x.other PARTITION OF x.root FOR VALUES IN (3);
INSERT INTO x.root VALUES (1, 1), (1, 2), (3, 3);
CREATE TABLE x.alone AS SELECT 9 AS k, 9 AS v;
SQL
}
# after WHAT EXPECTED CHANGE [QUERY]: takes the snapshot, lets another session make the change, then asks
after() { tables; says "$1" "$2" "$(q -c 'BEGIN ISOLATION LEVEL REPEATABLE READ' -c 'SELECT 1' -c "\\! \"$bin/psql\" -XAtq -c '$3'" -c "${4:-$sums}")"; }
changed() { after "$1" "ERROR:  table $2 after the snapshot was taken" "$3"; }

"$bin/initdb" --no-sync -A trust -U postgres -E UTF8 --locale=C -D c > c.log 2>&1 || { tail -3 c.log; exit 1; }
printf "listen_addresses = ''\nunix_socket_directories = '%s'\nfsync = off\nport = 5501\n" "$work" >> c/postgresql.conf
"$bin/pg_ctl" -s -w -D c -l c.log start || { tail -5 c.log; exit 1; }
q -c 'CREATE EXTENSION table_sum' || exit 1
tables; before=$(q -c "$sums")

after "rows that came later do not count" "$before" 'INSERT INTO x.t VALUES (5, 6); DELETE FROM x.t WHERE a = 1; UPDATE x.leaf SET v = 7'
after "a table that came later is not listed" "$before" 'CREATE TABLE x.later AS SELECT 1'
after "PostgreSQL itself finds no rows after TRUNCATE, without an error" $'1\n0' 'TRUNCATE x.t' 'SELECT count(*) FROM x.t'
changed "TRUNCATE" '"x"."t" was truncated or rewritten' 'TRUNCATE x.t'
changed "a new file for the table" '"x"."t" was truncated or rewritten' 'ALTER TABLE x.t ALTER a TYPE bigint'
changed "DROP" '"x"."t" was dropped' 'DROP TABLE x.t'
changed "another table with the same name" '"x"."t" was dropped' 'DROP TABLE x.t; CREATE TABLE x.t (a int, b int)'
changed "a new name" '"x"."t" was renamed' 'ALTER TABLE x.t RENAME TO old'
changed "a new schema" '"x"."t" was renamed' 'CREATE SCHEMA y; ALTER TABLE x.t SET SCHEMA y'
changed "a new name for the schema" '"x"."t" was renamed' 'ALTER SCHEMA x RENAME TO y; CREATE SCHEMA x; CREATE TABLE x.t (a int, b int)'
changed "two tables swap their names" '"x"."t" was renamed' 'ALTER TABLE x.t RENAME TO old; ALTER TABLE x.n RENAME TO t; ALTER TABLE x.old RENAME TO n'
changed "a new name for a table with partitions" '"x"."root" was renamed' 'ALTER TABLE x.root RENAME TO old'
changed "two columns swap their names" '"x"."t" got other columns' 'ALTER TABLE x.t RENAME a TO c; ALTER TABLE x.t RENAME b TO a; ALTER TABLE x.t RENAME c TO b'
changed "a column is dropped" '"x"."t" got other columns' 'ALTER TABLE x.t DROP b'
changed "a column is dropped and added again" '"x"."t" got other columns' 'ALTER TABLE x.t DROP b; ALTER TABLE x.t ADD b int DEFAULT 5'
changed "a column is added" '"x"."t" got other columns' 'ALTER TABLE x.t ADD c int DEFAULT 5'
changed "a column gets another type, the file stays" '"x"."t" got other columns' 'ALTER TABLE x.t ALTER a TYPE oid'
changed "ATTACH PARTITION" '"x"."root" got or lost a partition' 'ALTER TABLE x.root ATTACH PARTITION x.alone FOR VALUES IN (9)'
changed "a new partition" '"x"."root" got or lost a partition' 'CREATE TABLE x.p9 PARTITION OF x.root FOR VALUES IN (9)'
changed "DETACH PARTITION" '"x"."root" got or lost a partition' 'ALTER TABLE x.root DETACH PARTITION x.other'
changed "DETACH PARTITION with partitions of its own" '"x"."root" got or lost a partition' 'ALTER TABLE x.root DETACH PARTITION x.mid'
changed "DETACH PARTITION CONCURRENTLY" '"x"."root" got or lost a partition' 'ALTER TABLE x.root DETACH PARTITION x.other CONCURRENTLY'

# The name goes to another table while table_sums() already waits for the lock.
tables
q -c BEGIN -c 'ALTER TABLE x.t RENAME TO old' -c 'ALTER TABLE x.n RENAME TO t' \
  -c 'DO $$ BEGIN WHILE NOT EXISTS (SELECT FROM pg_locks WHERE NOT granted) LOOP PERFORM pg_sleep(0.02); END LOOP; END $$' -c COMMIT > other.log &
until [ "$(q -c "SELECT count(*) FROM pg_locks WHERE granted AND mode = 'AccessExclusiveLock' AND relation::regclass::text IN ('x.t', 'x.n', 'x.old')")" -ge 2 ]; do sleep 0.05; done
says "the name goes to another table during the wait" 'ERROR:  table "x"."t" was renamed after the snapshot was taken' "$(q -c "$sums")"
wait
# No lock stops a new name for a schema. Two schemas swap their names all the time: every number still has to come from the tables of the snapshot.
q > /dev/null <<'SQL'
CREATE SCHEMA v;
CREATE SCHEMA w;
SELECT format('CREATE TABLE v.t%s AS SELECT 1 AS a; CREATE TABLE w.t%s AS SELECT generate_series(1, 2) AS a', i, i) FROM generate_series(1, 60) i \gexec
SQL
PGAPPNAME=swap q -c "DO \$\$ BEGIN WHILE clock_timestamp() < statement_timestamp() + interval '4 s' LOOP
  ALTER SCHEMA v RENAME TO s; ALTER SCHEMA w RENAME TO v; ALTER SCHEMA s RENAME TO w; COMMIT; PERFORM pg_sleep(random() * 0.01); END LOOP; END \$\$" &
sleep 0.3
swapped=$(q <<'SQL'
DO $$ DECLARE good int := 0; late int := 0; wrong int := 0; kinds int; BEGIN
  WHILE EXISTS (SELECT FROM pg_stat_activity WHERE application_name = 'swap') LOOP
    BEGIN
      SELECT count(DISTINCT rows) INTO kinds FROM table_sums('v');
      IF kinds = 1 THEN good := good + 1; ELSE wrong := wrong + 1; END IF;
    EXCEPTION WHEN serialization_failure THEN late := late + 1;
    END;
    COMMIT;
  END LOOP;
  RAISE NOTICE '% right, % errors, % wrong', good, late, wrong;
END $$;
SQL
)
wait
case $swapped in *" 0 right"*) says "at least one right number while schemas swap their names" "some right" "$swapped";; esac
says "schemas swap their names during the run (${swapped#*  })" ", 0 wrong" "$swapped"
# Nobody can change a table between the check and the end of the transaction.
tables
says "a change waits for the end of the transaction" 'canceling statement due to lock timeout' \
  "$(q -c BEGIN -c "$sums" -c "\\! \"$bin/psql\" -XAtq -c 'SET lock_timeout = 100' -c 'ALTER TABLE x.root DETACH PARTITION x.mid'")"

# Without the right to read every row there is an error, never the number of a part.
tables
q -c 'CREATE ROLE reader' -c 'GRANT USAGE ON SCHEMA x TO reader' -c 'GRANT SELECT ON ALL TABLES IN SCHEMA x TO reader'
reader() { q -c 'SET ROLE reader' -c "$sums"; }
says "a role that may read all tables" "$before" "$(reader)"
q -c 'ALTER TABLE x.t ENABLE ROW LEVEL SECURITY'
says "a table with row level security" 'ERROR:  query would be affected by row-level security policy for table "t"' "$(reader)"
q -c 'ALTER TABLE x.t DISABLE ROW LEVEL SECURITY' -c 'REVOKE SELECT ON x.t FROM reader' -c 'GRANT SELECT (a) ON x.t TO reader'
says "a right on one column only" 'ERROR:  permission denied for table t' "$(reader)"

[ $failed = 0 ] && echo "All tests passed." || echo "Some tests FAILED."
exit $failed
