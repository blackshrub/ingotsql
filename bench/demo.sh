#!/bin/sh
# Loses one write of a database, once with unmodified PostgreSQL 19.0 and once with IngotSQL, and asks for the balance.
# Usage: sh demo.sh WORKDIR, as a normal user, after build.sh WORKDIR. It takes less than a minute.
# Both go through the same steps with the same settings, and IngotSQL also gets its extension. Everything is in a new
# folder in WORKDIR, which is removed at the end. The servers open no network port.
set -eu
export LC_ALL=C PGUSER=postgres PGDATABASE=postgres
fail() { echo "$*" >&2; exit 1; }
[ $# = 1 ] || fail "Usage: sh demo.sh WORKDIR, the folder that you gave to build.sh."
[ "$(id -u)" != 0 ] || fail "PostgreSQL does not start as root, so run this as a normal user who can write to $1."
work=$(cd "$1" && pwd)
demo=$work/demo.$$
for name in pg19 ours; do [ -x "$work/inst/$name/bin/postgres" ] || fail "inst/$name is missing. Run build.sh first."; done
case $demo in *[!A-Za-z0-9/._-]*) fail "The path of WORKDIR can only have letters, digits and / . _ - in it." ;; esac

cleanup() {
  trap '' INT TERM HUP
  for pid in "$demo"/*/*/postmaster.pid; do
    [ ! -f "$pid" ] || "$bin/pg_ctl" stop -s -m immediate -D "${pid%/*}" || true
  done 2> /dev/null
  rm -rf "$demo"
}
trap '' INT TERM HUP
mkdir -m 700 "$demo"
trap cleanup EXIT
trap 'sleep 1; exit 130' INT TERM HUP    # a server that is just starting needs a moment to write its postmaster.pid

start() { "$bin/pg_ctl" start -s -D "$dir/$1" -o "-p $2" -l "$dir/$1.log" || fail "$(tail -5 "$dir/$1.log")"; }
stop() { "$bin/pg_ctl" stop -s -D "$dir/$1"; }
ask() { "$bin/psql" -XAtq -p "$1" -c "$2"; }
balance() { ask "$1" "SELECT balance FROM account WHERE id = 1" 2>&1 || true; }
settle() {    # all pages are written to the disk, and the standby has everything too
  ask 5432 "CHECKPOINT"
  lsn=$(ask 5432 "SELECT pg_current_wal_lsn()") seconds=0
  until [ "$(ask 5433 "SELECT pg_last_wal_replay_lsn() >= '$lsn'")" = t ]; do
    [ $((seconds += 1)) -le 60 ] || fail "The standby has not followed for a minute."
    sleep 1
  done
}

try() {
  bin=$work/inst/$1/bin dir=$demo/$1
  export PGHOST="$dir"
  "$bin/initdb" --data-checksums -A trust -U postgres -D "$dir/primary" > "$demo/initdb.log"
  printf '%s\n' "listen_addresses = ''" "unix_socket_directories = '$dir'" >> "$dir/primary/postgresql.conf"
  [ "$1" = pg19 ] || printf '%s\n' "shared_preload_libraries = 'pg_selfheal'" \
    "pg_selfheal.source = 'host=$dir,$dir port=5432,5433 user=postgres dbname=postgres'" >> "$dir/primary/postgresql.conf"
  start primary 5432
  [ "$1" = pg19 ] || ask 5432 "CREATE EXTENSION pg_selfheal"
  ask 5432 "CREATE TABLE account (id int PRIMARY KEY, balance int)"
  ask 5432 "INSERT INTO account SELECT n, n * 100 FROM generate_series(1, 100) n"
  "$bin/pg_basebackup" -p 5432 -R -c fast -D "$dir/standby"
  start standby 5433
  settle
  page=$dir/primary/$(ask 5432 "SELECT pg_relation_filepath('account')")    # the table has one page: this file
  cp "$page" "$dir/old-page"
  ask 5432 "UPDATE account SET balance = balance + 900 WHERE id = 1"
  settle
  [ "$(balance 5432) $(balance 5433)" = "1000 1000" ] || fail "The payment has not arrived on both servers."

  stop primary
  cp "$dir/old-page" "$page"    # a disk that loses a write leaves the same page behind
  "$bin/pg_checksums" --check -D "$dir/primary" | sed -n "s/^Bad checksums: */Bad checksums: /p" > "$dir/checksums"
  start primary 5432
  printf '  %-16s %5s\n' "$2" "$(balance 5432)"
  # The query has marked the row as committed. With checksums on, that sends the whole page to the standby, also an old one.
  settle
  balance 5433 > "$dir/standby-says"
  stop standby; stop primary; start primary 5432
  balance 5432 > "$dir/disk-says"
  stop primary
  grep -E "(page|block) " "$dir/primary.log" | sed "s/^.*LOG:  //" > "$dir/log-says" || true
}
both() { printf '  %-16s %5s\n' "PostgreSQL 19.0" "$(cat "$demo/pg19/$1")" IngotSQL "$(cat "$demo/ours/$1")"; }

printf '%s\n' "Account 1 has a balance of 100, and we pay in 900. The disk says that it wrote" \
  "the new page, but it still has the old one. Both servers have data checksums" \
  "on and a standby with the new balance." "" "The server is asked for the balance:"
try pg19 "PostgreSQL 19.0"
try ours IngotSQL
printf '\nWhat the log of PostgreSQL says about the page: %s\n' "$(grep . "$demo/pg19/log-says" || echo nothing)"
printf 'What the log of IngotSQL says about the page:\n%s\n' "$(sed 's/^/  /' "$demo/ours/log-says")"
printf '\nThe standby is asked. It had 1000 before we asked the server:\n'
both standby-says
printf '\nThe standby is off, and the server reads the page from its disk again:\n'
both disk-says
printf '%s\n' "" "We copied the page before the payment and put it back while the server was off." \
  "PostgreSQL's checksum was right all the time, because the old page has its own." \
  "pg_checksums read PostgreSQL's files with the old page in them. $(cat "$demo/pg19/checksums")"
