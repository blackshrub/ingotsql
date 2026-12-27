#!/usr/bin/python3
"""Does fdatasync() of a file save the new name of that file?

Needs root. Makes an ext4 file system in WORKDIR, gives a synced file a new name, writes over its beginning like a
database writes WAL, and syncs the file with fdatasync() or fsync(), or the directory too. Then it takes what the disk
holds at that moment, as a power cut would leave it, mounts that and looks for the name. Usage: ext4name.py WORKDIR
"""
import os, shutil, subprocess, sys
from pathlib import Path


def run(*a):
    subprocess.run(a, check=True, capture_output=True, text=True)


def name_after_the_cut(work, how):
    disk, copy, at, seen = work / "disk", work / "copy", work / "at", work / "seen"
    for d in (at, seen):
        d.mkdir(parents=True, exist_ok=True)
    with open(disk, "wb") as f:
        f.truncate(200 << 20)
    run("mkfs.ext4", "-q", "-F", disk)
    run("mount", "-o", "loop", disk, at)
    try:
        directory = os.open(at, os.O_RDONLY)
        file = os.open(at / "old name", os.O_RDWR | os.O_CREAT)
        os.write(file, bytes(16 << 20))
        os.fsync(file)
        os.fsync(directory)
        os.rename(at / "old name", at / "new name")
        if how == "fdatasync() and the directory":
            os.fsync(directory)
        os.pwrite(file, b"a confirmed commit", 0)
        (os.fsync if how == "fsync()" else os.fdatasync)(file)
        shutil.copyfile(disk, copy)
        os.close(file)
        os.close(directory)
    finally:
        run("umount", at)
    run("mount", "-o", "loop", copy, seen)
    try:
        return [p.name for p in seen.iterdir() if p.name != "lost+found"]
    finally:
        run("umount", seen)


if __name__ == "__main__":
    print(f"Linux {os.uname().release.split('-')[0]}, ext4. After the power cut the file has:")
    for how in ("fdatasync()", "fsync()", "fdatasync() and the directory"):
        print(f"  synced with {how}: the {name_after_the_cut(Path(sys.argv[1]), how)[0]}")
