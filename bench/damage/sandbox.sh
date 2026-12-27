#!/bin/sh
# Runs one of the test scripts as nobody, without network and without /srv, /root or /home, behind every live service
# on the machine. Usage: [CPUS=8] [LIMIT=150] [MEMORY=12] [WRITE=250M] [TASKS=2000] [SLICE=NAME.slice] [CORES=0-7,16-23] [NODE=0]
#   sandbox.sh SCRIPT WORKDIR [arguments of the script]
# WRITE caps how many bytes per second go to the disk of WORKDIR. Without it a large load can delay the commits of other
# databases on the machine by seconds.
# SLICE puts the test into that slice, for example one with CPUWeight=idle, so that everything else on the machine goes first.
# CORES keeps the test on these CPUs and NODE on the memory of this processor.
# /mnt is an empty memory disk that only the script sees. It is gone when the script ends, and so is the shared memory of
# servers that the script killed. Without that a few thousand kills use up all segments that the machine allows.
set -eu
script=$(realpath "$1")
work=$2
shift 2
mkdir -p "$work"
chown nobody:nogroup "$work"
exec systemd-run --quiet --pipe --wait --collect --unit="ingotsql-test-$$" ${SLICE:+"--slice=$SLICE"} \
  -p User=nobody -p Group=nogroup -p PrivateNetwork=yes -p NoNewPrivileges=yes \
  -p ProtectSystem=strict -p ProtectHome=yes -p InaccessiblePaths=-/srv -p ReadWritePaths="$work" \
  -p CPUQuota="${CPUS:-8}00%" -p CPUWeight=20 -p IOWeight=20 -p MemoryMax="${MEMORY:-12}G" -p TemporaryFileSystem="/mnt:size=16G,mode=1777 /dev/shm:mode=1777" -p PrivateIPC=yes -p TasksMax="${TASKS:-2000}" -p Delegate=yes \
  ${CORES:+"-pAllowedCPUs=$CORES"} ${NODE:+"-pAllowedMemoryNodes=$NODE"} \
  ${WRITE:+"-pIOWriteBandwidthMax=$work $WRITE"} -p LimitSTACK=67092480 -p RuntimeMaxSec="${LIMIT:-150}" \
  /usr/bin/python3 -I "$script" --work "$work" "$@"
