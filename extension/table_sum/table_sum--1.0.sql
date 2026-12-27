\echo Use "CREATE EXTENSION table_sum" to load this file. \quit

CREATE FUNCTION row_sum_add(internal, anyelement) RETURNS internal
	LANGUAGE c IMMUTABLE PARALLEL SAFE AS 'MODULE_PATHNAME';
CREATE FUNCTION row_sum_add(internal, anyelement, uuid) RETURNS internal
	LANGUAGE c IMMUTABLE PARALLEL SAFE AS 'MODULE_PATHNAME';
CREATE FUNCTION row_sum_combine(internal, internal) RETURNS internal
	LANGUAGE c IMMUTABLE PARALLEL SAFE AS 'MODULE_PATHNAME';
CREATE FUNCTION row_sum_serialize(internal) RETURNS bytea
	LANGUAGE c IMMUTABLE STRICT PARALLEL SAFE AS 'MODULE_PATHNAME';
CREATE FUNCTION row_sum_deserialize(bytea, internal) RETURNS internal
	LANGUAGE c IMMUTABLE STRICT PARALLEL SAFE AS 'MODULE_PATHNAME';
CREATE FUNCTION row_sum_final(internal) RETURNS text
	LANGUAGE c IMMUTABLE PARALLEL SAFE AS 'MODULE_PATHNAME';
CREATE FUNCTION add_two_sums(text, text) RETURNS text
	LANGUAGE c IMMUTABLE STRICT PARALLEL SAFE AS 'MODULE_PATHNAME';

CREATE AGGREGATE row_sum(anyelement) (
	SFUNC = row_sum_add,
	STYPE = internal,
	SSPACE = 16,
	FINALFUNC = row_sum_final,
	COMBINEFUNC = row_sum_combine,
	SERIALFUNC = row_sum_serialize,
	DESERIALFUNC = row_sum_deserialize,
	PARALLEL = SAFE
);
COMMENT ON AGGREGATE row_sum(anyelement) IS 'the same number for the same rows, in any order and on any server';

CREATE AGGREGATE row_sum(anyelement, key uuid) (
	SFUNC = row_sum_add,
	STYPE = internal,
	SSPACE = 16,
	FINALFUNC = row_sum_final,
	COMBINEFUNC = row_sum_combine,
	SERIALFUNC = row_sum_serialize,
	DESERIALFUNC = row_sum_deserialize,
	PARALLEL = SAFE
);
COMMENT ON AGGREGATE row_sum(anyelement, uuid) IS 'row_sum with a key: nobody who does not know it can look for other rows with the same number';

-- For table_sums() alone. Anybody who may create functions in this schema can add a row_sum() for the type of their own table,
-- and PostgreSQL would prefer it. Nobody can add a second one with exactly these types.
CREATE AGGREGATE row_sum_of_record(record, key uuid) (
	SFUNC = row_sum_add,
	STYPE = internal,
	SSPACE = 16,
	FINALFUNC = row_sum_final,
	COMBINEFUNC = row_sum_combine,
	SERIALFUNC = row_sum_serialize,
	DESERIALFUNC = row_sum_deserialize,
	PARALLEL = SAFE
);

-- For table_sums() too: the table that these records come from. It shares the work with row_sum_of_record(), so it costs nothing per row.
CREATE FUNCTION row_sum_source(internal) RETURNS oid
	LANGUAGE c STABLE PARALLEL SAFE AS 'MODULE_PATHNAME';
CREATE AGGREGATE source_of_records(record, key uuid) (
	SFUNC = row_sum_add,
	STYPE = internal,
	SSPACE = 16,
	FINALFUNC = row_sum_source,
	COMBINEFUNC = row_sum_combine,
	SERIALFUNC = row_sum_serialize,
	DESERIALFUNC = row_sum_deserialize,
	PARALLEL = SAFE
);

CREATE AGGREGATE add_sums(text) (
	SFUNC = add_two_sums,
	STYPE = text,
	INITCOND = '00000000000000000000000000000000',
	COMBINEFUNC = add_two_sums,
	PARALLEL = SAFE
);
COMMENT ON AGGREGATE add_sums(text) IS 'the row_sum of a table from the row_sum of its parts';

-- For table_sums(). LOCK TABLE takes a name, and while it waits the name can go to another table.
CREATE FUNCTION lock_table(oid, OUT name text, OUT file oid, OUT columns text)
	LANGUAGE c STRICT AS 'MODULE_PATHNAME';
COMMENT ON FUNCTION lock_table(oid) IS 'locks a table against changes of its definition and says how it looks now';

-- STABLE is what gives all tables the same snapshot: every query in here uses the one of the caller.
CREATE FUNCTION table_sums(schema text DEFAULT NULL, key uuid DEFAULT NULL)
	RETURNS TABLE (name text, rows bigint, sum text)
	LANGUAGE plpgsql STABLE
	SET search_path = pg_catalog, pg_temp
	SET row_security = off
	SET quote_all_identifiers = on
	SET datestyle = 'ISO, MDY'
	SET intervalstyle = postgres
	SET timezone = 'UTC'
	SET bytea_output = hex
	SET extra_float_digits = 3
AS $$
#variable_conflict use_column
DECLARE
	wanted oid[];
	tops oid[];		-- every wanted table with itself and with all its partitions
	members oid[];
	part record;
	changed text;
	n bigint;
	s text[];
	source oid;
	owners oid[] := '{}';	-- one entry per scanned table and table that its rows belong to
	counts bigint[] := '{}';
	sums text[] := '{}';
BEGIN
	IF schema IS NOT NULL AND NOT EXISTS (SELECT FROM pg_namespace WHERE nspname = schema) THEN
		RAISE EXCEPTION 'schema "%" does not exist', schema USING ERRCODE = 'invalid_schema_name';
	END IF;

	SELECT coalesce(array_agg(c.oid), '{}') INTO wanted
	FROM pg_class c JOIN pg_namespace ns ON ns.oid = c.relnamespace
	WHERE c.relkind IN ('r', 'p', 'f') AND c.relpersistence <> 't'
		AND CASE WHEN schema IS NULL THEN ns.nspname <> 'information_schema' AND ns.nspname !~ '^pg_'
			ELSE ns.nspname = schema END;

	-- The partitions that the snapshot has. pg_partition_tree() gives those of now.
	WITH RECURSIVE tree AS (
		SELECT w AS top, w AS member FROM unnest(wanted) w
		UNION ALL
		SELECT tree.top, i.inhrelid FROM tree
			JOIN pg_class c ON c.oid = tree.member AND c.relkind = 'p'
			JOIN pg_inherits i ON i.inhparent = c.oid AND NOT i.inhdetachpending
	)
	SELECT array_agg(top), array_agg(member) INTO tops, members FROM tree;

	-- Locks first, then nobody can change a table any more. What changed between the snapshot and the lock is an error: the rows come from the
	-- snapshot, but names, columns and files are those of now. PostgreSQL itself gives no error there. After a TRUNCATE it finds no rows.
	FOR part IN
		SELECT c.oid, format('%I.%I', ns.nspname, c.relname) AS name, c.relfilenode AS file,
			(SELECT string_agg(format('%I %s', attname, atttypid), ', ' ORDER BY attnum) FROM pg_attribute WHERE attrelid = c.oid AND attnum > 0) AS columns
		FROM pg_class c JOIN pg_namespace ns ON ns.oid = c.relnamespace
		WHERE c.oid IN (SELECT unnest(members)) AND c.relkind IN ('r', 'p') AND c.relpersistence = 'p'
		ORDER BY c.oid
	LOOP
		SELECT CASE WHEN now.name IS NULL THEN 'was dropped'
				WHEN now.file <> part.file THEN 'was truncated or rewritten'
				WHEN now.name <> part.name THEN 'was renamed'
				WHEN now.columns IS DISTINCT FROM part.columns THEN 'got other columns' END
			INTO changed FROM @extschema@.lock_table(part.oid) now;
		IF changed IS NOT NULL THEN
			RAISE EXCEPTION 'table % % after the snapshot was taken', part.name, changed
				USING ERRCODE = 'serialization_failure', HINT = 'Run it again.';
		END IF;
	END LOOP;

	SELECT format('%I.%I', ns.nspname, c.relname) INTO changed
	FROM (SELECT top, member FROM unnest(tops, members) AS m(top, member)) seen
		FULL JOIN (SELECT w AS top, t.relid::oid AS member FROM unnest(wanted) w, pg_partition_tree(w) t) present USING (top, member)
		JOIN pg_class c ON c.oid = top JOIN pg_namespace ns ON ns.oid = c.relnamespace
	WHERE top <> member AND (seen IS NULL OR present IS NULL)
	ORDER BY top LIMIT 1;
	IF FOUND THEN
		RAISE EXCEPTION 'table % got or lost a partition after the snapshot was taken', changed
			USING ERRCODE = 'serialization_failure', HINT = 'Run it again.';
	END IF;

	-- Read each table once. A partition counts for all its parents too, in their order of columns.
	-- ROW() has no type of its own, so no cast or function that the owner of the table made can get in between.
	FOR part IN
		SELECT c.oid, c.relkind = 'r' AND c.relpersistence = 'p' AS readable, array_agg(p.owner) AS owners,
			string_agg(format('%s.row_sum_of_record(ROW(%s), $1)', '@extschema@', theirs.columns), ', ') AS sums,
			min(format('%s.source_of_records(ROW(%s), $1)', '@extschema@', theirs.columns)) AS source
		FROM unnest(tops, members) AS p(owner, leaf)
			JOIN pg_class c ON c.oid = p.leaf AND c.relkind <> 'p'
			CROSS JOIN LATERAL (SELECT string_agg(format('t.%I', attname), ', ' ORDER BY attnum) AS columns
				FROM pg_attribute WHERE attrelid = p.owner AND attnum > 0 AND NOT attisdropped AND attgenerated <> 'v') theirs
		GROUP BY c.oid, c.relkind, c.relpersistence
		ORDER BY c.oid
	LOOP
		n := NULL;
		s := array_fill(NULL::text, ARRAY[cardinality(part.owners)]);
		IF part.readable THEN
			changed := part.oid::regclass;
			EXECUTE format('SELECT count(*), ARRAY[%s], %s FROM ONLY %s t', part.sums, part.source, changed) INTO n, s, source USING key;
			-- The lock keeps the name of the table, but not that of its schema.
			IF source IS DISTINCT FROM part.oid THEN
				RAISE EXCEPTION 'table % was renamed after the snapshot was taken', changed
					USING ERRCODE = 'serialization_failure', HINT = 'Run it again.';
			END IF;
		END IF;
		owners := owners || part.owners;
		counts := counts || array_fill(n, ARRAY[cardinality(part.owners)]);
		sums := sums || s;
	END LOOP;

	RETURN QUERY
		SELECT ns.nspname || '.' || c.relname,
			CASE WHEN count(r.owner) = count(r.n) THEN coalesce(sum(r.n), 0)::bigint END,
			CASE WHEN count(r.owner) = count(r.s) THEN @extschema@.add_sums(r.s) END
		FROM pg_class c JOIN pg_namespace ns ON ns.oid = c.relnamespace
			LEFT JOIN unnest(owners, counts, sums) AS r(owner, n, s) ON r.owner = c.oid
		WHERE c.oid = ANY (wanted)
		GROUP BY c.oid, ns.nspname, c.relname
		ORDER BY (ns.nspname || '.' || c.relname) COLLATE "C", ns.nspname COLLATE "C";
END
$$;
COMMENT ON FUNCTION table_sums(text, uuid) IS 'rows and row_sum of every table, all from one snapshot';
