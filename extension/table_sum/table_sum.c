/*
 * table_sum.c
 *		One number per table that is the same on every server that holds the
 *		same rows.
 *
 * Every row is written down in a form that does not depend on the server, that
 * form is hashed with SipHash-2-4 to 128 bits, and the hashes are added up
 * modulo 2^128. So neither the order of the rows nor their place matters, and
 * the sums of the partitions of a table add up to the sum of the table.
 *
 * FORMAT.md describes the form for people who want to compute the number
 * without this code. Changing anything in it changes every sum. Then a new
 * version is needed that can still compute the old ones.
 *
 * SPDX-License-Identifier: LGPL-3.0-only
 */
#include "postgres.h"

#include <math.h>

#include "access/htup_details.h"
#include "access/relation.h"
#include "access/tupdesc.h"
#include "access/tupmacs.h"
#include "catalog/namespace.h"
#include "catalog/objectaddress.h"
#include "catalog/pg_attribute.h"
#include "catalog/pg_authid.h"
#include "catalog/pg_class.h"
#include "catalog/pg_collation.h"
#include "catalog/pg_database.h"
#include "catalog/pg_enum.h"
#include "catalog/pg_namespace.h"
#include "catalog/pg_operator.h"
#include "catalog/pg_proc.h"
#include "catalog/pg_ts_config.h"
#include "catalog/pg_ts_dict.h"
#include "catalog/pg_type.h"
#include "fmgr.h"
#include "funcapi.h"
#include "mb/pg_wchar.h"
#include "miscadmin.h"
#include "nodes/execnodes.h"
#include "pgtime.h"
#include "utils/acl.h"
#include "utils/array.h"
#include "utils/builtins.h"
#include "utils/bytea.h"
#include "utils/float.h"
#include "utils/guc.h"
#include "utils/lsyscache.h"
#include "utils/memutils.h"
#include "utils/multirangetypes.h"
#include "utils/rangetypes.h"
#include "utils/rel.h"
#include "utils/rls.h"
#include "utils/syscache.h"
#include "utils/typcache.h"
#include "utils/uuid.h"
#if PG_VERSION_NUM >= 160000
#include "varatt.h"
#endif

#ifdef WORDS_BIGENDIAN
#error "table_sum hashes stored bytes and knows only little-endian machines"
#endif

PG_MODULE_MAGIC;

#define MARK_NULL		0
#define MARK_VALUE		1		/* length and bytes follow */
#define MARK_NO_OBJECT	2		/* an OID follows that names nothing */
#define MARK_ROW		3
#define MARK_ARRAY		4
#define MARK_RANGE		5
#define MARK_MULTIRANGE	6
#define MARK_OWN_BYTES	7		/* encoding, length and bytes follow */

typedef enum Form
{
	FORM_BYTES,					/* the stored bytes are the same everywhere */
	FORM_TEXT,					/* the same, but in the server's encoding */
	FORM_NAME,
	FORM_FLOAT4,
	FORM_FLOAT8,
	FORM_NUMERIC,
	FORM_ENUM,
	FORM_OBJECT,				/* regclass and the like */
	FORM_ARRAY,
	FORM_ROW,
	FORM_RANGE,
	FORM_MULTIRANGE,
	FORM_OUTPUT					/* the text that the output function gives */
} Form;

/* What we know about a type. Kept for the whole query. */
typedef struct TypeForm
{
	Oid			typid;
	int32		typmod;			/* tells the types of anonymous rows apart */
	Form		form;
	int16		typlen;
	bool		typbyval;
	char		typalign;
	Oid			classid;		/* FORM_OBJECT: catalog of the objects */
	FmgrInfo	output;			/* FORM_OUTPUT */
	TypeCacheEntry *range;		/* FORM_RANGE */
	struct TypeForm *part;		/* array element, range bound, range */
	TupleDesc	tupdesc;		/* FORM_ROW */
	struct TypeForm **columns;	/* FORM_ROW: NULL if a column does not count */
	struct TypeForm *next;
} TypeForm;

/* Work space of one call site, shared by all groups of the query. */
typedef struct Work
{
	MemoryContext context;
	MemoryContext scratch;		/* for one name or text, then emptied */
	TypeForm   *types;
	TypeForm   *argument;
	uint64		key[2];
	uint64		state[4];		/* of the hash of the current row */
	Size		used;
	char		buffer[1024];	/* see end_row() for the size */
} Work;

typedef struct Sum
{
	uint64		low;
	uint64		high;
} Sum;

static void put_value(Work *work, TypeForm *type, Datum value, bool isnull);

PG_FUNCTION_INFO_V1(row_sum_add);
PG_FUNCTION_INFO_V1(row_sum_combine);
PG_FUNCTION_INFO_V1(row_sum_serialize);
PG_FUNCTION_INFO_V1(row_sum_deserialize);
PG_FUNCTION_INFO_V1(row_sum_final);
PG_FUNCTION_INFO_V1(add_two_sums);
PG_FUNCTION_INFO_V1(row_sum_source);
PG_FUNCTION_INFO_V1(lock_table);

#define ROTATE(x, bits)	(((x) << (bits)) | ((x) >> (64 - (bits))))

/* The round of SipHash, by Jean-Philippe Aumasson and Daniel J. Bernstein. */
static inline void
mix(uint64 *v, int rounds)
{
	while (rounds-- > 0)
	{
		v[0] += v[1];
		v[1] = ROTATE(v[1], 13) ^ v[0];
		v[0] = ROTATE(v[0], 32);
		v[2] += v[3];
		v[3] = ROTATE(v[3], 16) ^ v[2];
		v[0] += v[3];
		v[3] = ROTATE(v[3], 21) ^ v[0];
		v[2] += v[1];
		v[1] = ROTATE(v[1], 17) ^ v[2];
		v[2] = ROTATE(v[2], 32);
	}
}

static void
begin_row(Work *work)
{
	work->state[0] = work->key[0] ^ UINT64CONST(0x736f6d6570736575);
	work->state[1] = work->key[1] ^ UINT64CONST(0x646f72616e646f6d) ^ 0xee;
	work->state[2] = work->key[0] ^ UINT64CONST(0x6c7967656e657261);
	work->state[3] = work->key[1] ^ UINT64CONST(0x7465646279746573);
	work->used = 0;
}

/* Hash the first bytes of the buffer, in whole words. */
static void
absorb(Work *work, Size len)
{
	uint64		v[4];

	memcpy(v, work->state, sizeof(v));
	for (Size i = 0; i < len; i += sizeof(uint64))
	{
		uint64		word;

		memcpy(&word, work->buffer + i, sizeof(word));
		v[3] ^= word;
		mix(v, 2);
		v[0] ^= word;
	}
	memcpy(work->state, v, sizeof(v));
}

/* Add bytes to the form of the current row. */
static void
put(Work *work, const void *data, Size len)
{
	const char *next = data;

	while (len > sizeof(work->buffer) - work->used)
	{
		Size		part = sizeof(work->buffer) - work->used;

		memcpy(work->buffer + work->used, next, part);
		absorb(work, sizeof(work->buffer));
		work->used = 0;
		next += part;
		len -= part;
	}
	memcpy(work->buffer + work->used, next, len);
	work->used += len;
}

/*
 * The last word holds the bytes that are left, and in its highest byte the
 * length of the row modulo 256. The size of the buffer is a multiple of 256,
 * so what is in it now tells that length.
 */
static void
end_row(Work *work, uint64 *low, uint64 *high)
{
	uint64	   *v = work->state;
	Size		whole = work->used & ~(Size) 7;
	uint64		last = (uint64) work->used << 56;

	StaticAssertStmt(sizeof(work->buffer) % 256 == 0, "size of the buffer");

	absorb(work, whole);
	memcpy(&last, work->buffer + whole, work->used - whole);
	v[3] ^= last;
	mix(v, 2);
	v[0] ^= last;

	v[2] ^= 0xee;
	mix(v, 4);
	*low = v[0] ^ v[1] ^ v[2] ^ v[3];
	v[1] ^= 0xdd;
	mix(v, 4);
	*high = v[0] ^ v[1] ^ v[2] ^ v[3];
}

static void
put_mark(Work *work, uint8 mark)
{
	put(work, &mark, sizeof(mark));
}

static void
put_bytes(Work *work, const void *data, Size len)
{
	uint32		len32 = (uint32) len;

	put_mark(work, MARK_VALUE);
	put(work, &len32, sizeof(len32));
	put(work, data, len);
}

/*
 * Text counts in UTF-8. SQL_ASCII says nothing about the encoding, so there we
 * take the bytes. Some encodings have two codes for one character, and both
 * give the same UTF-8. A text that does not come back as it was counts by its
 * own bytes, or a changed one could have the same number.
 */
static void
put_text(Work *work, const char *data, Size len)
{
	int			encoding = GetDatabaseEncoding();

	if (encoding != PG_UTF8 && encoding != PG_SQL_ASCII)
	{
		char	   *utf8 = pg_server_to_any(data, (int) len, PG_UTF8);

		if (utf8 != data)
		{
			Size		utf8_len = strlen(utf8);
			bool		same = true;

			if (pg_database_encoding_max_length() > 1)
			{
				char	   *back = pg_any_to_server(utf8, (int) utf8_len, PG_UTF8);

				same = strlen(back) == len && memcmp(back, data, len) == 0;
				if (back != utf8)
					pfree(back);
			}
			if (same)
				put_bytes(work, utf8, utf8_len);
			else
			{
				uint32		number = (uint32) encoding;
				uint32		len32 = (uint32) len;

				put_mark(work, MARK_OWN_BYTES);
				put(work, &number, sizeof(number));
				put(work, &len32, sizeof(len32));
				put(work, data, len);
			}
			pfree(utf8);
			return;
		}
	}
	put_bytes(work, data, len);
}

/*
 * Releases before 9.1 knew only the long header, and pg_upgrade keeps it. A
 * restored dump has the short header wherever it fits. So we always use the
 * short one where it fits. The masks are those of numeric.c.
 */
static void
put_numeric(Work *work, struct varlena *value)
{
	const char *data = VARDATA_ANY(value);
	Size		len = VARSIZE_ANY_EXHDR(value);
	uint16		header = 0;
	int16		weight;
	uint32		len32;

	if (len >= sizeof(uint16))
		memcpy(&header, data, sizeof(header));
	if (len < 2 * sizeof(uint16) || (header & 0x8000) != 0)
	{
		put_bytes(work, data, len); /* short header, NaN or infinity */
		return;
	}
	memcpy(&weight, data + sizeof(header), sizeof(weight));
	if ((header & 0x3FFF) > 0x3F || weight > 0x3F || weight < -0x40)
	{
		put_bytes(work, data, len); /* needs the long header */
		return;
	}
	header = 0x8000 | ((header & 0x4000) ? 0x2000 : 0) | ((header & 0x3F) << 7) |
		(weight < 0 ? 0x0040 : 0) | (weight & 0x3F);
	len32 = (uint32) (len - sizeof(weight));
	put_mark(work, MARK_VALUE);
	put(work, &len32, sizeof(len32));
	put(work, &header, sizeof(header));
	put(work, data + 2 * sizeof(uint16), len - 2 * sizeof(uint16));
}

/*
 * Names and output functions must not depend on the settings of the session.
 * table_sums() has these settings already, so there it costs nothing. Returns
 * the level for AtEOXact_GUC(), or 0.
 */
static int
fix_settings(void)
{
	static const char *const settings[][2] = {
		{"search_path", "pg_catalog, pg_temp"},
		{"quote_all_identifiers", "on"},
		{"datestyle", "ISO, MDY"},
		{"intervalstyle", "postgres"},
		{"timezone", "UTC"},
		{"bytea_output", "hex"},
		{"extra_float_digits", "3"},
	};
	int			level;

	if (quote_all_identifiers && extra_float_digits == 3 &&
		DateStyle == USE_ISO_DATES && DateOrder == DATEORDER_MDY &&
		IntervalStyle == INTSTYLE_POSTGRES && bytea_output == BYTEA_OUTPUT_HEX &&
		strcmp(namespace_search_path, "pg_catalog, pg_temp") == 0 &&
		strcmp(pg_get_timezone_name(session_timezone), "UTC") == 0)
		return 0;

	level = NewGUCNestLevel();
	for (int i = 0; i < lengthof(settings); i++)
		(void) set_config_option(settings[i][0], settings[i][1], PGC_USERSET,
								 PGC_S_SESSION, GUC_ACTION_SAVE, true, 0, false);
	return level;
}

/* An OID differs between databases, the name of the object does not. */
static void
put_object(Work *work, Oid classid, Oid objid)
{
	char	   *name = NULL;
	MemoryContext oldcontext = MemoryContextSwitchTo(work->scratch);

	if (OidIsValid(objid))
	{
		ObjectAddress address;
		int			level = fix_settings();

		ObjectAddressSet(address, classid, objid);
		name = getObjectIdentity(&address, true);
		if (level > 0)
			AtEOXact_GUC(true, level);
	}
	if (name)
		put_text(work, name, strlen(name));
	else
	{
		put_mark(work, MARK_NO_OBJECT);
		put(work, &objid, sizeof(objid));
	}
	MemoryContextSwitchTo(oldcontext);
	MemoryContextReset(work->scratch);
}

static void
put_enum(Work *work, Oid value)
{
	HeapTuple	tuple = SearchSysCache1(ENUMOID, ObjectIdGetDatum(value));

	if (HeapTupleIsValid(tuple))
	{
		const char *label = NameStr(((Form_pg_enum) GETSTRUCT(tuple))->enumlabel);

		put_text(work, label, strlen(label));
		ReleaseSysCache(tuple);
	}
	else
	{
		put_mark(work, MARK_NO_OBJECT);
		put(work, &value, sizeof(value));
	}
}

/* Find or make the entry of a type. Domains count as their base type. */
static TypeForm *
type_form(Work *work, Oid typid, int32 typmod)
{
	MemoryContext oldcontext;
	TypeForm   *type;
	Oid			base;

	check_stack_depth();		/* calls itself for the types of the parts */

	for (type = work->types; type != NULL; type = type->next)
		if (type->typid == typid && type->typmod == typmod)
			return type;

	oldcontext = MemoryContextSwitchTo(work->context);
	type = palloc0(sizeof(TypeForm));
	type->typid = typid;
	type->typmod = typmod;
	base = getBaseType(typid);
	get_typlenbyvalalign(base, &type->typlen, &type->typbyval, &type->typalign);

	switch (base)
	{
		case BOOLOID:
		case CHAROID:
		case INT2OID:
		case INT4OID:
		case INT8OID:
		case OIDOID:
		case XIDOID:
		case CIDOID:
		case XID8OID:
		case TIDOID:
		case PG_LSNOID:
		case CASHOID:
		case DATEOID:
		case TIMEOID:
		case TIMETZOID:
		case TIMESTAMPOID:
		case TIMESTAMPTZOID:
		case INTERVALOID:
		case UUIDOID:
		case MACADDROID:
		case MACADDR8OID:
		case INETOID:
		case CIDROID:
		case BITOID:
		case VARBITOID:
		case BYTEAOID:
		case JSONBOID:			/* keys are sorted, numbers have the short header */
			type->form = FORM_BYTES;
			break;
		case TEXTOID:
		case VARCHAROID:
		case BPCHAROID:
		case JSONOID:
			type->form = FORM_TEXT;
			break;
		case NAMEOID:
			type->form = FORM_NAME;
			break;
		case FLOAT4OID:
			type->form = FORM_FLOAT4;
			break;
		case FLOAT8OID:
			type->form = FORM_FLOAT8;
			break;
		case NUMERICOID:
			type->form = FORM_NUMERIC;
			break;
		case REGPROCOID:
		case REGPROCEDUREOID:
			type->form = FORM_OBJECT;
			type->classid = ProcedureRelationId;
			break;
		case REGOPEROID:
		case REGOPERATOROID:
			type->form = FORM_OBJECT;
			type->classid = OperatorRelationId;
			break;
		case REGCLASSOID:
			type->form = FORM_OBJECT;
			type->classid = RelationRelationId;
			break;
		case REGCOLLATIONOID:
			type->form = FORM_OBJECT;
			type->classid = CollationRelationId;
			break;
		case REGTYPEOID:
			type->form = FORM_OBJECT;
			type->classid = TypeRelationId;
			break;
		case REGCONFIGOID:
			type->form = FORM_OBJECT;
			type->classid = TSConfigRelationId;
			break;
		case REGDICTIONARYOID:
			type->form = FORM_OBJECT;
			type->classid = TSDictionaryRelationId;
			break;
		case REGNAMESPACEOID:
			type->form = FORM_OBJECT;
			type->classid = NamespaceRelationId;
			break;
		case REGROLEOID:
			type->form = FORM_OBJECT;
			type->classid = AuthIdRelationId;
			break;
#ifdef REGDATABASEOID
		case REGDATABASEOID:
			type->form = FORM_OBJECT;
			type->classid = DatabaseRelationId;
			break;
#endif
		case ANYARRAYOID:		/* only in pg_statistic */
			type->form = FORM_ARRAY;
			break;
		case RECORDOID:
			type->form = FORM_ROW;
			break;
		default:
			switch (get_typtype(base))
			{
				case TYPTYPE_ENUM:
					type->form = FORM_ENUM;
					break;
				case TYPTYPE_COMPOSITE:
					type->form = FORM_ROW;
					break;
				case TYPTYPE_RANGE:
					type->form = FORM_RANGE;
					type->range = lookup_type_cache(base, TYPECACHE_RANGE_INFO);
					type->part = type_form(work, type->range->rngelemtype->type_id, -1);
					break;
				case TYPTYPE_MULTIRANGE:
					type->form = FORM_MULTIRANGE;
					type->range = lookup_type_cache(base, TYPECACHE_MULTIRANGE_INFO)->rngtype;
					type->part = type_form(work, type->range->type_id, -1);
					break;
				default:
					if (OidIsValid(get_element_type(base)))
						type->form = FORM_ARRAY;
					else
					{
						Oid			output;
						bool		isvarlena;

						getTypeOutputInfo(base, &output, &isvarlena);
						fmgr_info_cxt(output, &type->output, work->context);
						type->form = FORM_OUTPUT;
					}
			}
	}

	/* The type "record" alone has no columns, each value names its own. */
	if (type->form == FORM_ROW && (base != RECORDOID || typmod >= 0))
	{
		TupleDesc	tupdesc = lookup_rowtype_tupdesc(base, typmod);

		type->tupdesc = CreateTupleDescCopyConstr(tupdesc);
		type->columns = palloc0(tupdesc->natts * sizeof(TypeForm *));
		for (int i = 0; i < tupdesc->natts; i++)
		{
			Form_pg_attribute att = TupleDescAttr(tupdesc, i);

			if (att->attisdropped)
				continue;
#ifdef ATTRIBUTE_GENERATED_VIRTUAL
			/* Nothing is stored, the value is made while reading. */
			if (att->attgenerated == ATTRIBUTE_GENERATED_VIRTUAL)
				continue;
#endif
			type->columns[i] = type_form(work, att->atttypid, -1);
		}
		ReleaseTupleDesc(tupdesc);
	}

	type->next = work->types;
	work->types = type;
	MemoryContextSwitchTo(oldcontext);
	return type;
}

/*
 * The columns that are still there, numbered from 1. So a dropped column
 * leaves no trace, as after a restored dump.
 */
static void
put_row(Work *work, TypeForm *type, HeapTupleHeader row)
{
	Oid			typid = HeapTupleHeaderGetTypeId(row);
	int32		typmod = HeapTupleHeaderGetTypMod(row);
	uint16		number = 0;
	HeapTupleData tuple;
	Datum	   *values;
	bool	   *nulls;
	int			natts;

	if (type->typid != typid || type->typmod != typmod)
		type = type_form(work, typid, typmod);
	/* A C function can forget to register its row. Then nobody knows the columns. */
	if (type->tupdesc == NULL)
		ereport(ERROR,
				(errcode(ERRCODE_WRONG_OBJECT_TYPE),
				 errmsg("record type has not been registered")));

	natts = type->tupdesc->natts;
	values = palloc(natts * sizeof(Datum));
	nulls = palloc(natts * sizeof(bool));
	tuple.t_len = HeapTupleHeaderGetDatumLength(row);
	ItemPointerSetInvalid(&tuple.t_self);
	tuple.t_tableOid = InvalidOid;
	tuple.t_data = row;
	heap_deform_tuple(&tuple, type->tupdesc, values, nulls);

	put_mark(work, MARK_ROW);
	for (int i = 0; i < natts; i++)
	{
		if (type->columns[i] == NULL)
			continue;
		number++;
		put(work, &number, sizeof(number));
		put_value(work, type->columns[i], values[i], nulls[i]);
	}
	number = 0;
	put(work, &number, sizeof(number));
	pfree(values);
	pfree(nulls);
}

/*
 * The header of an array holds the OID of the element type, and maybe a null
 * bitmap although no element is NULL any more. Neither survives a dump.
 */
static void
put_array(Work *work, TypeForm *type, ArrayType *array)
{
	int32		ndim = ARR_NDIM(array);
	int			nitems = ArrayGetNItems(ndim, ARR_DIMS(array));
	uint8	   *bitmap = ARR_NULLBITMAP(array);
	char	   *item = ARR_DATA_PTR(array);
	char	   *end = (char *) array + VARSIZE(array);
	TypeForm   *element = type->part;

	if (element == NULL || element->typid != ARR_ELEMTYPE(array))
		element = type->part = type_form(work, ARR_ELEMTYPE(array), -1);

	put_mark(work, MARK_ARRAY);
	put(work, &ndim, sizeof(ndim));
	put(work, ARR_DIMS(array), ndim * sizeof(int));
	put(work, ARR_LBOUND(array), ndim * sizeof(int));
	for (int i = 0; i < nitems; i++)
	{
		Datum		value = (Datum) 0;

		CHECK_FOR_INTERRUPTS();
		if (bitmap && (bitmap[i / 8] & (1 << (i % 8))) == 0)
		{
			put_value(work, element, (Datum) 0, true);
			continue;
		}
		if (item < end)
		{
			value = fetch_att(item, element->typbyval, element->typlen);
			item = att_addlength_pointer(item, element->typlen, item);
		}
		else
			item = end + 1;
		if (item > end)
			ereport(ERROR,
					(errcode(ERRCODE_DATA_CORRUPTED),
					 errmsg("array ends before its last element")));
		put_value(work, element, value, false);
		item = (char *) att_align_nominal(item, element->typalign);
	}
}

static void
put_range(Work *work, TypeForm *type, RangeType *range)
{
	RangeBound	lower;
	RangeBound	upper;
	bool		empty;
	uint8		flags;

	if (type->range->type_id != RangeTypeGetOid(range))
		type = type_form(work, RangeTypeGetOid(range), -1);
	range_deserialize(type->range, range, &lower, &upper, &empty);

	if (empty)
		flags = 1;
	else
		flags = (lower.inclusive ? 2 : 0) | (upper.inclusive ? 4 : 0) |
			(lower.infinite ? 8 : 0) | (upper.infinite ? 16 : 0);
	put_mark(work, MARK_RANGE);
	put(work, &flags, sizeof(flags));
	if (!empty && !lower.infinite)
		put_value(work, type->part, lower.val, false);
	if (!empty && !upper.infinite)
		put_value(work, type->part, upper.val, false);
}

static void
put_multirange(Work *work, TypeForm *type, MultirangeType *multirange)
{
	RangeType **ranges;
	int32		count;

	if (type->typid != MultirangeTypeGetOid(multirange))
		type = type_form(work, MultirangeTypeGetOid(multirange), -1);
	multirange_deserialize(type->range, multirange, &count, &ranges);

	put_mark(work, MARK_MULTIRANGE);
	put(work, &count, sizeof(count));
	for (int i = 0; i < count; i++)
	{
		CHECK_FOR_INTERRUPTS();
		put_range(work, type->part, ranges[i]);
		pfree(ranges[i]);
	}
	if (count > 0)
		pfree(ranges);
}

/*
 * The executor frees memory only after a whole row, and one array in it can
 * hold millions of values. So each value gives back what it needed.
 */
static void
free_copy(void *copy, Datum value)
{
	if (copy != (void *) DatumGetPointer(value))
		pfree(copy);
}

static void
put_value(Work *work, TypeForm *type, Datum value, bool isnull)
{
	if (isnull)
	{
		put_mark(work, MARK_NULL);
		return;
	}
	check_stack_depth();

	switch (type->form)
	{
		case FORM_BYTES:
			if (type->typbyval)
				put_bytes(work, &value, type->typlen);	/* little-endian */
			else if (type->typlen > 0)
				put_bytes(work, DatumGetPointer(value), type->typlen);
			else
			{
				struct varlena *bytes = PG_DETOAST_DATUM_PACKED(value);

				put_bytes(work, VARDATA_ANY(bytes), VARSIZE_ANY_EXHDR(bytes));
				free_copy(bytes, value);
			}
			break;
		case FORM_TEXT:
			{
				struct varlena *bytes = PG_DETOAST_DATUM_PACKED(value);

				put_text(work, VARDATA_ANY(bytes), VARSIZE_ANY_EXHDR(bytes));
				free_copy(bytes, value);
				break;
			}
		case FORM_NAME:
			put_text(work, NameStr(*DatumGetName(value)),
					 strnlen(NameStr(*DatumGetName(value)), NAMEDATALEN));
			break;
		case FORM_FLOAT4:
			{
				float4		number = DatumGetFloat4(value);

				/* A calculation leaves other bits in a NaN than the word "NaN" does. */
				if (isnan(number))
					number = get_float4_nan();
				put_bytes(work, &number, sizeof(number));
				break;
			}
		case FORM_FLOAT8:
			{
				float8		number = DatumGetFloat8(value);

				if (isnan(number))
					number = get_float8_nan();
				put_bytes(work, &number, sizeof(number));
				break;
			}
		case FORM_NUMERIC:
			{
				struct varlena *number = PG_DETOAST_DATUM_PACKED(value);

				put_numeric(work, number);
				free_copy(number, value);
				break;
			}
		case FORM_ENUM:
			put_enum(work, DatumGetObjectId(value));
			break;
		case FORM_OBJECT:
			put_object(work, type->classid, DatumGetObjectId(value));
			break;
		case FORM_ARRAY:
			{
				ArrayType  *array = DatumGetArrayTypeP(value);

				put_array(work, type, array);
				free_copy(array, value);
				break;
			}
		case FORM_ROW:
			{
				HeapTupleHeader row = DatumGetHeapTupleHeader(value);

				put_row(work, type, row);
				free_copy(row, value);
				break;
			}
		case FORM_RANGE:
			{
				RangeType  *range = DatumGetRangeTypeP(value);

				put_range(work, type, range);
				free_copy(range, value);
				break;
			}
		case FORM_MULTIRANGE:
			{
				MultirangeType *multirange = DatumGetMultirangeTypeP(value);

				put_multirange(work, type, multirange);
				free_copy(multirange, value);
				break;
			}
		case FORM_OUTPUT:
			{
				MemoryContext oldcontext = MemoryContextSwitchTo(work->scratch);
				int			level = fix_settings();
				char	   *text = OutputFunctionCall(&type->output, value);

				if (level > 0)
					AtEOXact_GUC(true, level);
				put_text(work, text, strlen(text));
				MemoryContextSwitchTo(oldcontext);
				MemoryContextReset(work->scratch);
				break;
			}
	}
}

static void
add(Sum *sum, uint64 low, uint64 high)
{
	sum->low += low;
	sum->high += high + (sum->low < low ? 1 : 0);
}

static Sum *
new_sum(FunctionCallInfo fcinfo)
{
	MemoryContext context;

	if (!AggCheckCallContext(fcinfo, &context))
		elog(ERROR, "function of row_sum called outside of an aggregate");
	return MemoryContextAllocZero(context, sizeof(Sum));
}

/* The transition function. What it allocates per row is freed by the executor. */
Datum
row_sum_add(PG_FUNCTION_ARGS)
{
	Sum		   *sum = PG_ARGISNULL(0) ? new_sum(fcinfo) : (Sum *) PG_GETARG_POINTER(0);
	Work	   *work = fcinfo->flinfo->fn_extra;
	uint64		low;
	uint64		high;

	if (work == NULL)
	{
		MemoryContext context = fcinfo->flinfo->fn_mcxt;

		work = MemoryContextAllocZero(context, sizeof(Work));
		work->context = context;
		work->scratch = AllocSetContextCreate(context, "row_sum", ALLOCSET_DEFAULT_SIZES);
		work->argument = type_form(work, get_fn_expr_argtype(fcinfo->flinfo, 1), -1);
		fcinfo->flinfo->fn_extra = work;
	}

	/* Without a key it is zero. */
	if (PG_NARGS() > 2 && !PG_ARGISNULL(2))
		memcpy(work->key, PG_GETARG_UUID_P(2)->data, sizeof(work->key));
	else
		memset(work->key, 0, sizeof(work->key));

	begin_row(work);
	put_value(work, work->argument, PG_ARGISNULL(1) ? (Datum) 0 : PG_GETARG_DATUM(1),
			  PG_ARGISNULL(1));
	end_row(work, &low, &high);
	add(sum, low, high);
	PG_RETURN_POINTER(sum);
}

Datum
row_sum_combine(PG_FUNCTION_ARGS)
{
	Sum		   *sum = PG_ARGISNULL(0) ? new_sum(fcinfo) : (Sum *) PG_GETARG_POINTER(0);

	if (!PG_ARGISNULL(1))
	{
		Sum		   *other = (Sum *) PG_GETARG_POINTER(1);

		add(sum, other->low, other->high);
	}
	PG_RETURN_POINTER(sum);
}

Datum
row_sum_serialize(PG_FUNCTION_ARGS)
{
	bytea	   *result = palloc(VARHDRSZ + sizeof(Sum));

	SET_VARSIZE(result, VARHDRSZ + sizeof(Sum));
	memcpy(VARDATA(result), PG_GETARG_POINTER(0), sizeof(Sum));
	PG_RETURN_BYTEA_P(result);
}

Datum
row_sum_deserialize(PG_FUNCTION_ARGS)
{
	bytea	   *bytes = PG_GETARG_BYTEA_PP(0);
	Sum		   *sum = palloc(sizeof(Sum));

	if (VARSIZE_ANY_EXHDR(bytes) != sizeof(Sum))
		elog(ERROR, "invalid state of row_sum");
	memcpy(sum, VARDATA_ANY(bytes), sizeof(Sum));
	PG_RETURN_POINTER(sum);
}

static Datum
sum_to_text(const Sum *sum)
{
	return CStringGetTextDatum(psprintf("%08x%08x%08x%08x",
										(uint32) (sum->high >> 32), (uint32) sum->high,
										(uint32) (sum->low >> 32), (uint32) sum->low));
}

/* No rows give the number 0, not NULL, so that two empty tables are equal. */
Datum
row_sum_final(PG_FUNCTION_ARGS)
{
	Sum			zero = {0, 0};

	return sum_to_text(PG_ARGISNULL(0) ? &zero : (Sum *) PG_GETARG_POINTER(0));
}

static Sum
text_to_sum(text *value)
{
	char	   *digits = text_to_cstring(value);
	Sum			sum = {0, 0};

	if (strlen(digits) != 32 || strspn(digits, "0123456789abcdef") != 32)
		ereport(ERROR,
				(errcode(ERRCODE_INVALID_TEXT_REPRESENTATION),
				 errmsg("not a sum of rows: \"%s\"", digits)));
	for (int i = 0; i < 32; i++)
	{
		uint64		digit = digits[i] <= '9' ? digits[i] - '0' : digits[i] - 'a' + 10;

		sum.high = (sum.high << 4) | (sum.low >> 60);
		sum.low = (sum.low << 4) | digit;
	}
	return sum;
}

Datum
add_two_sums(PG_FUNCTION_ARGS)
{
	Sum			sum = text_to_sum(PG_GETARG_TEXT_PP(0));
	Sum			other = text_to_sum(PG_GETARG_TEXT_PP(1));

	add(&sum, other.low, other.high);
	return sum_to_text(&sum);
}

/*
 * The table that the query has read. A query can only name its table, and no
 * lock on the table keeps the name of its schema from going to another one.
 */
Datum
row_sum_source(PG_FUNCTION_ARGS)
{
	ListCell   *cell;

	if (AggCheckCallContext(fcinfo, NULL) != AGG_CONTEXT_AGGREGATE)
		elog(ERROR, "row_sum_source called in non-aggregate context");
	foreach(cell, ((AggState *) fcinfo->context)->ss.ps.state->es_range_table)
	{
		RangeTblEntry *entry = lfirst_node(RangeTblEntry, cell);

		if (entry->rtekind == RTE_RELATION)
			PG_RETURN_OID(entry->relid);
	}
	PG_RETURN_NULL();
}

/*
 * Like LOCK TABLE IN ACCESS SHARE MODE, but with an OID, so it cannot lock
 * another table that got the name in the meantime. Then gives name, file and
 * columns as they are under the lock, or NULLs if the table is gone.
 */
Datum
lock_table(PG_FUNCTION_ARGS)
{
	Oid			relid = PG_GETARG_OID(0);
	bool		missing = false;
	AclResult	allowed = pg_class_aclcheck_ext(relid, GetUserId(), ACL_SELECT, &missing);
	Relation	rel = NULL;
	TupleDesc	tupdesc;
	Datum		values[3] = {0};
	bool		nulls[3] = {true, true, true};

	if (get_call_result_type(fcinfo, NULL, &tupdesc) != TYPEFUNC_COMPOSITE)
		elog(ERROR, "return type must be a row type");
	if (!missing)
	{
		if (allowed != ACLCHECK_OK)
			aclcheck_error(allowed, OBJECT_TABLE, get_rel_name(relid));
		rel = try_relation_open(relid, AccessShareLock);
	}
	if (rel)
	{
		char	   *schema = get_namespace_name(RelationGetNamespace(rel));
		StringInfoData columns;

		/* Rows that a policy hides are an error now and not after hours. */
		(void) check_enable_rls(relid, InvalidOid, false);

		initStringInfo(&columns);
		for (int i = 0; i < RelationGetNumberOfAttributes(rel); i++)
		{
			Form_pg_attribute column = TupleDescAttr(RelationGetDescr(rel), i);

			appendStringInfo(&columns, "%s%s %u", i > 0 ? ", " : "",
							 quote_identifier(NameStr(column->attname)), column->atttypid);
		}
		values[0] = CStringGetTextDatum(quote_qualified_identifier(schema, RelationGetRelationName(rel)));
		values[1] = ObjectIdGetDatum(rel->rd_rel->relfilenode);
		values[2] = CStringGetTextDatum(columns.data);
		nulls[0] = nulls[1] = false;
		nulls[2] = columns.len == 0;
		relation_close(rel, NoLock);	/* the lock stays until the end of the transaction */
	}
	PG_RETURN_DATUM(HeapTupleGetDatum(heap_form_tuple(BlessTupleDesc(tupdesc), values, nulls)));
}
