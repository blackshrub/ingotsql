CREATE EXTENSION table_sum;
CREATE TYPE mood AS ENUM ('sad', 'ok');
CREATE TYPE pair AS (a int, b text);
CREATE TYPE textrange AS RANGE (subtype = text);
CREATE DOMAIN amount AS numeric(12, 2);
CREATE TABLE kinds (id int, big bigint, yes boolean, price numeric, sum amount, name text, code char(5), raw bytea,
	day date, at timestamptz, span interval, f4 real, f8 double precision, key uuid, doc jsonb, addr inet, mood mood,
	moods mood[], pair pair, pairs pair[], words textrange, days datemultirange, ints int[], place point, rel regclass);
INSERT INTO kinds VALUES (1, -2, true, 12345.6700, 1.5, 'Zürich', 'ab', '\x00ff', '2026-01-31', '2026-01-31 12:00+00',
	'1 mon 2 days 3 s', 1.5, -0.1, '00112233-4455-6677-8899-aabbccddeeff', '{"b": [1, 2.50], "a": null}', '10.0.0.0/8', 'ok',
	'{sad,NULL,ok}', '(7,x)', '{"(1,)","(,y)"}', '[a,b)', '{[2026-01-01,2026-02-01)}', '{{1,2},{3,4}}', '(1,2.5)', 'pg_class');
INSERT INTO kinds (id) VALUES (2);
-- The numbers below are part of the promise. If one changes, the version has to change.
SELECT count(*), row_sum(t) FROM kinds t;
SELECT row_sum(x) FROM (VALUES (1), (2)) v(x);
SELECT row_sum(t) FROM kinds t WHERE false;
-- With a key. The number without one is that of the key 0.
SELECT row_sum(x, '00010203-0405-0607-0809-0a0b0c0d0e0f') FROM (VALUES (1), (2)) v(x);
SELECT row_sum(t, '00000000-0000-0000-0000-000000000000') = row_sum(t) AS key_zero, row_sum(t, NULL) = row_sum(t) AS no_key,
	row_sum(t, '00000000-0000-0000-0000-000000000001') = row_sum(t) AS other_key FROM kinds t;
-- Neither the place of the row nor the way it is stored matters.
CREATE FUNCTION same(a text, b text) RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE x text; y text;
BEGIN
	EXECUTE 'SELECT @.row_sum(t) FROM (' || a || ') t' INTO x;
	EXECUTE 'SELECT @.row_sum(t) FROM (' || b || ') t' INTO y;
	RETURN x = y;
END $$;
SELECT replace(pg_get_functiondef('same'::regproc), '@.', '') AS def \gset
:def;
SELECT same('SELECT 1 AS a UNION ALL SELECT 2', 'SELECT 2 AS a UNION ALL SELECT 1') AS order_of_rows;
CREATE TABLE stored (id int, gone text, body text);
ALTER TABLE stored ALTER body SET STORAGE EXTERNAL;
INSERT INTO stored SELECT i, 'x', repeat(chr(64 + i), i * 2000) FROM generate_series(1, 9) i;
ALTER TABLE stored ALTER body SET STORAGE EXTENDED;
INSERT INTO stored SELECT i, 'x', repeat(chr(64 + i), i * 2000) FROM generate_series(10, 20) i;
ALTER TABLE stored DROP gone;
ALTER TABLE stored ADD extra int DEFAULT 7;
CREATE TABLE plain (id int, body text, extra int);
INSERT INTO plain SELECT i, repeat(chr(64 + i), i * 2000), 7 FROM generate_series(20, 1, -1) i;
SELECT (SELECT row_sum(t) FROM stored t) = (SELECT row_sum(t) FROM plain t) AS toast_dropped_and_added_columns;
-- A dump leaves the declaration out.
SELECT same($$SELECT '<?xml version="1.0" encoding="UTF-8"?><a/>'::xml$$, $$SELECT '<a/>'::xml$$) AS xml;
-- Bytes that differ between databases for the same value.
CREATE TYPE mood2 AS ENUM ('ok', 'sad');
CREATE TYPE pair2 AS (a int, b text);
CREATE TYPE textrange2 AS RANGE (subtype = text);
SELECT same($$SELECT 'ok'::mood, '{sad,ok}'::mood[]$$, $$SELECT 'ok'::mood2, '{sad,ok}'::mood2[]$$) AS enums,
	same($$SELECT '(1,x)'::pair, '{"(1,x)"}'::pair[]$$, $$SELECT '(1,x)'::pair2, '{"(1,x)"}'::pair2[]$$) AS rows,
	same($$SELECT '[a,b)'::textrange$$, $$SELECT '[a,b)'::textrange2$$) AS ranges;
CREATE TABLE bitmap (a int[]);
INSERT INTO bitmap VALUES ('{1,NULL}');
UPDATE bitmap SET a[2] = 2;
SELECT pg_column_size(a) > pg_column_size('{1,2}'::int[]) AS has_bitmap, same('SELECT a FROM bitmap', $$SELECT '{1,2}'::int[]$$) FROM bitmap;
SELECT float8send('inf'::float8 - 'inf') <> float8send('NaN') AS other_bits, same($$SELECT 'inf'::float8 - 'inf'$$, $$SELECT 'NaN'::float8$$) AS nan;
CREATE CAST (bytea AS numeric) WITHOUT FUNCTION;
SELECT '\x020000007b00'::bytea::numeric AS old_header, same($$SELECT '\x020000007b00'::bytea::numeric$$, 'SELECT 123.00') AS positive,
	same($$SELECT '\x0440ffffd204'::bytea::numeric$$, 'SELECT -0.1234') AS negative;
DROP CAST (bytea AS numeric);
CREATE SCHEMA other;
CREATE TABLE other.kinds ();
SELECT same($$SELECT 'other.kinds'::regclass$$, $$SELECT 'kinds'::regclass$$) AS other_table;
SELECT row_sum(x) AS before FROM (VALUES ('other.kinds'::regclass)) v(x) \gset
SELECT row_sum(x) AS point_before FROM (VALUES (point(1.0 / 3, 0))) v(x) \gset
SET search_path = other, public;
SET extra_float_digits = 0;
SELECT row_sum(x) = :'before' AS search_path FROM (VALUES ('other.kinds'::regclass)) v(x);
SELECT row_sum(x) = :'point_before' AS float_digits FROM (VALUES (point(1.0 / 3, 0))) v(x);
SHOW search_path;
RESET search_path;
RESET extra_float_digits;
-- Other content gives another number.
SELECT same($$SELECT ''::text$$, 'SELECT NULL::text') AS empty_and_null, same($$SELECT 'a', 'b'$$, $$SELECT 'b', 'a'$$) AS swapped,
	same('SELECT 1', 'SELECT 1 UNION ALL SELECT 1') AS twice, same($$SELECT 'ab', 'c'$$, $$SELECT 'a', 'bc'$$) AS moved_letter,
	same('SELECT 1.0', 'SELECT 1.00') AS digits, same($$SELECT '-0'::float8$$, $$SELECT '0'::float8$$) AS minus_zero,
	same($$SELECT 'ok'::mood$$, $$SELECT 'sad'::mood$$) AS label, same($$SELECT '{1,2}'::int[]$$, $$SELECT '{{1,2}}'::int[]$$) AS dimensions;
-- A parallel scan gives the same number.
CREATE TABLE many AS SELECT i, md5(i::text) FROM generate_series(1, 20000) i;
ANALYZE many;
SELECT row_sum(t) AS serial FROM many t \gset
SET parallel_setup_cost = 0;
SET parallel_tuple_cost = 0;
SET min_parallel_table_scan_size = 0;
SET max_parallel_workers_per_gather = 2;
EXPLAIN (COSTS OFF) SELECT count(*), row_sum(t) FROM many t;
SELECT row_sum(t) = :'serial' AS parallel FROM many t;
-- All tables of a schema. Partitions count under their parents, also with another order of columns.
CREATE SCHEMA s;
CREATE TABLE s.p (a int, b text, c int GENERATED ALWAYS AS (a + 1) STORED) PARTITION BY RANGE (a);
CREATE TABLE s.p1 PARTITION OF s.p FOR VALUES FROM (0) TO (10);
CREATE TABLE s.p2 (b text, x int, a int NOT NULL, c int GENERATED ALWAYS AS (a + 1) STORED) PARTITION BY LIST (a);
ALTER TABLE s.p2 DROP x;
CREATE TABLE s.p2a PARTITION OF s.p2 DEFAULT;
ALTER TABLE s.p ATTACH PARTITION s.p2 FOR VALUES FROM (10) TO (20);
INSERT INTO s.p SELECT i, 'row ' || i FROM generate_series(0, 19) i;
CREATE TABLE s.empty (a int);
CREATE TABLE s.none (a int) PARTITION BY LIST (a);
CREATE UNLOGGED TABLE s.unlogged AS SELECT 1 AS t;
CREATE TABLE s."Odd name" AS SELECT 1 AS t, 2 AS b;
SELECT * FROM table_sums('s');
SELECT (SELECT sum FROM table_sums('s') WHERE name = 's.p') = (SELECT row_sum(t) FROM s.p t) AS parent,
	(SELECT sum FROM table_sums('s') WHERE name = 's.p2') = (SELECT row_sum(t) FROM s.p2 t) AS middle;
SELECT bool_and(sum = CASE name WHEN 's.p' THEN (SELECT row_sum(t, '00000000-0000-0000-0000-000000000001') FROM s.p t)
	ELSE (SELECT row_sum(t, '00000000-0000-0000-0000-000000000001') FROM s.p2 t) END) AS key
	FROM table_sums('s', '00000000-0000-0000-0000-000000000001') WHERE name IN ('s.p', 's.p2');
-- A cast between the rows of a partition and of its parent belongs to a user. It must neither run nor count.
CREATE FUNCTION s.wrong(s.p2a) RETURNS s.p LANGUAGE plpgsql AS $$ BEGIN RAISE 'the cast was used'; END $$;
CREATE CAST (s.p2a AS s.p) WITH FUNCTION s.wrong(s.p2a);
SELECT sum = (SELECT row_sum(t) FROM s.p t) AS parent FROM table_sums('s') WHERE name = 's.p';
SELECT add_sums(sum) = (SELECT row_sum(t) FROM many t) AS parts FROM (SELECT row_sum(t) AS sum FROM many t GROUP BY i % 7) x;
CREATE TABLE s.q (a int) PARTITION BY LIST (a);
CREATE UNLOGGED TABLE s.q1 PARTITION OF s.q DEFAULT;
SELECT * FROM table_sums('s') WHERE name LIKE 's.q%';
-- A column with the name that the query gives to the table.
SELECT sum = (SELECT row_sum(x) FROM s."Odd name" x) AS column_t FROM table_sums('s') WHERE name = 's.Odd name';
\set VERBOSITY terse
SELECT * FROM table_sums('S');
SELECT add_sums('12');

-- One value can hold many others, and each of them may need memory of its own
SELECT row_sum(array_fill('pg_class'::regclass, ARRAY[20000])) AS names,
	row_sum(array_fill(point(1, 2), ARRAY[20000])) AS texts;
SELECT row_sum((SELECT range_agg(int4range(i * 3, i * 3 + 1)) FROM generate_series(1, 20000) i)) AS ranges,
	row_sum(int4multirange()) AS no_ranges,
	row_sum((SELECT array_agg(ROW(ROW(i, 'x'), int4multirange(int4range(1, i)))) FROM generate_series(1, 20000) i)) AS rows;
CREATE TEMP TABLE packed AS SELECT repeat('x', 100000 + i) AS t FROM generate_series(1, 200) i;
SELECT row_sum(v) AS packed FROM (SELECT array_agg(ROW(t) ORDER BY t) AS v FROM packed) p;
DROP TABLE packed;

-- Somebody adds a row_sum() for the type of their own table. table_sums() does not use it.
CREATE TABLE trap AS SELECT 1 AS a;
CREATE FUNCTION caught(text, trap, uuid) RETURNS text LANGUAGE sql AS $$ SELECT 'caught' $$;
CREATE AGGREGATE row_sum(trap, uuid) (SFUNC = caught, STYPE = text);
SELECT row_sum(t, NULL::uuid) FROM trap t;
SELECT sum = (SELECT row_sum(ROW(a)) FROM trap) AS ours FROM table_sums() WHERE name LIKE '%.trap';
DROP AGGREGATE row_sum(trap, uuid);
DROP FUNCTION caught(text, trap, uuid);
DROP TABLE trap;

-- Names with a % and other signs that format() and quoting could take for their own.
DROP EXTENSION table_sum;
CREATE SCHEMA "My %s Schema";
CREATE EXTENSION table_sum SCHEMA "My %s Schema";
CREATE SCHEMA "100%I ""of"" it's";
CREATE TABLE "100%I ""of"" it's"."%1$s \ and
more" AS SELECT i AS "%s", 'x' || i AS "it's %L ""\" FROM generate_series(1, 5) i;
SELECT replace(name, E'\n', '<line>') AS name, rows, sum = (SELECT "My %s Schema".row_sum(ROW("%s", "it's %L ""\")) FROM "100%I ""of"" it's"."%1$s \ and
more") AS same FROM "My %s Schema".table_sums('100%I "of" it''s');
