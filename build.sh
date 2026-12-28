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
[ -f "$tarball" ] || { echo "Downloading PostgreSQL 19.0 ..."; curl -fsSLo "$tarball" https://ftp.postgresql.org/pub/source/v19.0/postgresql-19.0.tar.bz2; }
echo "$sha  $tarball" | sha256sum -c -
one() {      # "set -e" does not work in here, because the caller looks at the result. So every step says it with &&
  mkdir -p "$work/src/$1" "$work/build/$1" &&
  tar -xf "$tarball" --strip-components=1 -C "$work/src/$1" &&
  { [ "$1" = pg19 ] || cat "$here"/patches/*.patch | patch -s -p1 -d "$work/src/$1"; } &&
  cd "$work/build/$1" &&
  eval '"$work/src/$1/configure"' -q '--prefix="$work/inst/$1"' "$options" CFLAGS=-O2 &&
  make -s -j"${JOBS:-8}" world-bin &&
  make -s install-world-bin &&
  cp -R "$here/extension/table_sum" "$work/build/$1/" &&
  make -s -C "$work/build/$1/table_sum" PG_CONFIG="$work/inst/$1/bin/pg_config" install &&
  { [ "$1" = pg19 ] || cp "$here/switch/ingotsql-switch" "$here/clone/ingotsql-clone" "$work/inst/$1/bin/"; } &&
  "$work/inst/$1/bin/postgres" --version >&3
}
exec 3>&1
echo "Building. The logs are in $work"
running=
for tree in $trees; do
  { one $tree > "$work/$tree.log" 2>&1 || { printf '%s failed. From %s:\n%s\n' "$tree" "$work/$tree.log" "$(grep -m 4 -A 2 "error:" "$work/$tree.log" || tail -n 5 "$work/$tree.log")" >&2; exit 1; }; } &
  running="$running $!"
done
failed=0
for each in $running; do wait "$each" || failed=1; done
[ $failed = 0 ] || echo "What it needs: https://github.com/blackshrub/ingotsql#break-it-yourself" >&2
exit $failed
