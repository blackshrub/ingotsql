#!/bin/bash
# Copies a database in every usual way and changes it in small ways: table_sums() has to say "equal" and "different".
# Usage, not as root: equal.sh WORKDIR BINDIR [OLD_BINDIR]
# The extension has to be installed in both. With OLD_BINDIR the original runs on that older version.
set -u
work=$1 new=$2 old=${3:-$2}
export LC_ALL=C PGHOST=$work PGUSER=postgres PGDATABASE=postgres
failed=0
mkdir -p "$work" && cd "$work" || exit 1
trap 'for d in a standby copy upgraded; do [ -f $d/postmaster.pid ] && "$new/pg_ctl" -s -m immediate -D $d stop; done' EXIT
equal() { if [ -n "$2" ] && [ "$2" = "$3" ]; then echo "ok: equal $1"; else echo "NOT OK: should be equal $1"; diff <(echo "$2") <(echo "$3") | head -8; failed=1; fi; }
other() { if [ -n "$3" ] && [ "$2" != "$3" ]; then echo "ok: different $1"; else echo "NOT OK: should differ $1"; failed=1; fi; }
q() { "$new/psql" -XAtq -v ON_ERROR_STOP=1 -p "$@"; }
sums() { q "$1" -d "${2:-postgres}" -c 'SELECT * FROM table_sums()' 2>&1; }
init() { "$1/initdb" -k --no-sync -A trust -U postgres -E UTF8 --locale=C -D "$2" > "$2.log" 2>&1 || { tail -3 "$2.log"; exit 1; }
  printf "listen_addresses = ''\nunix_socket_directories = '%s'\nwal_level = logical\nfsync = off\nport = %s\n" "$work" "$3" >> "$2/postgresql.conf"; }
start() { "$1/pg_ctl" -s -w -D "$2" -l "$2.log" start || { tail -5 "$2.log"; exit 1; }; }
stop() { "$1/pg_ctl" -s -w -m fast -D "$2" stop; }

init "$old" a 5501
start "$old" a
q 5501 > setup.log 2>&1 <<'SQL' || { tail -3 setup.log; exit 1; }
CREATE EXTENSION table_sum;
CREATE TYPE mood AS ENUM ('sad', 'ok');
ALTER TYPE mood ADD VALUE 'fine' BEFORE 'ok';
CREATE TYPE pair AS (a int, b text, m mood);
CREATE TYPE textrange AS RANGE (subtype = text);
CREATE TABLE kinds (id int PRIMARY KEY, gone text, price numeric, name text, f8 float8, f4 float4, doc jsonb, mood mood, moods mood[],
  pair pair, pairs pair[], words textrange, manywords textmultirange, ints int[], at timestamptz, span interval, bits varbit,
  place point, area polygon, ts tsvector, path jsonpath, addr inet, rel regclass, type regtype, twice numeric GENERATED ALWAYS AS (price * 2) STORED);
INSERT INTO kinds SELECT i, 'gone', (i - 500) * 1.10, CASE WHEN i % 10 = 0 THEN '' WHEN i % 10 > 1 THEN 'näme ' || i END,
  CASE i % 5 WHEN 0 THEN 'inf'::float8 - 'inf' WHEN 1 THEN '-0' ELSE i / 3.0 END, i / 7.0, jsonb_build_object('k' || i, i * 1.50, 'a', ARRAY[NULL, i]),
  (ARRAY['sad', 'fine', 'ok'])[i % 3 + 1]::mood, ARRAY['ok', NULL, 'fine']::mood[], ROW(i, 'x', 'ok')::pair, ARRAY[ROW(i, NULL, 'sad')::pair],
  textrange('a', 'b' || i), textmultirange(textrange('a', 'b'), textrange('c', NULL)), ARRAY[i, NULL, 3], '2026-01-01'::timestamptz + i * interval '1 hour',
  i * interval '1 day 2 s', B'101', point(i / 3.0, i), '((0,0),(1,1.1),(2,0))', to_tsvector('simple', 'some words ' || i), '$.a[*] ? (@ > 1.50)', '10.0.0.1',
  'kinds', 'mood' FROM generate_series(1, 1000) i;
UPDATE kinds SET ints[2] = 2 WHERE id % 2 = 0;
ALTER TABLE kinds DROP gone;
ALTER TABLE kinds ADD added text DEFAULT 'filled in';
CREATE TABLE notes (id int, a text, b text);
INSERT INTO notes SELECT i, 'needle' || i, CASE WHEN i % 10 = 0 THEN '' ELSE repeat(md5(i::text), i % 200) END FROM generate_series(1, 2000) i;
CREATE TABLE parts (id int, body text) PARTITION BY HASH (id);
CREATE TABLE part0 PARTITION OF parts FOR VALUES WITH (MODULUS 2, REMAINDER 0);
CREATE TABLE part1 (body text, id int);
ALTER TABLE parts ATTACH PARTITION part1 FOR VALUES WITH (MODULUS 2, REMAINDER 1);
INSERT INTO parts SELECT i, 'body ' || i FROM generate_series(1, 1000) i;
CREATE UNLOGGED TABLE scratch AS SELECT 1 AS a;
SQL
before=$(sums 5501)
[ "$(echo "$before" | grep -cE '\|[0-9a-f]{32}$')" = 5 ] || { echo "NOT OK: no sums: $before"; exit 1; }

q 5501 -c 'VACUUM FULL'
equal "after VACUUM FULL" "$before" "$(sums 5501)"
equal "with the rows in another order" "$(q 5501 -c 'SELECT row_sum(t) FROM notes t')" "$(q 5501 -c 'SELECT row_sum(t) FROM (SELECT * FROM notes ORDER BY random()) t')"

init "$new" copy 5502
start "$new" copy
"$new/pg_dump" -p 5501 postgres > dump.sql && q 5502 -c 'CREATE DATABASE restored' -c 'CREATE DATABASE logical' && q 5502 -d restored -f dump.sql > restore.log 2>&1 || { tail -3 restore.log; failed=1; }
equal "after pg_dump and restore" "$before" "$(sums 5502 restored)"

"$old/pg_basebackup" -p 5501 -D standby -R -c fast --no-sync && echo 'port = 5503' >> standby/postgresql.conf
start "$old" standby
lsn=$(q 5501 -c 'SELECT pg_current_wal_lsn()')
for i in $(seq 60); do [ "$(q 5503 -c "SELECT pg_last_wal_replay_lsn() >= '$lsn'")" = t ] && break; sleep 0.5; done
equal "on a physical standby" "$before" "$(sums 5503)"
stop "$old" standby

q 5501 -c 'CREATE PUBLICATION everything FOR ALL TABLES' -c 'ALTER TABLE notes REPLICA IDENTITY FULL'
"$new/pg_dump" -s --no-publications -p 5501 postgres | q 5502 -d logical > logical.log 2>&1 || { tail -3 logical.log; failed=1; }
q 5502 -d logical -c "CREATE SUBSCRIPTION everything CONNECTION 'host=$work port=5501 user=postgres dbname=postgres' PUBLICATION everything" 2> /dev/null
q 5501 -c "UPDATE kinds SET name = 'changed', mood = 'sad' WHERE id < 50" -c 'DELETE FROM notes WHERE id > 1990' -c "INSERT INTO parts VALUES (0, 'late')"
now=$(sums 5501)
for i in $(seq 60); do there=$(sums 5502 logical); [ "$now" = "$there" ] && break; sleep 0.5; done
equal "after a logical copy with changes" "$now" "$there"
other "from before these changes" "$before" "$now"
q 5502 -d logical -c 'DROP SUBSCRIPTION everything' 2> /dev/null
q 5501 -c 'DROP PUBLICATION everything'

parallel=$(q 5501 -c "LOAD 'auto_explain'" -c 'SET auto_explain.log_min_duration = 0' -c 'SET auto_explain.log_nested_statements = on' -c 'SET auto_explain.log_analyze = on' \
  -c 'SET parallel_setup_cost = 0' -c 'SET parallel_tuple_cost = 0' -c 'SET min_parallel_table_scan_size = 0' -c 'SET client_min_messages = log' -c 'SELECT * FROM table_sums()' 2>&1)
equal "with parallel workers ($(echo "$parallel" | grep -c 'Workers Launched: [1-9]') scans had some)" "$now" "$(echo "$parallel" | grep -E '^public[.][a-z0-9]*[|]')"
echo "$parallel" | grep -q 'Workers Launched: [1-9]' || { echo "NOT OK: no parallel scan"; failed=1; }

if [ "$(q 5502 -c 'SHOW server_version_num')" -ge 180000 ]; then
  q 5502 -d restored -c "CREATE TABLE v (a int, d int GENERATED ALWAYS AS (a * 2) VIRTUAL, b text)" -c 'CREATE TABLE w (a int, b text)' -c "INSERT INTO v VALUES (1, DEFAULT, 'x')" -c "INSERT INTO w VALUES (1, 'x')"
  equal "without the virtual generated column" "$(q 5502 -d restored -c 'SELECT row_sum(v) FROM v')" "$(q 5502 -d restored -c 'SELECT row_sum(w) FROM w')"
fi

# A table that is truncated after the snapshot must not count as empty.
q 5501 -c 'CREATE TABLE short AS SELECT 1 AS a'
late=$(q 5501 2>&1 <<SQL
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT count(*) FROM notes;
\! "$new/psql" -Xq -p 5501 -c 'TRUNCATE short'
SELECT * FROM table_sums();
SQL
)
case $late in *'was truncated or rewritten'*) echo "ok: refuses a table that was truncated after the snapshot" ;; *) echo "NOT OK: $late"; failed=1 ;; esac
q 5501 -c 'DROP TABLE short'

change() { other "$1" "$now" "$(q 5501 -c BEGIN -c "$2" -c 'SELECT * FROM table_sums()' -c ROLLBACK)"; }
change "with one row missing" 'DELETE FROM notes WHERE id = 77'
change "with one row twice" 'INSERT INTO notes SELECT * FROM notes WHERE id = 77'
change "with NULL instead of an empty text" "UPDATE notes SET b = NULL WHERE id = 10 AND b = ''"
change "with two columns swapped in one row" 'UPDATE notes SET a = b, b = a WHERE id = 77'
change "with one partition row changed" "UPDATE parts SET body = 'x' WHERE id = 5"
equal "after taking the changes back" "$now" "$(sums 5501)"

q 5501 -c CHECKPOINT
file=a/$(q 5501 -c "SELECT pg_relation_filepath('notes')")
stop "$old" a
init "$new" upgraded 5504
if "$new/pg_upgrade" -b "$old" -B "$new" -d a -D upgraded -U postgres -s "$work" > upgrade.log 2>&1; then
  start "$new" upgraded
  equal "after pg_upgrade" "$now" "$(sums 5504)"
  stop "$new" upgraded
else tail -5 upgrade.log; echo "NOT OK: pg_upgrade failed"; failed=1; fi

# One bit in one row, in the file, with a checksum that fits again.
place=$(grep -abo 'needle1234' "$file" | tail -1 | cut -d: -f1)
"$old/pg_checksums" -D a --disable > checksums.log 2>&1
printf 'needld' | dd of="$file" bs=1 seek="$place" conv=notrunc status=none
"$old/pg_checksums" -D a --enable >> checksums.log 2>&1 || tail -3 checksums.log
start "$old" a
after=$(sums 5501)
case $after in
  *ERROR*) echo "ok: the server refuses the changed page: $(echo "$after" | grep -m1 ERROR | cut -c1-120)" ;;
  *) other "after one changed bit in the file" "$now" "$after"
     equal "in all other tables" "$(echo "$now" | grep -v notes)" "$(echo "$after" | grep -v notes)" ;;
esac

# Some encodings have two codes for one character. Both look the same in UTF-8, and a change from one to the other still has to be seen.
for x in EUC_JP:8fa2f1:ade2 EUC_TW:8ea1a1f0:a1f0 EUC_JIS_2004:abe5:abe4abe0; do
  IFS=: read -r e one two <<< "$x"
  q 5501 -c "CREATE DATABASE \"$e\" TEMPLATE template0 ENCODING '$e' LOCALE 'C'"
  q 5501 -d "$e" -c "CREATE EXTENSION table_sum"
  text() { q 5501 -d "$e" -c "SELECT $1 FROM (SELECT convert_from('\\x$2', '$e') AS x) t" 2>&1; }
  equal "in UTF-8: two codes of $e" "$(text "convert_to(x, 'UTF8')" $one)" "$(text "convert_to(x, 'UTF8')" $two)"
  other "between these two codes of $e" "$(text 'row_sum(x)' $one)" "$(text 'row_sum(x)' $two)"
done
stop "$old" a
[ $failed = 0 ] && echo "all as it should be: $("$old/postgres" --version) to $("$new/postgres" --version)"
exit $failed
