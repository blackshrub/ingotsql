#!/bin/sh
# Runs PostgreSQL's own core, isolation and contrib tests on a build directory, as nobody and without network.
# Usage: [SLICE=NAME.slice] regress.sh BUILDDIR SHORT_TMPDIR
set -u
build=$1
tmp=$2
run() {
  systemd-run --quiet --pipe --wait --collect ${SLICE:+"--slice=$SLICE"} -p User=nobody -p Group=nogroup -p PrivateNetwork=yes \
    -p NoNewPrivileges=yes -p ProtectSystem=strict -p ProtectHome=yes -p ReadWritePaths="$build $tmp" \
    -p CPUQuota=800% -p CPUWeight=20 -p IOWeight=20 -p MemoryMax=16G -p RuntimeMaxSec=600 \
    -p WorkingDirectory="$build" -E TMPDIR="$tmp" -E LC_ALL=C -E HOME="$tmp" "$@"
}
suite() {
  name=$1
  shift
  if run make -s -k "$@" > "$tmp/$name.log" 2>&1; then result=pass; else result=FAIL; fi
  echo "$name: $result, $(grep -cE '^ok ' "$tmp/$name.log") tests ok, $(grep -cE '^not ok ' "$tmp/$name.log") not ok"
  grep -hE '^not ok ' "$tmp/$name.log" | head -20
}
run make -s temp-install > "$tmp/install.log" 2>&1 &&
  run make -s -j8 -C contrib install DESTDIR="$build/tmp_install" >> "$tmp/install.log" 2>&1 || { tail -5 "$tmp/install.log"; exit 1; }
suite core -C src/test/regress check NO_TEMP_INSTALL=1 &
suite isolation -C src/test/isolation check NO_TEMP_INSTALL=1 &
suite contrib -j6 -C contrib check NO_TEMP_INSTALL=1 &
wait
