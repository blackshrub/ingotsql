# The files that IngotSQL adds to a data folder

For people who want to read or check them without this server, in any language. PostgreSQL describes its own files in its manual, in the chapter [Database Physical Storage](https://www.postgresql.org/docs/19/storage.html). [`read_map.py`](../bench/damage/read_map.py) follows this page and compares every page of a stopped server with the map.

| File | What it is |
| --- | --- |
| `pg_integrity/` | The integrity map: for every page 8 bytes that tell which version of it was written last |
| `global/pg_control` | PostgreSQL's file, with 184 bytes of ours behind its data |
| `pg_replslot/<slot>/state.1`, `state.2` | Older versions of the file `state` beside them |

An unmodified PostgreSQL 19 does not look at the first and the last. In `pg_control` it writes zeroes over our bytes. WAL has the format of PostgreSQL, but there are [more records of one kind](#more-records-in-wal) in it.

Numbers are in the byte order of the machine that wrote the folder, which is little-endian on x86-64 and ARM. "Bytes 4 to 7" counts from 0 and includes both ends. `xor`, `<<` and `>>` work on bits, `div` is a division without the rest, and `mod` is the rest.

## Our bytes in `pg_control`

The file has 8,192 bytes. The first 312 belong to PostgreSQL. These of them are needed here:

| Offset | Bytes | Field |
| --- | --- | --- |
| 8 | 4 | version of the file, 1905. With another number the offsets on this page may be wrong |
| 16 | 4 | state. 1: shut down, 2: a standby that was shut down. With any other number the server runs or has crashed |
| 224 | 4 | bytes in a page, 8,192 |
| 228 | 4 | pages in a segment, 131,072 |
| 268 | 4 | 1 if pages have checksums |

Ours follow at once:

| Offset | Bytes | Field |
| --- | --- | --- |
| 312 | 4 | version of our layout, `0x494E4732` |
| 316 | 4 | CRC-32C of bytes 320 to 495 |
| 320 | 8 | id of the integrity map, a random number. 0 if there is no map |
| 328 | 16 | the run of the operating system in which the last recovery ended (`/proc/sys/kernel/random/boot_id`) |
| 344 | 4 | timeline of the checkpoints that follow |
| 348 | 2 | how many checkpoints are listed, up to 8 |
| 350 | 2 | which of them recovery starts from after a power failure, counted from 0 |
| 352 | 8 × 8 | where recovery starts reading WAL for each of these checkpoints, oldest first |
| 416 | 8 × 8 | where the record of each checkpoint is in WAL |
| 480 | 8 | a place in WAL. If WAL ends before it, a part of WAL is missing |
| 488 | 8 | inode number of `pg_control`. In a copy of the folder it is another one |

If the version or the CRC is wrong, all of it counts as zeroes. There is no id then, and no entry of the map counts.

CRC-32C: start with `c = 0xFFFFFFFF`. For each byte set `c = c xor byte`, then do this eight times: if `c` is odd, `c = (c >> 1) xor 0x82F63B78`, otherwise `c = c >> 1`. At the end flip all 32 bits of `c`.

## The integrity map

### Which pages it covers
A table, an index or a sequence is a relation. It has up to four files, called forks:

| Fork | Number | End of the name | In the map |
| --- | --- | --- | --- |
| main | 0 | none | yes |
| free space map | 1 | `_fsm` | no |
| visibility map | 2 | `_vm` | yes |
| init | 3 | `_init` | yes |

Temporary relations are not in the map. Their names start with `t`. A relation that has an init fork is unlogged. Of such a relation only the init fork counts: after a crash the server copies it over the main fork and leaves the map as it is. Entries of its other forks can exist and have to be ignored.

Files with other names, such as `pg_filenode.map`, and all other folders are not in the map.

### From a page to its entry
The path of a data file gives three numbers:

| Path | Tablespace | Database |
| --- | --- | --- |
| `base/<database>/<relation>` | 1663 | from the path |
| `global/<relation>` | 1664 | 0 |
| `pg_tblspc/<tablespace>/PG_19_<number>/<database>/<relation>` | from the path | from the path |

`<relation>` is the number of the file. `pg_relation_filepath()` shows it for a table. Behind it come the end of the fork and, from the second gigabyte on, `.1`, `.2` and so on: the segment. The first file is segment 0. The number of a block, which is the place of a page, runs through all segments: `block = segment * 131072 + place of the page in its file`.

The map is always inside the data folder, also for a tablespace elsewhere: `pg_integrity/<tablespace>/<database>/`. An entry has 8 bytes.

**The first blocks**, which are 64 of the main fork and 32 each of the visibility map and the init fork, are in a file that 1,024 relations share. Its name is `small.<n>` with `n = relation div 1024`. A relation has 1,024 bytes there:

| Offset | Bytes | Entries |
| --- | --- | --- |
| `(relation mod 1024) * 1024` | 512 | main fork, blocks 0 to 63 |
| the same + 512 | 256 | visibility map, blocks 0 to 31 |
| the same + 768 | 256 | init fork, blocks 0 to 31 |

**All other blocks** are in a file with the same name as the data file, for example `16384_vm` or `16384.1`. The entry of a block is at `(block mod 131072) * 8`. In the file of segment 0 the places of the first blocks stay empty.

Files of the map can have holes. A file that is missing and a place behind the end of a file count as zeroes.

### What is in an entry
It is one number of 64 bits. The upper 32 bits are the fingerprint of the page, the lower 32 bits are the check of the entry. On a little-endian machine the check comes first. All steps below use numbers of 64 bits and drop what does not fit.

`mix(x)`, the last step of MurmurHash3:

1. `x = x xor (x >> 33)`, then `x = x * 0xFF51AFD7ED558CCD`
2. `x = x xor (x >> 33)`, then `x = x * 0xC4CEB9FE1A85EC53`
3. `x = x xor (x >> 33)`

`join(a, b) = a xor (b + 0x49A0F4DD15E5A8E3 + (a << 54) + (a >> 7))`

**The fingerprint of a page:**

1. If bytes 14 and 15 of the page are zero, nobody has filled the page yet. Its fingerprint is 0.
2. Bytes 0 to 3 are the upper half and bytes 4 to 7 the lower half of the LSN, the place in WAL of the last change. Each half is a number of its own.
3. Bytes 8 and 9 are the checksum of the page.
4. The fingerprint is `mix(LSN xor (checksum << 48)) >> 32`. If that is 0, it is 1.

**The check of an entry:**

1. `h = join(id of the map, (fork << 32) + relation)`
2. `h = join(h, (fingerprint << 32) + block)`
3. The check is the lower half of `mix(h)`.

Tablespace and database are not part of it, so that the map of a database can be copied.

### What an entry says
- **Eight zero bytes:** nothing is known about the page. This is so for a page that was not written since the map got its id, and for a page of zeroes that was added to a file and not filled yet.
- **The check is wrong:** nothing is known either. The entry was made under another id, or the map is damaged.
- **The check is right:** the page must have this fingerprint. A page with another one, or an empty page, is not what was written last.
- **The check is right, but the data file ends before this block:** the file has lost its end. The server removes entries before it shortens a file.

The fingerprint reads bytes 0 to 9 of the page, and bytes 14 and 15. All other bytes are left out of it. The checksum covers them, so a full test computes that too.

### The checksum of a page
This is PostgreSQL's own. It covers all 8,192 bytes, with zeroes in place of bytes 8 and 9. A page whose bytes 14 and 15 are zero has none, and then every other byte has to be zero too.

1. Read the page as 64 rows of 32 numbers with 4 bytes each. Add two rows of zeroes at the end.
2. Start 32 sums, one for each column, with the numbers below.
3. For each row, and in it for each column: `t = sum xor number`, then `sum = (t * 16777619) xor (t >> 17)`, and keep the lower 32 bits.
4. Join the 32 sums and the number of the block with `xor`.
5. The checksum is the result `mod 65535`, plus 1.

```
0x5B1F36E9 0xB8525960 0x02AB50AA 0x1DE66D2A
0x79FF467A 0x9BB9F8A3 0x217E7CD2 0x83E13D2C
0xF8D4474F 0xE39EB970 0x42C6AE16 0x993216FA
0x7B093B5D 0x98DAFF3C 0xF718902A 0x0B1C9CDB
0xE58F764B 0x187636BC 0x5D7B3BB1 0xE73DE7DE
0x92BEC979 0xCCA6C0B2 0x304A0979 0x85AA43D4
0x783125BB 0x6CA8EAA2 0xE407EAC6 0x4B5CFC3E
0x9FBF8C76 0x15CA20BE 0xF2CA9FD3 0x959BD756
```

It has 16 bits. Of pages with random damage, one in 65,535 still has the right checksum.

### When it changes
| What happens | What the map does |
| --- | --- |
| A page is written | Its entry is written right after it. Both are on the disk before the next checkpoint ends |
| A file gets longer by empty pages | Nothing |
| A file gets shorter | First the entries behind the new end go: a file of its own is cut, places in a shared file become zeroes |
| A relation is dropped, or gets a new file through `TRUNCATE` or `VACUUM FULL` | The files of the old number are removed, its 1,024 bytes in the shared file become zeroes |
| A database is made with `STRATEGY FILE_COPY`, or moved to another tablespace | The folder `pg_integrity/<tablespace>/<database>` is copied as it is, and its entries count for the copy |
| A database is made in the usual way (`WAL_LOG`) | Every page of the copy is written, so it gets an entry of its own |
| A database is dropped | Its folder is removed |
| `pg_checksums --map` runs | Pages without an entry that counts get one, unless they are empty. If there is no id, it makes one |

While a server runs, and after a crash, pages and entries can be from different moments. The map can only be compared after a clean stop.

The map gets a new id, so that no older entry counts, when the server starts and finds no id, or after a crash with `full_page_writes = off`. There is no id after an unmodified PostgreSQL ran on the folder, after a start with `integrity_map = off`, and when another version of the layout wrote it. A base backup does not contain `pg_integrity`.

### What nobody can read from it
- Which write was lost, when, and what the page contained. An entry can only confirm a guess: a page from a standby or a backup with the same fingerprint is the right one.
- That the whole folder is an older copy, or that a disk lost a page together with its entry. Both fit each other then.
- Whether a page without an entry is right. Only its checksum can be tested.
- Whether a whole table is missing. The map has no list of files, that is in the catalog of the database.
- Whether somebody changed data on purpose. There is no secret in the map. Who can write to the folder can also compute entries.

### Versions of the layout
| Version | Since | What changed |
| --- | --- | --- |
| `pg_integrity/state` begins with `0x494D4150` | patch 1 | The first one. The id is in that file at offset 16. All blocks are in files of their own, also the first ones |
| `0x494E4731` in `pg_control` | patch 4 | The id moved to `pg_control`, together with the fields for recovery. The files of the map stayed the same |
| `0x494E4732` in `pg_control` | patch 5 | The first blocks moved to `small.<n>`. `pg_control` stayed the same |

Fingerprint and check are computed in the same way in all of them. A server that finds another version than its own takes a new id.

## Older versions of a replication slot
PostgreSQL keeps what a replication slot knows in `pg_replslot/<slot>/state`. Before it replaces the file, our server gives the old one the name `state.1`, unless there is one already. When `state.1` is older than the setting `crash_recovery_margin`, it first becomes `state.2`. With the setting at 0 it does neither. After a power failure, if `state` is damaged, the first one of the two that is intact takes its place.

All three have the format of PostgreSQL. Bytes 0 to 3 are `0x01051CA1`, and bytes 4 to 7 are the CRC-32C of everything from byte 8 to the end.

## More records in WAL
A replication origin stands for a server that changes come from. How far each one has got is in `pg_logical/replorigin_checkpoint`, which every checkpoint replaces. Our server also writes it to WAL, when it starts and before each checkpoint while it runs, so that recovery does not need the file. It uses PostgreSQL's own record for this: `SET` of the resource manager `ReplicationOrigin`, one for each origin.

The last one of them is for origin 65535 and the place 0/0. It means that these were all. PostgreSQL has no origin with this number. It does not write such a record, and in recovery it skips it.

With `max_active_replication_origins = 0` there are none of these records.
