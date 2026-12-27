# How the number of a table is made

For people who want to compute it without this extension, in any language.

1. Every row is written as bytes, as described below.
2. The bytes are hashed with [SipHash-2-4](https://github.com/veorq/SipHash) with 128 bits of output. The key is the 16 bytes of the uuid that was given, or 16 zero bytes.
3. The 16 bytes of the result are read as a little-endian number. The numbers of all rows are added modulo 2^128.
4. The sum is printed as 32 hexadecimal digits, the highest first. A table without rows gives 32 zeros.

All numbers inside the bytes are little-endian too.

## A value
It starts with one byte that says what follows.

| Byte | Meaning | What follows |
| --- | --- | --- |
| 0 | NULL | nothing |
| 1 | a value | its length in bytes (4 bytes), then the bytes |
| 2 | an enum label or an object that no longer exists, or the object 0, which is printed as `-` | its OID (4 bytes) |
| 3 | a row | for every column its number (2 bytes, starting at 1) and its value, then the number 0 (2 bytes) |
| 4 | an array | the number of dimensions, the length of each one, the lower bound of each one (4 bytes each), then the elements as values |
| 5 | a range | one byte: 1 empty, 2 lower bound included, 4 upper bound included, 8 no lower bound, 16 no upper bound, added up. Then the bounds that exist, as values |
| 6 | a multirange | the number of ranges (4 bytes), then every range with its byte 5 |
| 7 | a text that changes when it goes to UTF-8 and back | the number of the encoding (4 bytes): 1 `EUC_JP`, 4 `EUC_TW`, 5 `EUC_JIS_2004`. Then the length in bytes (4 bytes) and the bytes as the server keeps them |

So `row_sum(t.*)` hashes one value of kind 3 for every row of the table. Columns are numbered in the order of the table. Dropped columns and virtual generated columns are not there and get no number. A domain counts as the type behind it.
`int2vector` and `oidvector` are arrays with one dimension and the lower bound 0, also when they are empty. Every other empty array has 0 dimensions.

## The bytes of a value

| Type | Bytes |
| --- | --- |
| `boolean`, `"char"` | 1 |
| `smallint`, `integer`, `bigint`, `money` | 2, 4, 8, 8, two's complement |
| `oid`, `xid`, `cid`, `xid8`, `pg_lsn` | 4, 4, 4, 8, 8 |
| `real`, `double precision` | 4, 8, IEEE 754. Every NaN is `7fc00000` or `7ff8000000000000`, -0 stays -0 |
| `numeric` | see below |
| `text`, `varchar`, `char(n)`, `name`, `json` | the text in UTF-8, `char(n)` with its blanks. These three encodings have two codes for some characters, and only one of them comes back from UTF-8. A text with the other one starts with byte 7 instead |
| `xml` | the text that queries show, in UTF-8. They leave out a declaration such as `<?xml version="1.0"?>` |
| `bytea`, `uuid`, `macaddr`, `macaddr8` | the bytes |
| `date` | 4, days since 2000-01-01 |
| `timestamp`, `timestamptz` | 8, microseconds since 2000-01-01 00:00, for `timestamptz` in UTC |
| `time` | 8, microseconds since midnight |
| `timetz` | 8 as `time`, then 4: seconds west of UTC |
| `interval` | 8 microseconds, 4 days, 4 months |
| `inet`, `cidr` | 1 family (2 for IPv4, 3 for IPv6), 1 length of the network part, then 4 or 16 bytes of the address |
| `bit`, `varbit` | 4 number of bits, then the bits, filled up with zeros |
| `tid` | 2 upper half and 2 lower half of the page number, 2 row number |
| `jsonb` | the stored bytes behind the length, described in PostgreSQL's `jsonb.h` |
| enum | its label, as text |
| `regclass`, `regtype` and the like | the identity that `pg_identify_object` gives for the object while `quote_all_identifiers` is on, as text: `"public"."t"`, `"pg_catalog"."now"()`, `"pg_catalog".+(integer,integer)`, `"pg_catalog"."text"[]`, but `integer` |
| any other type | what its output function prints, as text |

The largest and the smallest number of `date`, `timestamp` and `timestamptz` mean `infinity` and `-infinity`. In such an `interval` all three numbers are the largest or the smallest.
Output functions run with `datestyle` "ISO, MDY", `intervalstyle` postgres, `timezone` UTC, `bytea_output` hex, `extra_float_digits` 3, `quote_all_identifiers` on and `search_path` "pg_catalog, pg_temp".

A `numeric` is a header and the digits of the number in base 10000, 2 bytes for each digit, without zero digits at either end. The weight is the power of 10000 of the first digit, the scale is the number of decimal places that are shown.
The header has 2 bytes: 0x8000, plus 0x2000 for a negative number, plus 128 times the scale, plus the weight in the lowest 7 bits, as two's complement. When the scale is above 63 or the weight is not between -64 and 63, the header has 4 bytes instead: the scale, plus 0x4000 for a negative number (2 bytes), then the weight (2 bytes).
NaN is `00c0`, `Infinity` is `00d0` and `-Infinity` is `00f0`, without digits. Zero has the weight 0 and no digits.

## An example
`SELECT row_sum(x) FROM (VALUES (1)) v(x)` hashes the nine bytes `01 04000000 01000000`. With OpenSSL:

    printf '\1\4\0\0\0\1\0\0\0' | openssl mac -macopt hexkey:00000000000000000000000000000000 -macopt size:16 SIPHASH

It prints the bytes of the result, and the extension prints the same bytes in the opposite order.
