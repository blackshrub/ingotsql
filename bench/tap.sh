#!/bin/sh
# Runs PostgreSQL's own tests for recovery, replication, backup and upgrade on a build directory that was configured with
# --enable-tap-tests, as nobody and without network. PERL5LIB has to contain IPC::Run.
# Usage: PERL5LIB=... [SLICE=NAME.slice] tap.sh BUILDDIR SHORT_TMPDIR [directories with tests]
# PG_TEST_INITDB_EXTRA_OPTS="-c crash_recovery_margin=0" tests our build without the margin. JOBS=12 runs more tests of
# one directory at the same time.
set -u
build=$1
tmp=$2
shift 2
[ $# -gt 0 ] || set -- src/test/recovery src/test/subscription src/bin/pg_upgrade src/bin/pg_rewind src/bin/pg_basebackup \
  src/bin/pg_combinebackup src/bin/pg_verifybackup src/bin/pg_checksums src/bin/pg_amcheck src/bin/pg_ctl \
  src/bin/pg_resetwal src/bin/initdb src/bin/pg_walsummary src/bin/scripts src/bin/pg_waldump src/bin/pg_controldata \
  src/bin/pg_dump contrib/amcheck contrib/bloom contrib/pg_visibility contrib/pg_prewarm src/test/authentication \
  src/test/modules/test_aio src/test/modules/test_misc src/test/modules/test_slru src/test/modules/commit_ts \
  src/test/modules/brin src/test/modules/test_wait_lsn src/test/modules/test_shmem src/test/modules/test_custom_rmgrs \
  src/test/modules/test_pg_dump src/test/modules/test_autovacuum src/test/modules/test_extensions \
  src/test/modules/nbtree src/test/modules/gin src/test/modules/index src/test/modules/injection_points
grep -q '^enable_tap_tests.*yes' "$build/src/Makefile.global" || { echo "$build was not configured with --enable-tap-tests, so nothing would run"; exit 1; }
sandbox() {
  systemd-run --quiet --pipe --wait --collect ${SLICE:+"--slice=$SLICE"} -p User=nobody -p Group=nogroup -p PrivateNetwork=yes \
    -p NoNewPrivileges=yes -p PrivateTmp=yes -p ProtectSystem=strict -p ProtectHome=yes -p ReadWritePaths="$build $tmp" \
    -p CPUQuota=1400% -p CPUWeight=20 -p IOWeight=20 -p MemoryMax=20G -p RuntimeMaxSec=1500 -p WorkingDirectory="$build" \
    -E TMPDIR="$tmp" -E LC_ALL=C -E HOME="$tmp" -E PERL5LIB="$PERL5LIB" -E PG_TEST_INITDB_EXTRA_OPTS="${PG_TEST_INITDB_EXTRA_OPTS:-}" -E JOBS="${JOBS:-4}" "$@"
}
{ sandbox make -s temp-install && sandbox make -s -j8 -C contrib install DESTDIR="$build/tmp_install" &&
  sandbox make -s -C src/test/modules install DESTDIR="$build/tmp_install"; } > "$tmp/install.log" 2>&1 || { tail -5 "$tmp/install.log"; exit 1; }
printf '%s\n' "$@" | sandbox xargs -P 8 -I{} sh -c 'n=$(echo {} | tr / _); make -s -k -C {} check NO_TEMP_INSTALL=1 PROVE_FLAGS="-j$JOBS --timer" > "$TMPDIR/$n.log" 2>&1
    echo "{}: exit $?, $(grep -E "^(Files=|Result:|# All )" "$TMPDIR/$n.log" | tr "\n" " ")"; grep -E "Failed test |not ok" "$TMPDIR/$n.log" | head -50'
