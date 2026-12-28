#!/bin/bash
# Moves the PostgreSQL packages that people really run to our build and back, on an empty Ubuntu 24.04 with the internet, as root:
#   1. PostgreSQL 19 from apt.postgresql.org: join, compare, take-over, follow, and the same way back, with switch/ingotsql-switch
#   2. PostgreSQL 16 as it comes with Ubuntu 24.04: join, compare, take-over, the way back and finish, while clients write
#   3. the same PostgreSQL 16: pg_upgrade
# The data have what only a package brings: values compressed with lz4, functions in Perl and Python, an ICU collation, uuid-ossp and xml2.
# It installs packages and changes servers, so use a machine that you can throw away. Usage: package.sh WORKDIR
set -u
here=$(cd "$(dirname "$0")/../.." && pwd); W=$1; export LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive; mkdir -p "$W"; bad=0; begin=$SECONDS
P=/usr/lib/postgresql/19/bin; O=/opt/ingotsql-build/inst/ours/bin; T=$here/switch/ingotsql-switch; NEW=/var/lib/postgresql/ingotsql
step() { # NAME, TEXT THAT HAS TO COME, COMMAND...
  local n=$1 want=$2 t=$SECONDS out code; shift 2; out=$("$@" 2>&1); code=$?; printf '%s\n' "$out" > "$W/${n//[ \/]/-}.txt"
  if [ $code = 0 ] && grep -qF -- "$want" <<< "$out"; then echo "ok     $n ($((SECONDS - t)) s): $(tail -n 1 <<< "$out" | cut -c1-200)"; else echo "NOT OK $n, exit $code: $(tail -n 5 <<< "$out")"; bad=$((bad + 1)); fi
}
as() { (cd /tmp && runuser -u postgres -- "$@"); }
sql() { as psql -XAtq -v ON_ERROR_STOP=1 -h /var/run/postgresql -p "$1" -d "${3:-postgres}" -c "$2"; }

packages() {
  apt-get -qq update && apt-get -qq install -y postgresql-16 postgresql-server-dev-16 postgresql-plperl-16 postgresql-common ca-certificates curl make gcc &&
  /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y -s && apt-get -qq install -y postgresql-19 postgresql-server-dev-19 postgresql-plperl-19 postgresql-plpython3-19 && apt-get -qq build-dep -y postgresql-19
  { pg_lsclusters -h | grep -q '^19' || pg_createcluster 19 main --start; }      # the package makes none when there is one of another version
  pg_lsclusters
}
step "install the packages" "19  main" packages
step "build ours with the same options" "PostgreSQL" env LIKE=$P/pg_config JOBS="$(nproc)" sh "$here/build.sh" /opt/ingotsql-build
for c in $P/pg_config $O/pg_config /usr/lib/postgresql/16/bin/pg_config; do step "table_sum for $c" "" make -s -C "$here/extension/table_sum" PG_CONFIG=$c clean install; done
port=$(pg_lsclusters -h | awk '$1 == 19 {print $3}'); port16=$(pg_lsclusters -h | awk '$1 == 16 {print $3}'); echo "       package 19 on port $port, package 16 on port $port16: $(sql "$port" 'SELECT version()'), $(sql "$port" 'SHOW default_toast_compression')"

DATA="CREATE EXTENSION plperl; CREATE EXTENSION \"uuid-ossp\"; CREATE EXTENSION xml2; CREATE EXTENSION pg_trgm;
CREATE FUNCTION shout(text) RETURNS text LANGUAGE plperl IMMUTABLE AS 'return uc(\$_[0])';
CREATE TABLE document (id uuid PRIMARY KEY DEFAULT uuid_generate_v4(), title text COLLATE \"de-x-icu\", body text, meta xml);
INSERT INTO document (title, body, meta) SELECT 'Straße ' || g, repeat(md5(g::text), 400), ('<a>' || g || '</a>')::xml FROM generate_series(1, 20000) g;
CREATE INDEX ON document (title); CREATE INDEX ON document (shout(title)); CREATE INDEX ON document USING gin (title gin_trgm_ops)"
CHECK="SELECT count(*), sum(length(body)), count(DISTINCT pg_column_compression(body)), max(pg_column_compression(body)), min(shout(title)), sum((xpath_number(meta::text, '/a'))::bigint) FROM document"
sql "$port" "$DATA; CREATE EXTENSION plpython3u; CREATE FUNCTION twice(int) RETURNS int LANGUAGE plpython3u AS 'return 2 * args[0]'; CREATE EXTENSION table_sum" || { echo "FAIL: no test data in 19"; exit 1; }
as $P/pgbench -q -i -s 20 -h /var/run/postgresql -p "$port" postgres > /dev/null 2>&1; before=$(sql "$port" "$CHECK"); echo "       $before"; [ -n "$before" ] || exit 1
work() { as $P/pgbench -n -c 4 -T 4 -h /var/run/postgresql -p "$1" postgres 2>&1 | grep -E "actually processed|failed"; }
same() { [ "$(sql "$1" "$CHECK")" = "$before" ] && [ "$(sql "$1" 'SELECT twice(21)')" = 42 ] && echo "same answers, $(sql "$1" 'SELECT count(*) FROM pgbench_history') rows in the history"; }
switch() { as "$T" --bin "$@"; }
answered() { # stops or starts the server when the tool asks for it
  local todo=$1 log=$W/answered.log asks="now, the way you always do" pid code; shift; : > "$log"; switch "$@" > "$log" 2>&1 & pid=$!
  until grep -q "$asks" "$log" || ! kill -0 $pid 2> /dev/null; do sleep 0.1; done
  ! grep -q "$asks" "$log" || $todo; wait $pid; code=$?; cat "$log"; return $code
}
OLD="host=/var/run/postgresql port=$port" OURS="host=/var/run/postgresql port=5439"; stop_ours() { as $O/pg_ctl stop -w -s -D $NEW; }; start_ours() { as $O/pg_ctl start -w -s -D $NEW -l $NEW/startup.log; }
speaks() { sql "$1" "SELECT 1 / 0" 2>&1 | grep FEHLER; }
german() { # both servers write their messages in German from here on, so the tool must not depend on English ones
  apt-get -qq install -y locales > /dev/null && locale-gen de_DE.UTF-8 > /dev/null && systemctl restart postgresql@19-main && sql "$port" "ALTER SYSTEM SET lc_messages = 'de_DE.UTF-8'" &&
  systemctl restart postgresql@19-main && speaks "$port"
}
step "the package speaks German" "FEHLER:  Division durch Null" german
step "transactions on the package" "failed transactions: 0 " work "$port"
step "ours joins" "Adding every page of the copy to the integrity map" switch $O join "$OLD" $NEW --port 5439
( work "$port" > "$W/meanwhile.txt" ) & sleep 1
step "numbers while it works" "Equal: " switch $O compare "$OLD" "$OURS"; wait
step "ours takes over" "it has everything that the old one had" answered "systemctl stop postgresql@19-main" $O take-over $NEW
step "same answers on ours" "same answers" same 5439
step "ours speaks German" "FEHLER:  Division durch Null" speaks 5439
step "transactions on ours" "failed transactions: 0 " work 5439
step "the package follows" "That is your way back" answered "systemctl start postgresql@19-main" $P follow /var/lib/postgresql/19/main "$OURS"
step "numbers, ours works" "Equal: " switch $O compare "$OURS" "$OLD"
step "the package takes over again" "it has everything that the old one had" answered stop_ours $P take-over /var/lib/postgresql/19/main
step "same answers on the package" "same answers" same "$port"
step "transactions on the package again" "failed transactions: 0 " work "$port"
step "ours follows" "That is your way back" answered start_ours $O follow $NEW "$OLD"
step "numbers, the package works" "Equal: " switch $O compare "$OLD" "$OURS"

sql "$port16" "$DATA" && old16=$(sql "$port16" "$CHECK") && [ -n "$old16" ] || { echo "FAIL: no test data in 16"; exit 1; }; echo "       package 16: $old16"

FROM16=/var/lib/postgresql/from16 OLD16="host=/var/run/postgresql port=$port16" HERE16="host=/var/run/postgresql port=5441"
logical() { sql "$port16" "ALTER SYSTEM SET wal_level = logical" && systemctl restart postgresql@16-main && sql "$port16" "CREATE EXTENSION table_sum; ALTER TABLE pgbench_history REPLICA IDENTITY FULL; SHOW wal_level"; }
CONTENT=${CHECK/ count(DISTINCT pg_column_compression(body)), max(pg_column_compression(body)),/}      # the new server compresses the rows its own way
rows16=$(sql "$port16" "$CONTENT"); same16() { [ -n "$rows16" ] && [ "$(sql "$1" "$CONTENT")" = "$rows16" ] && echo "same answers, $(sql "$1" 'SELECT count(*) FROM pgbench_history') rows in the history"; }
refuses() { ! sql "$1" "INSERT INTO pgbench_history (tid, bid, aid, delta, mtime) VALUES (1, 1, 1, 0, now())" 2>&1; }
as $P/pgbench -q -i -s 20 -h /var/run/postgresql -p "$port16" postgres > /dev/null 2>&1
refused16() { ! switch $O join "$OLD16" $FROM16 --port 5441; }
step "16 without wal_level = logical is refused" "wal_level" refused16
step "16 gets ready" "logical" logical
step "ours joins 16" "is read-only until take-over" switch $O join "$OLD16" $FROM16 --port 5441
( work "$port16" > "$W/meanwhile16.txt" ) & sleep 1
step "numbers while 16 works" "Equal: " switch $O compare "$OLD16" "$HERE16"; wait
step "ours takes over from 16" "That is your way back" switch $O take-over "$HERE16"
step "same answers on ours, from 16" "same answers" same16 5441
step "16 refuses a write" "read-only transaction" refuses "$port16"
( work 5441 > "$W/meanwhile16-ours.txt" ) & sleep 1
step "numbers while ours works and 16 follows" "Equal: " switch $O compare "$HERE16" "$OLD16"; wait
step "16 takes over again" "That is your way back" switch $O take-over "$OLD16"
step "same answers on 16" "same answers" same16 "$port16"
step "ours refuses a write" "read-only transaction" refuses 5441
step "transactions on 16 again" "failed transactions: 0 " work "$port16"
step "numbers, 16 works" "Equal: " switch $O compare "$OLD16" "$HERE16"
step "finish" "Both servers are on their own now" switch $O finish "$OLD16"
step "nothing is left on 16" "0 0 0" sql "$port16" "SELECT (SELECT count(*) FROM pg_publication) || ' ' || (SELECT count(*) FROM pg_subscription) || ' ' || (SELECT count(*) FROM pg_replication_slots)"

upgrade() {
  systemctl stop postgresql@16-main; as $O/initdb -D /var/lib/postgresql/upgraded --no-data-checksums -U postgres > /dev/null &&
  as $O/pg_upgrade -b /usr/lib/postgresql/16/bin -B $O -d /etc/postgresql/16/main -D /var/lib/postgresql/upgraded -j 4 "$@" &&
  as $O/pg_checksums --enable -D /var/lib/postgresql/upgraded && as $O/pg_checksums --map -D /var/lib/postgresql/upgraded && as $O/pg_ctl start -w -s -D /var/lib/postgresql/upgraded -o "-p 5440 -k /var/run/postgresql" -l /var/lib/postgresql/upgraded/startup.log
}
step "upgrade from the package of Ubuntu" "Upgrade Complete" upgrade --copy
step "same answers after the upgrade" "yes" bash -c "[ \"$(sql 5440 "$CHECK")\" = '$old16' ] && [ $(sql 5440 "SHOW data_checksums") = on ] && echo yes, with checksums: '$(sql 5440 'SELECT version()')'"
grep -hiE "invalid page|integrity map|could not repair|PANIC|signal" $NEW/startup.log $FROM16/*.log /var/lib/postgresql/upgraded/startup.log | grep -v "starting a new integrity map" | head -5
echo "$([ $bad = 0 ] && echo PASS || echo "FAIL ($bad)") after $((SECONDS - begin)) s"; exit $bad
