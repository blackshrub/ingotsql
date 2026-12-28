#!/bin/bash
# Is a second server from ingotsql-clone whole after a power failure? XFS stops at once and forgets everything that it has not written yet (xfs_io shutdown). Then it
# is mounted again, as after a start of the machine. Four clients write to the source all the time. The power fails
#   1. between the first start of the second server and the flush: it must not start, and it has to say why
#   2. right after the tool has ended, three times: it has to start, its sums have to agree, and pg_amcheck has to find nothing
#   3. the same twice after a copy of the tool without the flush. One of them has to be wrong. Otherwise this test does not see what a power failure takes away
# It makes a file system in WORKDIR/disk.img, a sparse file of 20 GB, and KILLS EVERY PROCESS OF USER, so it refuses when there is one at the beginning.
# Run it as root on a machine that you can throw away. It needs xfsprogs, and USER has to be able to read WORKDIR and BINDIR.
# Usage: power.sh WORKDIR BINDIR [USER]     without USER it is postgres
set -u
here=$(cd "$(dirname "$0")/../.." && pwd); W=$1; I=$2; U=${3:-postgres}; D=$W/disk; export LC_ALL=C; bad=0; lost=0; p=5461; FROM="host=$D/s port=5460 user=postgres"
ok() { echo "ok     $*"; }
no() { echo "NOT OK $*"; bad=$((bad + 1)); }
stop() { echo "$*" >&2; exit 2; }
as() { su "$U" -s /bin/sh -c "export PATH=$I:\$PATH; cd /; $1" < /dev/null; }
up() { as "pg_ctl -D $D/$1 -l $D/$1.log -w -t 60 start" > /dev/null 2>&1; }
sums() { as "psql -XAtq -h $D/s -p $1 -U postgres -d bench -c \"SELECT (SELECT sum(abalance) FROM pgbench_accounts), (SELECT sum(bbalance) FROM pgbench_branches), (SELECT sum(tbalance) FROM pgbench_tellers), (SELECT sum(delta) FROM pgbench_history), (SELECT count(*) FROM pgbench_history)\"" 2>&1 | tail -n 1 | cut -c1-200; }
same() { [ "$(echo "$1" | tr '|' '\n' | head -n 4 | sort -u | wc -l)" = 1 ] && [ "$(echo "$1" | tr -cd '|' | wc -c)" = 4 ]; }
load() { as "pgbench -n -c 4 -T 300 -h $D/s -p 5460 -U postgres bench" > /dev/null 2>&1 & sleep 3; }
power() {
  xfs_io -x -c shutdown "$D"; pkill -9 -u "$U"; sleep 2
  umount "$D" || { sleep 5; umount "$D"; } || stop "cannot unmount $D"
  mount -o loop "$W/disk.img" "$D" || stop "cannot mount $D again"
}

[ "$(id -u)" = 0 ] || stop "This needs root."
id "$U" > /dev/null || exit 2
! pgrep -u "$U" > /dev/null || stop "$U has processes on this machine, and this test would kill them. Stop them, or make a user for the test and name it."
[ ! -e "$W/disk.img" ] || stop "$W/disk.img is there already. Use another WORKDIR."
mkdir -p "$D" && truncate -s 20G "$W/disk.img" && mkfs.xfs -q "$W/disk.img" && mount -o loop "$W/disk.img" "$D" && mkdir "$D/s" && chown -R "$U:" "$D" || exit 2
sed 's/^        flush(x)$/        pass/' "$here/clone/ingotsql-clone" > "$W/without"; cp "$here/clone/ingotsql-clone" "$W/ingotsql-clone"; chmod 755 "$W/without" "$W/ingotsql-clone"
! cmp -s "$W/ingotsql-clone" "$W/without" || stop "The tool has changed, so the copy without the flush is the same."
as "initdb -D $D/src -U postgres -A trust" > /dev/null || exit 2
printf "port = 5460\nlisten_addresses = ''\nunix_socket_directories = '%s'\nmax_wal_size = 4GB\n" "$D/s" >> "$D/src/postgresql.conf"
up src || stop "The source does not start: $(tail -n 2 "$D/src.log")"
as "createdb -h $D/s -p 5460 -U postgres bench"; as "pgbench -i -q -s 10 -h $D/s -p 5460 -U postgres bench" > /dev/null 2>&1; echo "       $("$I/postgres" --version), $(uname -r), the sums of the source: $(sums 5460)"
sync -f "$D"      # a source that has run for a while has its settings on the disk

load; as "$W/ingotsql-clone '$FROM' $D/m --port 5461" > "$W/m.txt" 2>&1 &
for _ in $(seq 6000); do grep -qs 'system is shut down' "$D/m/server.log" && break; sleep 0.01; done; power
[ -s "$D/m/postmaster.pid" ] || rm -f "$D/m/postmaster.pid"      # the failure can leave it empty, and pg_ctl then asks to remove it
if up m; then no "before the flush: it starts"
elif grep -q 'NOT COMPLETE, delete this directory' "$D/m.log"; then ok "before the flush: it does not start and says: $(grep -m 1 'NOT COMPLETE' "$D/m.log" | cut -c1-230)"
else no "before the flush: it does not start, but not because of us: $(tail -n 2 "$D/m.log" | cut -c1-230)"; fi
printf "port = 5461\nlisten_addresses = ''\nunix_socket_directories = '%s'\n" "$D/s" > "$D/m/postgresql.conf"      # what the refusal saves you from
if up m; then x=$(sums 5461); same "$x" && y=agree || y="do not agree"; echo "       with other settings it starts, and the sums $y: $x"; else echo "       with other settings it does not start either: $(tail -n 1 "$D/m.log" | cut -c1-230)"; fi
as "pg_ctl -D $D/m -m immediate stop" > /dev/null 2>&1

for n in a1 a2 a3 w1 w2; do
  case $n in a*) T=ingotsql-clone;; *) T=without;; esac; p=$((p + 1)); up src || no "the source does not start"; load
  as "$W/$T '$FROM' $D/$n --port $p" > "$W/$n.txt" 2>&1; code=$?; power
  if up $n; then x=$(sums $p); same "$x" && y=agree || y="do not agree"
    as "pg_amcheck -h $D/s -p $p -U postgres -d bench --install-missing --heapallindexed --parent-check" > "$W/$n.am" 2>&1; c=$?
    text="it starts, the sums $y: $x, pg_amcheck ends with $c $(head -n 1 "$W/$n.am" | cut -c1-160)"
  else y=none c=1 text="it does not start: $(tail -n 2 "$D/$n.log" | cut -c1-230)"; fi
  as "pg_ctl -D $D/$n -m immediate stop" > /dev/null 2>&1
  case "$T $code $y $c" in
    "ingotsql-clone 0 agree 0") ok "right after the tool: $text";;
    "without 0 agree 0") echo "       without the flush: $text";;
    "without 0 "*) lost=$((lost + 1)); echo "       without the flush: $text";;
    *) no "$T ended with $code: $text $(tail -n 2 "$W/$n.txt" | cut -c1-230)";;
  esac
done
if [ $lost -gt 0 ]; then ok "without the flush $lost of 2 are wrong, so this test sees what a power failure takes away"; else no "without the flush both are right, so this test proves nothing"; fi
up src; x=$(sums 5460); if same "$x"; then ok "the source after 6 power failures: $x"; else no "the source after 6 power failures: $x"; fi
as "pg_ctl -D $D/src -m fast stop" > /dev/null 2>&1; umount "$D"; echo "$bad not ok"; [ $bad = 0 ]
