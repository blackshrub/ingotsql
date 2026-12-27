#!/bin/sh
# Builds PostgreSQL 19.0 twice, unmodified and with patches/, into WORKDIR/inst/{pg19,ours}, with the extension table_sum.
# Usage: build.sh WORKDIR [postgresql-19.0.tar.bz2]
# With LIKE=/usr/lib/postgresql/19/bin/pg_config it builds only the patched one, with the options of that PostgreSQL. Do this
# before you move the data of a server that came as a package, so that nothing that it uses is missing here.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
work=$1
tarball=${2:-$work/postgresql-19.0.tar.bz2}
sha=a89fd70efbad6a08c7dbed8d4872e3af30170d9e5ca9dc7906523be95b4e692d
options="--with-openssl --with-icu --with-lz4 --with-zstd --with-libxml" trees="pg19 ours"
if [ -n "${LIKE:-}" ]; then
  options=$("$LIKE" --configure | grep -oE "'(--with-|--enable-|LLVM_CONFIG=|CLANG=|PYTHON=)[^']*'" | grep -vE "extra-version|tap-tests|dtrace|thread-safety" | tr '\n' ' ')
  trees=ours
fi
mkdir -p "$work"
[ -f "$tarball" ] || curl -fsSLo "$tarball" https://ftp.postgresql.org/pub/source/v19.0/postgresql-19.0.tar.bz2
echo "$sha  $tarball" | sha256sum -c -
one() {
  mkdir -p "$work/src/$1" "$work/build/$1"
  tar -xf "$tarball" --strip-components=1 -C "$work/src/$1"
  [ "$1" = pg19 ] || cat "$here"/patches/*.patch | patch -s -p1 -d "$work/src/$1"
  cd "$work/build/$1"
  eval '"$work/src/$1/configure"' -q '--prefix="$work/inst/$1"' "$options" CFLAGS=-O2
  make -s -j"${JOBS:-8}" world-bin
  make -s install-world-bin
  cp -R "$here/extension/table_sum" "$work/build/$1/"
  make -s -C "$work/build/$1/table_sum" PG_CONFIG="$work/inst/$1/bin/pg_config" install
  [ "$1" = pg19 ] || cp "$here/switch/ingotsql-switch" "$work/inst/$1/bin/"
}
for tree in $trees; do
  (one $tree > "$work/$tree.log" 2>&1 && "$work/inst/$tree/bin/postgres" --version || { echo "$tree failed"; tail -5 "$work/$tree.log"; }) &
done
wait
