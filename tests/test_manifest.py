import json
from pathlib import Path
import jsonschema


def test_registry_manifest():
    root=Path(__file__).resolve().parents[1]
    manifest=json.loads((root/'.tabularium').read_text())
    schema=json.loads((root/'docs/reference/registry-driver.schema.json').read_text())
    errors=list(jsonschema.Draft202012Validator(schema).iter_errors(manifest))
    assert not errors, [e.message for e in errors]
    assert manifest['id']=='amazon-redshift'
    assert manifest['default_port']==5439
    assert manifest['capabilities']['identifier_quote']=='"'
    assert manifest['capabilities']['sql_dialect']=='postgres'
    # The registry advertises ranges, but the actual host gate parses a plain Version.
    assert manifest['min_runtime_version']=='0.36.0'
    for flag in ['readonly','read_only_queries','manage_tables','query_timeout','explain','table_copy']:
        assert manifest['capabilities'][flag] is False
    for flag in ['server_sessions', 'server_session_cancel', 'server_session_blocking_chains']:
        assert manifest['capabilities'][flag] is True
