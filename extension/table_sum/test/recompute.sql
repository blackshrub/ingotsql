-- Tables with every type of FORMAT.md and their edges, for recompute.py --compare. Runs on PostgreSQL 15 and later
CREATE SCHEMA rc;
SET search_path = rc, public;
CREATE TYPE mood AS ENUM ('sad', 'so-so', 'hap"py', 'été');
CREATE TYPE pair AS (a int, b text);
CREATE TYPE nest AS (p pair, "Q q" pair[], d date);
CREATE TYPE nothing AS ();
CREATE DOMAIN positive AS int CHECK (VALUE > 0);
CREATE DOMAIN pairs AS pair[];
CREATE DOMAIN deep AS positive;
CREATE TYPE textrange2 AS RANGE (subtype = text);
CREATE TYPE pairrange AS RANGE (subtype = pair);
CREATE TABLE whole (c1 boolean, c2 "char", c3 smallint, c4 int, c5 bigint, c6 money);
INSERT INTO whole VALUES (true, 'x', 1, 1, 1, 1.23), (false, '', -32768, -2147483648, -9223372036854775808, '-92233720368547758.08'), (NULL, '\377', 32767, 2147483647, 9223372036854775807, '92233720368547758.07'),
  (NULL, NULL, NULL, NULL, NULL, NULL), (true, '\\', 0, 0, 0, 0), (true, ' ', -1, -1, -1, -0.01);
CREATE TABLE ids (c1 oid, c2 xid, c3 cid, c4 xid8, c5 pg_lsn, c6 tid);
INSERT INTO ids VALUES (0, '0', '0', '0', '0/0', '(0,0)'), (4294967295, '4294967295', '4294967295', '18446744073709551615', 'FFFFFFFF/FFFFFFFF', '(4294967295,65535)'), (1259, '3', '1', '5000000000', '16/B374D848', '(65537,2)');
CREATE TABLE floats (c1 real, c2 double precision);
INSERT INTO floats VALUES ('NaN', 'NaN'), ('-0', '-0'), (0, 0), ('Infinity', 'Infinity'), ('-Infinity', '-Infinity'), ('1e-45', '5e-324'), ('3.4028235e38', '1.7976931348623157e308'), (0.1, 0.1), (-1.5, 1.0 / 3), ('1.17549435e-38', '2.2250738585072014e-308'), ('-NaN', '-NaN');
CREATE TABLE numerics (c1 numeric, c2 numeric(20,5));
INSERT INTO numerics SELECT x::numeric FROM unnest('{0,0.0,0.00000,-0,1,-1,1.0,1.00,10000,9999,10000.0001,0.0001,0.00010,0.00001,-12345678.9012345,1e63,1e64,1e252,1e256,1e-10,1e-64,NaN,Infinity,-Infinity,100000000,123400000000.0000,1e255,1e-252,1e-256,1e-257,9999.9999,0.1234567890123456789012345678901234567890123456789012345678901234567890}'::text[]) x;
INSERT INTO numerics SELECT ('1e' || i)::numeric FROM generate_series(-300, 300) i UNION ALL SELECT -(('1.234567e' || i)::numeric) FROM generate_series(-300, 300, 7) i;
INSERT INTO numerics VALUES (repeat('9', 131072)::numeric, 1.5), (('0.' || repeat('0', 16382) || '1')::numeric, NULL), (('-' || repeat('7', 5000) || '.' || repeat('3', 16383))::numeric, 'NaN'), (0::numeric(80,63), 1), (0::numeric(80,64), 2), (1::numeric(80,64), 3);
CREATE TABLE texts (c1 text, c2 varchar(10), c3 char(7), c4 name, c5 json, c6 bytea);
INSERT INTO texts VALUES ('', '', '', '', '""', ''), (NULL, NULL, NULL, NULL, NULL, NULL), ('a', 'ab ', 'ab ', 'na"me', '{"b" : 1, "a":  [ ]}', '\x00ff5c'), (E'tab\t new\n cr\r back\\ bs\b ff\f vt\v \\N', E'\\N', E'\\.', E'\\', ' 1.0 ', '\\'), ('NULL', 'null', 'NULL', 'NULL', 'null', 'NULL'),
  ('grüße, 日本語, 😀', 'é', 'ü', 'ñ', '{"ö": "\u00e9"}', 'é');
CREATE TABLE lengths (c1 text, c2 bytea);
INSERT INTO lengths SELECT repeat('x', i), decode(repeat('ab', i), 'hex') FROM generate_series(0, 40) i UNION ALL SELECT string_agg(chr(33 + (k * 7919 + i) % 90), '' ORDER BY k), NULL FROM generate_series(1015, 1035) i, generate_series(1, i) k GROUP BY i;
INSERT INTO lengths SELECT NULL, decode(repeat('0d', i), 'hex') FROM generate_series(1015, 1035) i UNION ALL SELECT repeat('é', i), NULL FROM generate_series(505, 520) i;
CREATE TABLE big (c1 text, c2 int, c3 bytea);
ALTER TABLE big ALTER c3 SET STORAGE EXTERNAL;
INSERT INTO big SELECT string_agg(md5(i::text), ''), 1, NULL FROM generate_series(1, 32768) i UNION ALL SELECT repeat('compressible ', 80000), 2, decode(repeat('00', 1048576), 'hex');
CREATE TABLE times (c1 date, c2 timestamp, c3 timestamptz, c4 time, c5 timetz, c6 interval);
INSERT INTO times VALUES ('2000-01-01', '2000-01-01', '2000-01-01 00:00+00', '00:00', '00:00+00', '0'), ('infinity', 'infinity', 'infinity', '24:00', '24:00:00-15:59:59', '-2147483647 months -2147483648 days -9223372036854775807 us'),
  ('-infinity', '-infinity', '-infinity', '23:59:59.999999', '12:34:56.789+05:45:30', '1 year -2 mons 3 days -04:05:06.000007'), ('4713-01-01 BC', '4713-01-01 00:00:00.000001 BC', '4713-01-02 00:00:00+00 BC', '12:00', '12:00-08', '-1 day +1 us'), ('5874897-12-31', '294276-12-31 23:59:59.999999', '294276-12-31 23:59:59.999999+00', NULL, '00:00:00+15:59', '1 mon'),
  ('0001-12-31 BC', '0001-12-31 23:59:59.5 BC', '1999-12-31 23:59:59.999999+00', '01:02:03.4', '01:02:03.4+00:00:01', '-1 us'), ('1900-03-01', '1900-02-28 12:00', '2024-02-29 12:00:00+03', '00:00:00.000001', NULL, '100 years 11 mons');
CREATE TABLE nets (c1 inet, c2 cidr, c3 macaddr, c4 macaddr8, c5 uuid, c6 bit(9), c7 varbit, c8 bit varying(5));
INSERT INTO nets VALUES ('1.2.3.4', '10.0.0.0/8', '08:00:2b:01:02:03', '08:00:2b:01:02:03:04:05', '01234567-89ab-cdef-0123-456789abcdef', B'101010101', B'', B'1'), ('1.2.3.4/0', '0.0.0.0/0', 'ff:ff:ff:ff:ff:ff', '00:00:00:00:00:00:00:00', '00000000-0000-0000-0000-000000000000', B'000000000', B'00000000', NULL),
  ('::ffff:1.2.3.4', '::/0', NULL, NULL, 'ffffffff-ffff-ffff-ffff-ffffffffffff', NULL, B'1111111100000001', B'00000'), ('2001:db8::1/64', '2001:db8::/32', NULL, NULL, NULL, NULL, repeat('10', 5000)::varbit, NULL), ('255.255.255.255', '1.2.3.4/32', NULL, NULL, NULL, NULL, NULL, NULL), ('::1', '::1/128', NULL, NULL, NULL, NULL, NULL, NULL);
CREATE TABLE docs (c1 jsonb);
INSERT INTO docs SELECT x::jsonb FROM unnest(ARRAY['null', 'true', 'false', '""', '"a"', '1', '-1.50', '0', '-0', '1e100', '1.5e-70', '[]', '{}', '[null]', '[[]]', '[{}]', '[1, "a", true, false, null, [1.0, [2]], {"k": "v"}]', '{"b": 1, "a": 2, "aa": 3, "": 4}', '{"a": {"b": {"c": [1, 2, 3.14159]}}, "z": "日本語", "é": null}', '"\ud83d\ude00\n\t\"\\"', '12345678901234567890.123']) x;
INSERT INTO docs SELECT jsonb_agg(CASE i % 5 WHEN 0 THEN to_jsonb(i) WHEN 1 THEN to_jsonb(repeat('s', i)) WHEN 2 THEN 'null' WHEN 3 THEN jsonb_build_object('n', i / 7.0) ELSE to_jsonb(i % 2 = 0) END) FROM generate_series(1, 200) i UNION ALL SELECT jsonb_object_agg('key' || i, i * 1.5) FROM generate_series(1, 100) i
  UNION ALL SELECT (repeat('[', 60) || '7' || repeat(']', 60))::jsonb UNION ALL SELECT NULL;
CREATE TABLE xmls (c1 xml);
INSERT INTO xmls VALUES ('<a>é</a>'), (''), (NULL);
-- Queries, COPY and pg_dump leave the declaration out, and so does row_sum
CREATE TABLE xmls_declared (c1 xml);
INSERT INTO xmls_declared VALUES ('<?xml version="1.0"?><a/>'), ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><a/>');
CREATE TABLE enums (c1 mood, c2 mood[]);
INSERT INTO enums VALUES ('sad', '{}'), ('été', '{sad,"hap\"py",NULL}'), (NULL, NULL), ('hap"py', '{so-so}');
CREATE SCHEMA "Odd "" schema";
CREATE TABLE "Odd "" schema"."T.x" (i int);
CREATE FUNCTION rc.f(int) RETURNS int LANGUAGE sql AS 'select 1';
CREATE FUNCTION rc.f(text) RETURNS int LANGUAGE sql AS 'select 1';
CREATE TABLE names (c1 regclass, c2 regtype, c3 regproc, c4 regprocedure, c5 regoper, c6 regoperator, c7 regconfig, c8 regdictionary, c9 regcollation, c10 regnamespace, c11 regrole);
INSERT INTO names (c1) VALUES ('pg_class'), ('rc.whole'), ('"Odd "" schema"."T.x"'), (0), (99999999), (NULL);
INSERT INTO names (c2) VALUES ('int'), ('text[]'), ('rc.mood'), ('"char"'), ('timestamptz'), (0), (99999999);
INSERT INTO names (c3) VALUES ('now'), ('pg_catalog.int4pl'), (0), (99999999);
INSERT INTO names (c4) VALUES ('now()'), ('rc.f(int)'), ('rc.f(text)'), (0), (99999999);
INSERT INTO names (c5) VALUES ('||/'), (0), (99999999);
INSERT INTO names (c6) VALUES ('+(int4,int4)'), (0), (99999999);
INSERT INTO names (c7, c8, c9, c10, c11) VALUES ('english', 'simple', '"C"', 'rc', current_user::regrole), (0, 0, 0, 0, 0), (99999999, 99999999, 99999999, 99999999, 99999999), (NULL, NULL, NULL, 'pg_catalog', 'pg_monitor');
CREATE TABLE arrays (c1 int[], c2 text[], c3 numeric[], c4 box[], c5 date[], c6 bytea[], c7 pairs, c8 positive[], c9 jsonb[]);
INSERT INTO arrays VALUES ('{}', '{}', '{}', '{}', '{}', '{}', '{}', '{}', '{}'), ('{1,2,3}', '{a,"b c","","NULL",NULL,"q\"\\,{}"}', '{1.0,NaN,NULL,-0.0001}', '{(1,2),(3,4);(5,6),(7,8)}', '{infinity,2020-01-01,"0044-03-15 BC"}', '{"\\x00","\\x",NULL}', '{"(1,\"a \"\"b\"\"\")",NULL,"(,)"}', '{1,2}', '{"{\"a\": [1, 2]}","null",NULL}'),
  ('[0:2]={1,NULL,3}', '[-5:-4]={x,y}', '[2:2][3:4]={{1,2}}', NULL, NULL, NULL, NULL, NULL, NULL), ('{{1,2},{3,4},{5,6}}', '{{{a,b}},{{c,NULL}}}', NULL, NULL, NULL, NULL, NULL, NULL, NULL), ('[1:1][-2:-1][3:5]={{{1,2,3},{4,5,6}}}', '{NULL}', '{NULL,NULL}', NULL, NULL, NULL, NULL, NULL, NULL), (NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL);
INSERT INTO arrays (c1, c2) SELECT array_agg(i), array_agg(CASE WHEN i % 3 > 0 THEN 'e' || i END) FROM generate_series(1, 5000) i;
CREATE TABLE rows (c1 pair, c2 nest, c3 nothing, c4 positive, c5 deep);
INSERT INTO rows VALUES ((1, 'a'), ((2, 'b'), ARRAY[(3, 'c')::pair, NULL, (NULL, NULL)::pair], 'infinity'), ROW(), 5, 6), ((NULL, NULL), (NULL, '{}', NULL), NULL, NULL, NULL), (NULL, NULL, NULL, NULL, NULL), ((-1, ''), ((0, 'x,"y" (z) \ '), '[0:0]={"(7,)"}', '-infinity'), ROW(), 1, 1), ((5, E'\n'), NULL, NULL, 7, 7);
CREATE TABLE ranges (c1 int4range, c2 int8range, c3 numrange, c4 tsrange, c5 tstzrange, c6 daterange, c7 textrange2, c8 pairrange, c9 int4multirange, c10 datemultirange, c11 textmultirange2, c12 int4range[]);
INSERT INTO ranges VALUES ('empty', '[1,2]', '(1.0,2.00]', '[2020-01-01,infinity)', '(,2020-01-01 00:00+00]', '[2020-01-01,2020-01-01]', '["",b]', pairrange((1, 'a'), (2, NULL)), '{}', '{[2020-01-01,2020-02-01),[2021-01-01,)}', '{["a","b,)"),("c [","d"]}', '{empty,"[1,5)",NULL,"(,)"}'),
  ('(,)', '[1,)', '(,)', '[-infinity,]', '[infinity,infinity]', '(,2020-01-01)', '("(a","z""\\")', pairrange(NULL, (1, 'x,y')), '{(,1),[5,6),[8,)}', '{(,)}', '{(,)}', '{}'), (NULL, NULL, '[NaN,NaN]', 'empty', NULL, '[-infinity,infinity]', 'empty', 'empty', NULL, NULL, '{}', NULL);
CREATE TABLE unlisted (c1 point, c2 polygon, c3 tsvector, c4 tsquery, c5 jsonpath, c6 int2vector, c7 oidvector, c8 aclitem, c9 pg_snapshot, c10 refcursor, c11 circle, c12 path, c13 lseg, c14 line);
INSERT INTO unlisted VALUES ('(1,2)', '((0,0),(1,1.1),(-0,1e300))', 'a:1A b:2,3', 'a & !b', '$.a[*] ? (@ > 1)', '1 2 3', '1 2', '=r/postgres', '10:20:10,14', 'cur', '<(0,0),1>', '[(0,0),(1,1)]', '[(0,0),(1,1)]', '{1,2,3}'), (NULL, NULL, '', '', NULL, '', '', NULL, NULL, '', NULL, '((0,0))', NULL, NULL);
CREATE TABLE dropped (a int, gone text, "B b" text, c numeric);
INSERT INTO dropped VALUES (1, 'old', 'b', 1.10), (2, NULL, NULL, NULL);
ALTER TABLE dropped DROP gone, ADD d text DEFAULT 'later', ADD e int;
INSERT INTO dropped VALUES (3, 'x', 0, NULL, 4);
CREATE TABLE of_rows (r dropped, rs dropped[], t text);
INSERT INTO of_rows SELECT w, ARRAY[w, NULL, w], 'after' FROM dropped w;
CREATE TABLE stored (a int, s int GENERATED ALWAYS AS (a * 2) STORED, z text DEFAULT 'z');
INSERT INTO stored (a) VALUES (1), (2), (NULL);
CREATE TABLE no_columns ();
INSERT INTO no_columns DEFAULT VALUES; INSERT INTO no_columns DEFAULT VALUES;
CREATE TABLE no_rows (a int, b text);
CREATE TABLE only_dropped (a int); INSERT INTO only_dropped VALUES (1), (2); ALTER TABLE only_dropped DROP a;
CREATE TABLE parted (k int, v text) PARTITION BY LIST (k);
CREATE TABLE parted_1 PARTITION OF parted FOR VALUES IN (1);
CREATE TABLE parted_2 (v text, x int, k int); ALTER TABLE parted_2 DROP x; ALTER TABLE parted ATTACH PARTITION parted_2 FOR VALUES IN (2);
INSERT INTO parted VALUES (1, 'one'), (2, 'two'), (2, NULL);
CREATE TABLE parent (a int); CREATE TABLE child (b text) INHERITS (parent);
INSERT INTO parent VALUES (1); INSERT INTO child VALUES (2, 'b');
DO $$ BEGIN IF current_setting('server_version_num')::int >= 170000 THEN
  EXECUTE $q$CREATE TABLE endless (c1 interval, c2 interval[]); INSERT INTO endless VALUES ('infinity', '{-infinity,infinity,"1 day"}'), ('-infinity', '{}')$q$;
END IF; IF current_setting('server_version_num')::int >= 180000 THEN
  EXECUTE $q$CREATE TABLE virtual (a int, v int GENERATED ALWAYS AS (a * 2) VIRTUAL, z text); INSERT INTO virtual (a, z) VALUES (1, 'x'), (NULL, NULL);
    CREATE TABLE of_virtual (r virtual, rs virtual[]); INSERT INTO of_virtual SELECT t, ARRAY[t] FROM virtual t$q$;
END IF; IF current_setting('server_version_num')::int >= 190000 THEN
  EXECUTE $q$CREATE TABLE databases (c1 regdatabase); INSERT INTO databases VALUES ('postgres'), (0), (99999999)$q$;
END IF; END $$;
