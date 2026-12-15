"""Redshift explorer metadata shared by Direct SQL and the Data API."""
import json
import re

from .backends import identifier
from .config import PluginError


VIEW_TYPES = "'VIEW','MATERIALIZED VIEW','EXTERNAL VIEW'"
LOCAL_TABLE_TYPES = {"TABLE", "BASE TABLE", "SHARED TABLE"}
TYPE = r"[A-Za-z_][A-Za-z_0-9]*(?:\s+[A-Za-z_][A-Za-z_0-9]*)*(?:\s*\(\d+(?:\s*,\s*\d+)?\))?"
SIGNATURE = re.compile(rf"(?:{TYPE}(?:\s*,\s*{TYPE})*)?")


def literal(text):
    # Keep backslashes outside string literals regardless of server escape settings.
    pieces = str(text).split("\\")
    return "(" + " || CHR(92) || ".join("'" + piece.replace("'", "''") + "'" for piece in pieces) + ")"


def column_info(row, primary=None):
    name, data_type, nullable, default_value, comment = row
    return dict(name=name, data_type=data_type, is_nullable=str(nullable).upper() == "YES",
                default_value=default_value, is_pk=name in (primary or ()), is_auto_increment=False,
                comment=comment)


def column_keys(rows, qualified):
    return {row[4] for row in rows(f"SHOW CONSTRAINTS PRIMARY KEYS FROM TABLE {qualified}")}


def foreign_keys(rows, qualified, database):
    keys = []
    for row in rows(f"SHOW CONSTRAINTS FOREIGN KEYS FROM TABLE {qualified}"):
        # Tabularis foreign keys carry a schema but cannot navigate to another database.
        if row[0] == database:
            keys.append(dict(name=row[9], column_name=row[7], ref_table=row[2],
                             ref_column=row[3], ref_schema=row[1], seq_in_fk=int(row[8]),
                             on_update=row[11] or None, on_delete=row[12] or None))
    return sorted(keys, key=lambda key: (key["name"], key["seq_in_fk"]))


def definition(rows, command):
    values = rows(command)
    if len(values) != 1 or not values[0] or not isinstance(values[0][0], str) or not values[0][0].strip():
        raise PluginError("Redshift did not return a visible definition for the selected object")
    return values[0][0]


def routines(rows, db, schema, name=None):
    qualifier = "" if name is None else f" AND function_name={literal(name)}"
    records = rows(
        "SELECT function_name, schema_name, function_type, argument_type "
        "FROM svv_redshift_functions "
        f"WHERE database_name={db} AND schema_name={schema}{qualifier} "
        "ORDER BY function_name, function_type, argument_type"
    )
    return [
        dict(name=name, schema=namespace,
             routine_type="PROCEDURE" if kind.strip().upper() == "STORED PROCEDURE" else "FUNCTION",
             identity_args=arguments or "")
        for name, namespace, kind, arguments in records
    ]


def routine_details(rows, entry, method, params, db, namespace):
    name = params.get("routine_name")
    if not isinstance(name, str) or not name:
        raise PluginError("A routine name is required", -32602)
    matches = routines(rows, db, literal(namespace), name)
    signature, requested_type = params.get("identity_args"), params.get("routine_type")
    selected = [item for item in matches
                if (signature is None or item["identity_args"] == signature)
                and (requested_type is None or item["routine_type"] == requested_type)]
    if len(selected) != 1:
        raise PluginError("Select one visible Redshift routine overload")
    routine = selected[0]
    arguments = routine["identity_args"]
    if not SIGNATURE.fullmatch(arguments):
        raise PluginError("This Redshift routine signature cannot be represented safely")
    kind = routine["routine_type"]
    qualified = f"{identifier(namespace)}.{identifier(name)}"
    if method == "get_routine_parameters":
        database = identifier(entry.config.get("database"))
        return [dict(name=row[3] or "", ordinal_position=int(row[4]), mode=row[5], data_type=row[6])
                for row in rows(f"SHOW PARAMETERS OF {kind} {database}.{qualified}({arguments})")]
    if kind == "PROCEDURE":
        return definition(rows, f"SHOW PROCEDURE {qualified}({arguments})")
    return definition(rows,
                      "SELECT pg_get_functiondef(p.oid) FROM pg_catalog.pg_proc p "
                      "JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace "
                      f"WHERE n.nspname={literal(namespace)} AND p.proname={literal(name)} "
                      f"AND oidvectortypes(p.proargtypes)={literal(arguments)}")


def metadata(entry, method, params, operation):
    if method == "get_indexes":
        return []
    database = entry.config.get("database")
    namespace = params.get("schema") or "public"
    name = params.get("table") or params.get("view_name") or ""
    db, schema, table = map(literal, (database, namespace, name))
    qualified = f"{identifier(database)}.{identifier(namespace)}"
    table_filter = f"database_name={db} AND schema_name={schema}"

    def rows(sql):
        execute = getattr(entry.client, "execute_catalog", entry.client.execute)
        result = execute(sql, operation)
        if result.truncated:
            raise PluginError("Metadata exceeds configured result limits; increase max_rows/max_bytes")
        return result.rows

    def tables(fields, condition):
        return rows(f"SELECT {fields} FROM svv_all_tables WHERE {table_filter} AND {condition} ORDER BY table_name")

    if method == "get_databases":
        return [row[0] for row in rows("SELECT database_name FROM svv_redshift_databases ORDER BY database_name")]
    if method == "get_schemas":
        return [row[0] for row in rows(f"SELECT schema_name FROM svv_all_schemas WHERE database_name={db} ORDER BY schema_name")]
    if method == "get_routines":
        return routines(rows, db, schema)
    if method in ("get_routine_parameters", "get_routine_definition"):
        return routine_details(rows, entry, method, params, db, namespace)
    if method in ("get_tables", "get_views"):
        operator = "IN" if method == "get_views" else "NOT IN"
        return [dict(name=row[0], schema=row[1], comment=row[2]) for row in
                tables("table_name,schema_name,remarks", f"UPPER(table_type) {operator} ({VIEW_TYPES})")]
    if method == "get_view_definition":
        return definition(rows, f"SHOW VIEW {identifier(namespace)}.{identifier(name)}")
    if method == "get_table_ddl":
        kind = tables("table_type", f"table_name={table}")
        if not kind:
            raise PluginError("The Redshift table is unavailable to the current user")
        command = "SHOW EXTERNAL TABLE" if "EXTERNAL" in kind[0][0].upper() else "SHOW TABLE"
        return definition(rows, f"{command} {identifier(namespace)}.{identifier(name)}")

    if method in ("get_columns", "get_view_columns", "get_foreign_keys"):
        primary = set()
        if method != "get_view_columns":
            kind = tables("table_type", f"table_name={table}")
            if kind and str(kind[0][0]).upper() in LOCAL_TABLE_TYPES:
                target = f"{qualified}.{identifier(name)}"
                if method == "get_foreign_keys":
                    return foreign_keys(rows, target, database)
                primary = column_keys(rows, target)
        if method == "get_foreign_keys":
            return []
        return [column_info(row, primary) for row in rows(
            "SELECT column_name,data_type,is_nullable,column_default,remarks FROM svv_all_columns "
            f"WHERE {table_filter} AND table_name={table} ORDER BY ordinal_position"
        )]

    if method == "get_all_foreign_keys_batch":
        names = tables("table_name", "UPPER(table_type) IN ('TABLE','BASE TABLE','SHARED TABLE')")
        result = {name: foreign_keys(rows, f"{qualified}.{identifier(name)}", database) for name, in names}
    else:
        catalog = rows(
            "SELECT t.table_name,t.table_type,c.column_name,c.data_type,c.is_nullable,c.column_default,c.remarks "
            "FROM svv_all_tables t LEFT JOIN svv_all_columns c "
            "ON c.database_name=t.database_name AND c.schema_name=t.schema_name AND c.table_name=t.table_name "
            f"WHERE t.database_name={db} AND t.schema_name={schema} AND UPPER(t.table_type) NOT IN ({VIEW_TYPES}) "
            "ORDER BY t.table_name,c.ordinal_position"
        )
        grouped = {}
        for table_name, kind, *row in catalog:
            grouped.setdefault(table_name, (kind, []))[1].append(row)
        columns, relations = {}, {}
        for table_name, (kind, records) in grouped.items():
            operation.check()
            target = f"{qualified}.{identifier(table_name)}"
            has_local_keys = str(kind).upper() in LOCAL_TABLE_TYPES and records[0][0] is not None
            primary = column_keys(rows, target) if has_local_keys else set()
            columns[table_name] = [column_info(row, primary) for row in records if row[0] is not None]
            if method == "get_schema_snapshot":
                relations[table_name] = foreign_keys(rows, target, database) if has_local_keys else []
        result = columns if method == "get_all_columns_batch" else [
            dict(name=table_name, columns=data, foreign_keys=relations[table_name])
            for table_name, data in columns.items()
        ]
    if len(json.dumps(result, ensure_ascii=False).encode()) > entry.config.get("max_bytes"):
        raise PluginError("Schema snapshot exceeds configured result limits")
    return result
