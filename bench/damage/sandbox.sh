#!/bin/sh
# Runs one of the test scripts as nobody, without network and without /srv, /root or /home, behind every live service
# on the machine. Usage: [CPUS=8] [LIMIT=150] [MEMORY=12] sandbox.sh SCRIPT WORKDIR [arguments of the script]
# /mnt is an empty memory disk that only the script sees. It is gone when the script ends.
set -eu
script=$(realpath "$1")
work=$2
shift 2
mkdir -p "$work"
chown nobody:nogroup "$work"
exec systemd-run --quiet --pipe --wait --collect --unit="ingotsql-test-$$" \
  -p User=nobody -p Group=nogroup -p PrivateNetwork=yes -p NoNewPrivileges=yes \
  -p ProtectSystem=strict -p ProtectHome=yes -p InaccessiblePaths=/srv -p ReadWritePaths="$work" \
  -p CPUQuota="${CPUS:-8}00%" -p CPUWeight=20 -p IOWeight=20 -p MemoryMax="${MEMORY:-12}G" -p TemporaryFileSystem=/mnt:size=16G,mode=1777 -p TasksMax=2000 \
  -p LimitSTACK=67092480 -p RuntimeMaxSec="${LIMIT:-150}" \
  /usr/bin/python3 -I "$script" --work "$work" "$@"
