"""Read-only smoke operations against an explicitly designated test resource."""
import argparse
import base64
from datetime import datetime, timezone
import getpass
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from redshift_plugin.service import Service
from redshift_plugin.config import PluginError
from redshift_plugin.operations import Operation
from redshift_plugin.rpc import safe_error


TYPE_PROBE = """
SELECT n,
       CAST('12345678901234567890.123456789012345678' AS DECIMAL(38,18)),
       CAST(9007199254740993 AS BIGINT),
       CAST(NULL AS VARCHAR(16)), CAST('' AS VARCHAR(16)),
       CAST('NULL' AS VARCHAR(16)), TRUE
FROM (SELECT 1 AS n UNION ALL SELECT 2 UNION ALL SELECT 3) AS probe
ORDER BY n
"""

EXTENDED_TYPE_PROBE = """
SELECT FROM_HEX('00ff') AS binary_value,
       TIMESTAMPTZ '2025-01-02 04:04:05.123456+01:00' AS zoned_value,
       JSON_PARSE('{"items":[{"ok":true},null]}') AS nested_value,
       geo AS geometry_value, ST_AsHexEWKB(geo) AS geometry_reference
FROM (SELECT ST_GeomFromText('POINT(1 2)', 4326) AS geo) AS probe
"""


def binary_bytes(text):
    if text.startswith("base64:"):
        return base64.b64decode(text.removeprefix("base64:"), validate=True)
    return bytes.fromhex(text)


def verify(service, params, schema, table):
    def call(method, **arguments):
        return service.handle(method, {"params": params, **arguments}, Operation(60))

    call("test_connection")
    print("Connection probe: passed")
    for method in ("get_databases", "get_schemas", "get_tables", "get_views", "get_routines"):
        result = call(method, schema=schema)
        if not isinstance(result, list):
            raise PluginError(f"{method} returned invalid metadata")
        if method == "get_schemas" and schema not in result:
            raise PluginError("The designated schema is not visible to this database identity")
        print(f"{method}: passed ({len(result)} entries)")
    if table:
        columns = call("get_columns", schema=schema, table=table)
        if not columns or any(not column.get("data_type") for column in columns):
            raise PluginError("The designated test table did not return typed columns")
        print(f"get_columns: passed ({len(columns)} typed columns)")
    else:
        print("get_columns: skipped (supply --table to verify a designated table)")

    first = call("execute_query", query=TYPE_PROBE, page=1, limit=1)
    if first["truncated"] or first["pagination"]["total_rows"] != 3:
        raise PluginError("The type probe did not retain all three test rows")
    for page in (1, 2, 3):
        result = first if page == 1 else call(
            "execute_query", query=TYPE_PROBE, page=page, limit=1,
            execution_id=first["execution_id"],
        )
        expected = [page, "12345678901234567890.123456789012345678",
                    "9007199254740993", None, "", "NULL", True]
        if (result["rows"] != [expected] or result["rows"][0][-1] is not True
                or result["pagination"]["has_more"] != (page < 3)):
            raise PluginError(f"Result type or pagination mismatch on page {page}")
    print("Exact DECIMAL, BIGINT, NULL, empty text, literal NULL and Boolean across three pages: passed")

    extended = call("execute_query", query=EXTENDED_TYPE_PROBE, page=1, limit=1)
    if extended["truncated"] or len(extended["rows"]) != 1:
        raise PluginError("Expected one complete row in the extended type probe")
    try:
        binary, zoned, nested, geometry, reference = extended["rows"][0]
        if (
            binary_bytes(binary) != b"\x00\xff"
            or datetime.fromisoformat(zoned) != datetime(2025, 1, 2, 3, 4, 5, 123456, timezone.utc)
            or json.loads(nested) != {"items": [{"ok": True}, None]}
            or not reference
            or binary_bytes(geometry) != bytes.fromhex(reference)
        ):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise PluginError("VARBYTE, TIMESTAMPTZ, SUPER or native GEOMETRY fidelity check failed") from None
    print("VARBYTE, TIMESTAMPTZ, nested SUPER and native GEOMETRY: passed")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--config',required=True,type=Path)
    parser.add_argument('--confirm-test-resource',action='store_true',required=True)
    parser.add_argument('--prompt-password',action='store_true')
    parser.add_argument('--schema', default='public')
    parser.add_argument('--table', help='Optional authorized table for typed column discovery')
    args=parser.parse_args()
    params=json.loads(args.config.read_text())
    extra=params.setdefault('extra',{})
    forbidden={'password','access_key_id','secret_access_key','session_token'}
    if params.get('connection_uri') or any(extra.get(key) or params.get(key) for key in forbidden):
        parser.error('Do not store credentials in the config file; use a named profile or --prompt-password')
    if args.prompt_password:
        extra['password']=getpass.getpass('Designated test database password: ')
    service=Service()
    try:
        verify(service, params, args.schema, args.table)
    except Exception as error:
        print(safe_error(error)['message'],file=sys.stderr)
        return 1
    finally:
        service.close()
    return 0


if __name__=='__main__':
    raise SystemExit(main())
