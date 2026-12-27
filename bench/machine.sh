#!/bin/bash
# Sets up a machine with Ubuntu 24.04 or Debian 12 and runs the speed tests on it. Everything goes to /bench, the results to
# /bench/results. Usage, as root, with a copy of this repository that is not in /root or /home:
#   machine.sh prepare [DISK]   installs and builds everything, 5 minutes. Formats DISK for the first lane. It has to be empty.
#   machine.sh data             downloads the 100 million rows of ClickBench, 100 GB on the disk
#   machine.sh transactions     PostgreSQL, IngotSQL and Vitess in turns, 3 hours
#   machine.sh connections      single rows again, with huge pages for PostgreSQL and IngotSQL, 1 hour
#   machine.sh analytics        ClickHouse and DuckDB, then PostgreSQL and IngotSQL at the same moment, 4 hours, needs data
#   machine.sh cost             what the integrity map costs, in memory and on a disk, and what later patches changed, 15 minutes
# TRY=1 uses little data and ends after a few minutes. It shows that everything works and says nothing about speed.
#
# Every database gets 16 CPUs, which are 8 cores of one processor with both their threads, and 32 GB. That takes a machine
# with two processors and 64 GB for each. In transactions the clients run on the other processor. In analytics two databases
# run at the same moment, each in a lane of its own: lane 0 is the first processor with DISK, lane 1 is the second processor
# with the disk of the system. ClickHouse and DuckDB run in both lanes, so the result shows how much the lanes differ.
set -u
here=$(cd "$(dirname "$0")" && pwd)
B=/bench P=/bench/programs R=/bench/results I=/bench/programs/postgresql/inst
export LC_ALL=C.UTF-8 DEBIAN_FRONTEND=noninteractive
if [ -n "${TRY:-}" ]; then
  memory=3 parts=1 cores=4
  pools="--rounds 1 --rows 10000 --connections 64,1000 --rows-warm-up 1 --rows-seconds 2"
  sizes="--rounds 1 --warehouses 2 --threads 16 --load-threads 8 --warm-up 5 --seconds 10 --rows 100000 --connections 16,1000 --rows-warm-up 1 --rows-seconds 3"
  cost="--scale 2 --rounds 2 --seconds 1 --writes 4000"
else
  memory=32 parts=100 cores=8
  pools="--rounds 3 --rows 1000000 --connections 256,10000 --rows-warm-up 5 --rows-seconds 10"
  sizes="--rounds 3 --warehouses 200 --threads 128 --warm-up 300 --seconds 300 --rows 10000000 --connections 16,256,10000 --rows-warm-up 10 --rows-seconds 20"
  cost="--rounds 20"
fi

say() { echo "$(date -u +%T) $*" | tee -a $R/log.txt; }

together() { # runs functions at the same time and fails when one of them fails
  local f bad=0
  declare -A job
  for f in "$@"; do ( set -e; $f ) > $R/setup-$f.txt 2>&1 & job[$f]=$!; done
  for f in "$@"; do wait ${job[$f]} && say "$f is ready" || { say "$f FAILED"; tail -n 5 $R/setup-$f.txt; bad=1; }; done
  return $bad
}

get() { # FOLDER SHA256 URL [options of tar]
  mkdir -p $P/$1
  curl -fsSL --retry 9 --retry-all-errors --speed-limit 1000000 --speed-time 15 -o $P/$1.file "$3"      # some connections stay slow: a new one is faster
  echo "$2  $P/$1.file" | sha256sum -c -
  tar -xf $P/$1.file -C $P/$1 "${@:4}"
  rm $P/$1.file
}
github=https://github.com
postgresql() { JOBS=$(($(nproc) / 2)) sh "$here/../build.sh" $P/postgresql; [ -x $I/pg19/bin/postgres ] && [ -x $I/ours/bin/postgres ]; }
vitess() { get vitess 3cfb05639ce8f5b5ea7e9a30e38dbbfc397effdf6fc147bf192d8b010cf9d132 $github/vitessio/vitess/releases/download/v24.0.6/vitess-24.0.6-6e338ad.tar.gz --strip-components=1; }
mysql() { get mysql 88a70ec3dd9b55a79c0767b352022de95ff9b6ba7db439b6a7577544b4dce160 https://cdn.mysql.com/Downloads/MySQL-8.4/mysql-8.4.13.1-linux-glibc2.28-x86_64-minimal.tar.xz --strip-components=1; }
etcd() { get etcd cf8af880c5a01ee5363cefa14a3e0cb7e5308dcf4ed17a6973099c9a7aee5a9a $github/etcd-io/etcd/releases/download/v3.6.7/etcd-v3.6.7-linux-amd64.tar.gz --strip-components=1; }
go_tpc() { get go-tpc 0ebcd9b8a7f43b4f8d142d4c42e987a37fe388435ba6edd05d534f785fc6db12 $github/pingcap/go-tpc/releases/download/latest-24ca1715f9c15f6f8e5d383b7baa9600f58e2ec5/go-tpc_latest_linux_amd64.tar.gz; }
duckdb() { get duckdb b676268be4d39e4e41a904442c9796c9914e645cc085c7505f048f2c992b5eca $github/duckdb/duckdb/releases/download/v2.0.1/duckdb-cli-linux-amd64.tar.gz; }
clickhouse() {
  local from=$github/ClickHouse/ClickHouse/releases/download/v26.12.8.12-stable
  get clickhouse fe5c631a70554f9e346682d7dcce07f6ada985a9a441a0a7a24a0f67ceb9a715 $from/clickhouse-common-static-26.12.8.12-amd64.tgz --strip-components=1
  get clickhouse-server ce39d8fdcacfb42351c964eaea0974d92e8593159b431eab8a6d0eb7969e954e $from/clickhouse-server-26.12.8.12-amd64.tgz --strip-components=1
}
checkout() { # FOLDER REPOSITORY COMMIT
  local slow="-c http.lowSpeedLimit=1000000 -c http.lowSpeedTime=15" try
  git init -q $P/$1
  for try in 1 2 3 4 5 6; do      # a slow connection is given up here too, except the last one
    [ $try = 6 ] && slow=
    git -C $P/$1 $slow fetch -q --depth 1 $github/$2 $3 && break
  done
  git -C $P/$1 checkout -q $3
}
clickbench() { checkout clickbench ClickHouse/ClickBench 7db0cb30bc69443c9bdc0577dafaf53ab2f9537b; }
sysbench() { # release 1.0.20 gives up when 10,000 connections are not open after 30 s
  checkout sysbench-source akopytov/sysbench 3ceba0b1e115f8c50d1d045a4574d8ed643bd497
  cd $P/sysbench-source
  export PATH=$I/pg19/bin:$P/mysql/bin:$PATH
  ./autogen.sh
  ./configure --prefix=$P/sysbench --with-mysql --with-mysql-includes=$P/mysql/include --with-mysql-libs=$P/mysql/lib \
    --with-pgsql --with-pgsql-includes=$I/pg19/include --with-pgsql-libs=$I/pg19/lib
  make -s -j$(($(nproc) / 2))
  make -s install
  mkdir -p $P/sysbench/lib
  cp -L $I/pg19/lib/libpq.so.5 $P/mysql/lib/libmysqlclient.so.24 $P/mysql/lib/private/lib{ssl,crypto}.so.3 $P/sysbench/lib/
  LD_LIBRARY_PATH=$P/sysbench/lib $P/sysbench/bin/sysbench --version
}

settings() { # again before every test, because whoever used the machine before may still be tidying up
  sysctl -q -w kernel.numa_balancing=0 net.core.somaxconn=16384
  for f in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do [ -e "$f" ] && echo performance > "$f"; done
  return 0
}

prepare() {
  case $here/ in /root/*|/home/*) echo "The tests run as nobody and cannot read $here. Put the repository somewhere else, for example in /opt."; exit 1;; esac
  if [ -n "${1:-}" ]; then
    [ "$(lsblk -nro NAME "$1" | wc -l)" = 1 ] && [ -z "$(lsblk -nro MOUNTPOINT "$1")$(wipefs -n "$1")" ] || { echo "$1 is not empty"; exit 1; }
    mkfs.ext4 -q -E lazy_itable_init=0,lazy_journal_init=0 "$1"
    mkdir -p $B/0
    mount "$1" $B/0 || exit 1
  fi
  mkdir -p $B/0 $B/1 $P $R
  say "machine.sh prepare ${TRY:+with little data}"
  systemctl stop apt-daily.timer apt-daily-upgrade.timer unattended-upgrades.service 2> /dev/null
  { apt-get -q -o DPkg::Lock::Timeout=300 update && apt-get -qy -o DPkg::Lock::Timeout=300 install build-essential bison flex perl pkg-config \
      libicu-dev libssl-dev liblz4-dev libzstd-dev libxml2-dev libreadline-dev zlib1g-dev autoconf automake libtool libaio-dev libnuma1 libncurses6 \
      git curl ca-certificates bzip2 xz-utils pigz patch python3 procps; } > $R/setup-packages.txt 2>&1 || { tail -n 5 $R/setup-packages.txt; exit 1; }
  # Ubuntu 24.04 has given this library another name, and MySQL asks for the old one.
  local aio=/usr/lib/x86_64-linux-gnu/libaio.so.1
  [ -e $aio ] || ln -s ${aio}t64 $aio
  swapoff -a
  settings
  say "packages are installed"
  together postgresql vitess mysql etcd go_tpc clickhouse duckdb clickbench && together sysbench || exit 1
  { echo "$(. /etc/os-release; echo "$PRETTY_NAME"), Linux $(uname -r), $(gcc --version | head -n 1)"
    lscpu | grep -E '^(Model name|CPU\(s\)|Socket|Core|Thread|CPU max|L3|NUMA node)'
    grep MemTotal /proc/meminfo
    lsblk -dno NAME,MODEL,SIZE
    for n in 0 1; do echo "lane $n: CPUs $(cpus $n $cores), $(findmnt -no SOURCE,FSTYPE,OPTIONS -T $B/$n)"; done
    echo "governor: $(cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor 2> /dev/null | sort | uniq -c)"
    echo "huge pages: $(cat /sys/kernel/mm/transparent_hugepage/enabled)"
    sysctl kernel.numa_balancing kernel.nmi_watchdog net.core.somaxconn vm.dirty_ratio vm.dirty_background_ratio vm.swappiness
    echo "kernel work may run on: $(cat /sys/devices/virtual/workqueue/cpumask)"; } > $R/machine.txt
  say "everything is ready"
}

cpus() { # NODE CORES: the CPUs of so many cores of a processor, with both threads
  lscpu -p=CPU,CORE,NODE | awk -F, -v node="$1" -v most="$2" '!/^#/ && $3 == node { if (!($2 in seen)) seen[$2] = n++ < most; if (seen[$2]) print $1 }' | paste -sd,
}

data() {
  mkdir -p $B/0/hits
  local from=https://datasets.clickhouse.com/hits_compatible n
  if [ $parts = 1 ]; then curl -fsS $from/hits.tsv.gz | pigz -dc 2> /dev/null | head -n 1000000 > $B/0/hits/hits.tsv
  else
    local all=$(curl -fsSI $from/hits.tsv.gz | tr -d '\r' | awk 'tolower($1) == "content-length:" { print $2 }') step
    step=$((all / 8 + 1))
    for n in 0 1 2 3 4 5 6 7; do
      curl -fsS --retry 5 --retry-all-errors -r $((n * step))-$(((n + 1) * step - 1)) -o $B/0/hits/gz.$n $from/hits.tsv.gz &
    done
    wait
    [ "$(cat $B/0/hits/gz.? | wc -c)" = "$all" ] || { say "hits.tsv.gz is not complete"; exit 1; }
    cat $B/0/hits/gz.? | pigz -dc > $B/0/hits/hits.tsv && rm $B/0/hits/gz.?
  fi &
  curl -fsS --retry 5 --retry-all-errors -Z --parallel-max 16 -o "$B/0/hits/hits_#1.parquet" "$from/athena_partitioned/hits_[0-$((parts - 1))].parquet" || exit 1
  wait
  [ $parts = 1 ] || [ "$(stat -c %s $B/0/hits/hits.tsv)" = 74807831229 ] || { say "hits.tsv is not complete"; exit 1; }
  chmod -R a+rX $B/0/hits
  say "the rows are here: $(ls $B/0/hits | wc -l) files, $(du -sh $B/0/hits | cut -f1)"
}

keep() { # FROM TO COMMAND...: runs the command and copies its result every half minute, so that a machine that is gone takes little with it
  local from=$1 to=$2 copies result; shift 2
  while sleep 30; do cp "$from" "$to" 2> /dev/null; done &
  copies=$!
  "$@"; result=$?
  { kill $copies; wait $copies; } 2> /dev/null
  cp "$from" "$to"
  return $result
}

server_test() { # NAME [options]: databases in turns on the first processor, clients on the second one
  local name=$1; shift
  CPUS=$(nproc) MEMORY=$((memory * 2)) LIMIT=14400 TASKS=30000 keep $B/0/$name/one_server.json $R/$name.json sh "$here/damage/sandbox.sh" "$here/transactions/one_server.py" $B/0/$name \
    --mysql $P/mysql --etcd $P/etcd/etcd --go-tpc $P/go-tpc/go-tpc --sysbench $P/sysbench/bin/sysbench --lua $P/sysbench/share/sysbench \
    --libraries $P/sysbench/lib --server-cpus "$(cpus 0 $cores)" --client-cpus "$(cpus 1 999)" --memory $memory "$@" > $R/$name.txt 2>&1
  say "$name: exit $?"
}

best() { # FILE TEST OPTION: the setting with the highest speed over all numbers of connections. A setting that failed once is out.
  python3 -I - "$@" <<'E'
import json, statistics, sys
file, test, option = sys.argv[1:]
def speed(e):
    runs = [x for x in e["runs"] if x["test"] == test]
    if any(x.get("failed") or not x.get("per_s") for x in runs):
        return 0
    return statistics.geometric_mean(statistics.median(x["per_s"] for x in runs if x["connections"] == n) for n in {x["connections"] for x in runs})
engines = json.load(open(file))["engines"]
print(engines[max(engines, key=lambda n: speed(engines[n]))]["options"][option])
E
}

transactions() { # first the pools that suit Vitess best on this machine, then everybody
  local read=queryserver-config-pool-size write=queryserver-config-transaction-cap o=() n
  for n in 64:600 128:1200 256:2400; do
    o+=(--engine pool${n%:*}=vitess:$P/vitess/bin --option pool${n%:*}:$read=${n%:*} --option pool${n%:*}:$write=${n#*:})
  done
  server_test pools "${o[@]}" --tests rows $pools
  o=(--option vitess:$read=$(best $R/pools.json read $read) --option vitess:$write=$(best $R/pools.json write $write))
  say "Vitess runs with ${o[1]} and ${o[3]}"
  server_test transactions --engine postgresql=postgresql:$I/pg19/bin --engine ours=postgresql:$I/ours/bin --engine vitess=vitess:$P/vitess/bin "${o[@]}" $sizes
}

connections() { # PostgreSQL's documentation advises huge pages for a large shared memory. Without them each of 10,000 processes has page tables of its own
  local pages=/sys/devices/system/node/node0/hugepages/hugepages-2048kB/nr_hugepages most=${sizes#*--connections }
  most=${most%% *}
  echo $((memory * 128 + ${most##*,} / 16 + 35)) > $pages      # a quarter of the memory for shared_buffers, and what the most connections need next to it
  say "$(cat $pages) huge pages"
  server_test connections --engine postgresql=postgresql:$I/pg19/bin --engine ours=postgresql:$I/ours/bin --engine vitess=vitess:$P/vitess/bin \
    --option vitess:queryserver-config-pool-size=256 --option vitess:queryserver-config-transaction-cap=600 --tests rows --huge-pages $(cat $pages) $sizes
  echo 0 > $pages
}

ask() { # LANE NAME=KIND:PROGRAM
  local lane=$1 name=${2%%=*}
  mkdir -p $R/analytics-$name
  CORES=$(cpus $lane $cores) NODE=$lane CPUS=$(nproc) MEMORY=$memory LIMIT=14400 keep $B/$lane/$name/clickbench.json $R/analytics-$name/clickbench.json sh "$here/damage/sandbox.sh" "$here/analytics/clickbench.py" $B/$lane/$name \
    --bench $P/clickbench --data $B/0/hits --parts $parts --cpus $((cores * 2)) --memory $memory --clickhouse-config $P/clickhouse-server/etc/clickhouse-server \
    --engine "$2" > $R/analytics-$name.txt 2>&1
  say "analytics, lane $lane, $name: exit $?, $(tail -n 1 $R/analytics-$name.txt)"
  cp $B/$lane/$name/answers.json $R/analytics-$name/
}

analytics() {
  local c=clickhouse:$P/clickhouse/usr/bin/clickhouse d=duckdb:$P/duckdb/duckdb
  (ask 0 clickhouse=$c; ask 0 duckdb=$d; ask 0 postgresql=postgresql:$I/pg19/bin) &       # the long ones last: a turn on a rented machine can end
  (ask 1 clickhouse_lane1=$c; ask 1 duckdb_lane1=$d; ask 1 ours=postgresql:$I/ours/bin) &
  wait
  python3 -I "$here/analytics/clickbench.py" --compare $R/analytics.json $R/analytics-{clickhouse,clickhouse_lane1,duckdb,duckdb_lane1,postgresql,ours} | tee $R/analytics.txt
}

version() { # NAME COMMIT: an earlier version of ours
  checkout ingotsql-$1 blackshrub/ingotsql $2
  JOBS=$(($(nproc) / 4)) sh $P/ingotsql-$1/build.sh $P/$1 $P/postgresql/postgresql-19.0.tar.bz2
  [ -x $P/$1/inst/ours/bin/postgres ]
}
four_patches() { version four 6ec6dd8d9af1f6f0810f96dc3827ef8d6b9e650b; }      # reads the map from its files
six_patches() { version six b88a008d26323f6793003077d33a793ac3104d69; }       # a session that needs a new WAL file makes it

compare() { # LANE NAME [options]
  local lane=$1 name=$2 data=/mnt; shift 2
  [[ $name == *disk ]] && data=$B/$lane/$name/data
  mkdir -p $B/$lane/$name
  CORES=$(cpus $lane 99) NODE=$lane CPUS=$(nproc) MEMORY=$((memory * 3 / 2)) LIMIT=1800 sh "$here/damage/sandbox.sh" "$here/damage/overhead.py" $B/$lane/$name --data $data \
    --ours $I/ours/bin --client $I/pg19/bin "$@" $cost > $R/$name.txt 2>&1
  say "$name: exit $?"
  cp $B/$lane/$name/overhead.json $R/$name.json
}

cost() { # at the same moment on the first processor PostgreSQL and ours without and with the map, on the second one earlier versions of ours
  together four_patches six_patches || return 1
  local where
  for where in memory disk; do
    compare 0 cost-$where --vanilla $I/pg19/bin &
    compare 1 cost-earlier-$where --earlier four=$P/four/inst/ours/bin --earlier six=$P/six/inst/ours/bin &
    wait
  done
}

what=${1:-}
case $what in prepare|data|transactions|connections|analytics|cost) shift; mkdir -p $R; [ $what = prepare ] || settings; $what "$@";; *) sed -n '2,11p' "$0"; exit 1;; esac
