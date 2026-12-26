#!/bin/sh
# Builds PostgreSQL 19.0 twice, unmodified and with patches/, into WORKDIR/inst/{pg19,ours}.
# Usage: build.sh WORKDIR [postgresql-19.0.tar.bz2]
set -eu
here=$(cd "$(dirname "$0")" && pwd)
work=$1
tarball=${2:-$work/postgresql-19.0.tar.bz2}
sha=a89fd70efbad6a08c7dbed8d4872e3af30170d9e5ca9dc7906523be95b4e692d
mkdir -p "$work"
[ -f "$tarball" ] || curl -fsSLo "$tarball" https://ftp.postgresql.org/pub/source/v19.0/postgresql-19.0.tar.bz2
echo "$sha  $tarball" | sha256sum -c -
one() {
  mkdir -p "$work/src/$1" "$work/build/$1"
  tar -xf "$tarball" --strip-components=1 -C "$work/src/$1"
  [ "$1" = pg19 ] || cat "$here"/patches/*.patch | patch -s -p1 -d "$work/src/$1"
  cd "$work/build/$1"
  "$work/src/$1/configure" -q --prefix="$work/inst/$1" --with-openssl --with-icu --with-zstd --with-libxml CFLAGS=-O2
  make -s -j"${JOBS:-8}" world-bin
  make -s install-world-bin
}
for tree in pg19 ours; do
  (one $tree > "$work/$tree.log" 2>&1 && "$work/inst/$tree/bin/postgres" --version || { echo "$tree failed"; tail -5 "$work/$tree.log"; }) &
done
wait
