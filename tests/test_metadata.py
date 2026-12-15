from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from threading import Event

import pytest
from redshift_plugin.backends import identifier
from redshift_plugin.catalog_store import CatalogStore
from redshift_plugin.service import CATALOG_IDENTITY_SQL, Service, literal
from redshift_plugin.results import Result
from redshift_plugin.operations import Operation
from redshift_plugin.config import PluginError
from scripts.live_test import EXTENDED_TYPE_PROBE, TYPE_PROBE, verify


class Catalog:
    in_transaction=False
    def __init__(self,config): self.config=config
    def close(self): pass
    def execute(self,sql,operation,schema=None):
        if 'svv_redshift_databases' in sql: return Result(rows=[['dev']])
        if 'svv_all_schemas' in sql: return Result(rows=[['public']])
        if 'LEFT JOIN svv_all_columns' in sql:
            return Result(rows=[
                ['orders', 'TABLE', 'amount', 'numeric', 'YES', None, 'Exact decimal'],
                ['restricted', 'TABLE', None, None, None, None, None],
            ])
        if sql.startswith('SHOW CONSTRAINTS'):
            return Result()
        if 'svv_all_tables' in sql: return Result(rows=[['orders','public','Fixture']])
        if 'svv_redshift_functions' in sql:
            assert "database_name=('dev')" in sql and "schema_name=('public')" in sql
            return Result(rows=[
                ["refresh", "public", "STORED PROCEDURE", None],
                ["total", "public", "REGULAR FUNCTION", "integer"],
                ["total", "public", "REGULAR FUNCTION", "numeric"],
            ])
        if 'svv_all_columns' in sql:
            assert "table_name=('orders')" in sql
            return Result(rows=[['amount','numeric','YES',None,'Exact decimal']])
        raise AssertionError('Unexpected metadata SQL')


def clear_catalog(service, connection_id):
    return service.handle("extension", {
        "method": "redshift_clear_schema_cache",
        "args": {"connection_id": connection_id},
        "context": {"plugin_id": "amazon-redshift", "scope": "account-setup"},
        "secrets": {},
    }, Operation(10))


def test_clear_schema_cache_scopes_persistent_and_memory_entries(tmp_path, direct_params):
    schemas = {}
    queries = []

    class DynamicCatalog(Catalog):
        def execute(self, sql, operation, schema=None):
            owner = self.config.connection_id
            queries.append(owner)
            if sql == CATALOG_IDENTITY_SQL:
                return Result(rows=[["372c7dc5-6dca-4141-8807-2498d7e22045", "dev", "fixture", 100]])
            return Result(rows=[[schemas.get(owner, "old")]])

    store = CatalogStore(tmp_path / "catalog.sqlite3")
    service = Service(DynamicCatalog, store)
    owner = direct_params["connection_id"]
    other = dict(direct_params, connection_id="other-connection")

    def discover(params, driver):
        return driver.handle("get_schemas", {"params": params}, Operation(10))

    try:
        assert discover(direct_params, service) == ["old"]
        assert discover(other, service) == ["old"]
        schemas.update({owner: "new", other["connection_id"]: "new"})

        before = queries.copy()
        assert clear_catalog(service, owner) == {"cleared": True}
        assert queries == before
        assert discover(other, service) == ["old"]
        assert queries == before
        with store.connect() as db:
            assert db.execute("SELECT owner FROM snapshot").fetchall() == [("other-connection",)]

        assert discover(direct_params, service) == ["new"]
        reopened = Service(DynamicCatalog, store)
        try:
            assert discover(other, reopened) == ["old"]
            assert discover(direct_params, reopened) == ["new"]
        finally:
            reopened.close()
    finally:
        service.close()


@pytest.mark.parametrize("concurrent_process", [False, True])
@pytest.mark.parametrize("paused_during", ["identity", "discovery"])
def test_clear_schema_cache_fences_in_flight_discovery(tmp_path, direct_params, concurrent_process, paused_during):
    entered, proceed = Event(), Event()
    schemas = ["old"]

    class SlowCatalog(Catalog):
        def execute(self, sql, operation, schema=None):
            phase = "identity" if sql == CATALOG_IDENTITY_SQL else "discovery"
            row = (["372c7dc5-6dca-4141-8807-2498d7e22045", "dev", "fixture", 100]
                   if phase == "identity" else [schemas[0]])
            if not entered.is_set() and phase == paused_during:
                entered.set()
                assert proceed.wait(5)
            return Result(rows=[row])

    store = CatalogStore(tmp_path / "catalog.sqlite3")
    service = Service(SlowCatalog, store)
    invalidator = Service(catalog_store=CatalogStore(store.path)) if concurrent_process else service

    def discover():
        return service.handle("get_schemas", {"params": direct_params}, Operation(10))

    try:
        with ThreadPoolExecutor() as pool:
            result = pool.submit(discover)
            try:
                assert entered.wait(5)
                assert clear_catalog(invalidator, direct_params["connection_id"]) == {"cleared": True}
            finally:
                proceed.set()
            assert result.result(timeout=5) == ["old"]

        with store.connect() as db:
            assert db.execute("SELECT owner FROM snapshot").fetchall() == []
        assert not service.catalog_cache
        schemas[0] = "new"
        assert discover() == ["new"]
    finally:
        service.close()
        if concurrent_process:
            invalidator.close()


def test_clear_schema_cache_reports_unwritable_persistent_store(tmp_path):
    path = tmp_path / "catalog.sqlite3"
    path.write_text("invalid database")
    service = Service(catalog_store=CatalogStore(path))
    try:
        with pytest.raises(PluginError, match="Could not clear"):
            clear_catalog(service, "connection")
    finally:
        service.close()


def test_standard_metadata_and_view_name_contract(direct_params):
    service=Service(Catalog)
    def call(method,**kwargs):
        return service.handle(method,dict(params=direct_params,schema='public',**kwargs),Operation(10))
    assert call('get_databases')==['dev']
    assert call('get_schemas')==['public']
    assert call('get_tables')[0]['name']=='orders'
    assert call('get_views')[0]['name']=='orders'
    columns=call('get_view_columns',view_name='orders')
    assert columns[0]['data_type']=='numeric' and columns[0]['is_nullable']
    snapshot = call('get_schema_snapshot')
    assert snapshot == [
        {'name': 'orders', 'columns': columns, 'foreign_keys': []},
        {'name': 'restricted', 'columns': [], 'foreign_keys': []},
    ]
    assert call('get_all_columns_batch') == {'orders': columns, 'restricted': []}
    service.close()


def test_metadata_truncation_fails_loudly(direct_params):
    class Truncated(Catalog):
        def execute(self,*args,**kwargs): return Result(rows=[['dev']],truncated=True)
    service=Service(Truncated)
    with pytest.raises(PluginError,match='Metadata exceeds'):
        service.handle('get_databases',dict(params=direct_params),Operation(10))
    service.close()


@pytest.mark.parametrize("fixture_name", ["direct_params", "api_params"])
def test_routine_discovery_preserves_overload_signatures(request, fixture_name):
    service = Service(Catalog)
    try:
        params = request.getfixturevalue(fixture_name)
        routines = service.handle("get_routines", {"params": params, "schema": "public"}, Operation(10))
        assert [(routine["name"], routine["routine_type"], routine["identity_args"]) for routine in routines] == [
            ("refresh", "PROCEDURE", ""),
            ("total", "FUNCTION", "integer"),
            ("total", "FUNCTION", "numeric"),
        ]
    finally:
        service.close()


def test_catalog_literals_do_not_depend_on_backslash_escape_mode():
    assert literal("a\\'b") == "('a' || CHR(92) || '''b')"


@pytest.mark.parametrize(("name", "quoted"), [
    ("select", '"select"'),
    ('Sales "2026"', '"Sales ""2026"""'),
    ("地域", '"地域"'),
])
def test_quoted_redshift_identifiers(name, quoted):
    assert identifier(name) == quoted


def test_ssm_catalog_reuses_metadata_after_port_change_and_isolates_identity(direct_params):
    probes = []
    catalog_reads = []
    active_sessions = set()
    namespace = "372c7dc5-6dca-4141-8807-2498d7e22045"
    identity = [namespace, "dev", "fixture", 100]
    reachable = True

    class ForwardedCatalog(Catalog):
        def __init__(self, config):
            super().__init__(config)
            active_sessions.add(self)

        def close(self):
            active_sessions.remove(self)

        def execute(self, sql, operation, schema=None):
            port = self.config.get("port")
            if sql == CATALOG_IDENTITY_SQL:
                probes.append(port)
                if not reachable:
                    raise PluginError("Fixture target is unreachable")
                return Result(rows=[identity.copy()])
            if "svv_all_schemas" in sql:
                catalog_reads.append(port)
                return Result(rows=[[f"schema_{len(catalog_reads)}"]])
            return super().execute(sql, operation, schema)

    service = Service(ForwardedCatalog)
    forwarded = dict(
        direct_params, host="127.0.0.1", ssm_target="fixture",
        extra=dict(direct_params["extra"], tls="verify-ca"),
    )
    try:
        def get_schemas(port=52601, **overrides):
            params = {**forwarded, "port": port, **overrides}
            result = service.handle("get_schemas", {"params": params}, Operation(10))
            assert not active_sessions and not service.sessions
            return result

        assert get_schemas(52600) == ["schema_1"]
        assert get_schemas() == ["schema_1"]
        assert probes == [52600, 52601]
        assert catalog_reads == [52600]
        reachable = False
        with pytest.raises(PluginError, match="unreachable"):
            get_schemas()
        assert not active_sessions and not service.sessions
        assert catalog_reads == [52600]
        reachable = True
        identity[0] = "2ebd244c-f064-4039-b8ea-d93d74ca369f"
        assert get_schemas() == ["schema_2"]
        identity[3] = 101
        assert get_schemas() == ["schema_3"]
        identity[1] = "warehouse"
        assert get_schemas() == ["schema_4"]
        assert get_schemas(connection_id="another") == ["schema_5"]
        assert get_schemas(extra=dict(forwarded["extra"], password="new-fixture")) == ["schema_6"]
        identity[0] = "unavailable"
        assert get_schemas() == ["schema_7"]
        assert get_schemas() == ["schema_8"]
        probe_count = len(probes)
        assert get_schemas(extra=dict(forwarded["extra"], schema_cache_minutes=0)) == ["schema_9"]
        assert len(probes) == probe_count
    finally:
        service.close()


def test_ssm_open_verification_serves_warm_catalog_without_a_new_login(direct_params, tmp_path, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("redshift_plugin.service.time.monotonic", lambda: now[0])
    logins = []
    queries = []

    class OpenCatalog(Catalog):
        def __init__(self, config):
            super().__init__(config)
            logins.append(config.get("port"))

        def execute(self, sql, operation, schema=None):
            queries.append(sql)
            if sql == CATALOG_IDENTITY_SQL:
                return Result(rows=[["372c7dc5-6dca-4141-8807-2498d7e22045", "dev", "fixture", 100]])
            return super().execute(sql, operation, schema)

    params = dict(direct_params, host="127.0.0.1", port=52600, ssm_target="fixture",
                  extra=dict(direct_params["extra"], tls="verify-ca"))
    store = CatalogStore(tmp_path / "catalog.sqlite3")
    for restart in (False, True):
        service = Service(OpenCatalog, store)
        try:
            if restart:
                assert service.handle("test_connection", {"params": params}, Operation(10)) == {"success": True}
            before = len(logins)
            assert service.handle("get_schemas", {"params": params}, Operation(10)) == ["public"]
            assert len(logins) == before + (0 if restart else 1)
            if restart:
                now[0] += 16
                assert service.handle("get_schemas", {"params": params}, Operation(10)) == ["public"]
                assert service.handle("get_schemas", {"params": dict(params, port=52601)}, Operation(10)) == ["public"]
                assert logins[-2:] == [52600, 52601]
        finally:
            service.close()
    assert len([sql for sql in queries if "svv_all_schemas" in sql]) == 1


@pytest.mark.parametrize("fixture_name", ["direct_params", "api_params"])
def test_catalog_survives_plugin_restart_with_verified_identity(request, fixture_name, tmp_path, monkeypatch):
    wall_clock = [1000.0]
    monkeypatch.setattr("redshift_plugin.catalog_store.time.time", lambda: wall_clock[0])
    probes = []
    reads = []
    namespace = "372c7dc5-6dca-4141-8807-2498d7e22045"
    identity = [namespace, "dev", "fixture", 100]

    class PersistentCatalog(Catalog):
        def execute(self, sql, operation, schema=None):
            if sql == CATALOG_IDENTITY_SQL:
                probes.append(self.config.get("port"))
                return Result(rows=[identity.copy()])
            if "svv_all_schemas" in sql:
                reads.append(sql)
                return Result(rows=[[f"schema_{len(reads)}"]])
            if sql == "SELECT 1":
                return Result(rows=[[1]])
            return super().execute(sql, operation, schema)

    params = request.getfixturevalue(fixture_name)
    if fixture_name == "direct_params":
        params.update(host="127.0.0.1", port=52600, ssm_target="fixture")
        params["extra"]["tls"] = "verify-ca"

    cache_file = tmp_path / "cache" / "catalog.sqlite3"

    def reopen(method="get_schemas", **arguments):
        service = Service(PersistentCatalog, CatalogStore(cache_file))
        try:
            return service.handle(method, {"params": params, **arguments}, Operation(10))
        finally:
            service.close()

    assert reopen() == ["schema_1"]
    wall_clock[0] += 60
    if fixture_name == "direct_params":
        params["port"] = 52601
    assert reopen() == ["schema_1"]
    assert len(probes) == 2 and len(reads) == 1
    if fixture_name == "direct_params":
        assert probes == [52600, 52601]
        assert b"fixture-only" not in cache_file.read_bytes()
    identity[3] = 101
    assert reopen() == ["schema_2"]
    reopen("execute_query", query="SELECT 1")
    assert reopen() == ["schema_3"]
    wall_clock[0] += 31 * 60
    assert reopen() == ["schema_4"]
    params["extra"]["schema_cache_minutes"] = 0
    assert reopen() == ["schema_5"]
    params["extra"].pop("schema_cache_minutes")
    assert reopen() == ["schema_4"]
    cache_file.write_bytes(b"corrupt")
    assert reopen() == ["schema_6"]


@pytest.mark.parametrize("fixture_name", ["direct_params", "api_params"])
def test_live_probe_exercises_result_pages_without_reexecution(request, fixture_name, capsys):
    probes = []

    class ProbeCatalog(Catalog):
        def execute(self, sql, operation, schema=None):
            if sql == "SELECT 1":
                return Result(rows=[[1]])
            if sql == EXTENDED_TYPE_PROBE:
                geometry = "0101000020E6100000000000000000F03F0000000000000040"
                row = [b"\x00\xff", datetime(2025, 1, 2, 3, 4, 5, 123456, timezone.utc),
                       {"items": [{"ok": True}, None]}, geometry, geometry]
                if fixture_name == "api_params":
                    row[:3] = ["00ff", "2025-01-02 03:04:05.123456+00", '{"items":[{"ok":true},null]}']
                result = Result()
                result.add(row, self.config)
                return result
            if sql != TYPE_PROBE:
                return super().execute(sql, operation, schema)
            probes.append(sql)
            result = Result()
            for n in (1, 2, 3):
                result.add([n, Decimal("12345678901234567890.123456789012345678"),
                            9007199254740993, None, "", "NULL", True], self.config)
            return result

    service = Service(ProbeCatalog)
    try:
        verify(service, request.getfixturevalue(fixture_name), "public", "orders")
        assert len(probes) == 1
        output = capsys.readouterr().out
        assert "across three pages: passed" in output
        assert "native GEOMETRY: passed" in output
    finally:
        service.close()


def test_catalog_cache_reopen_isolation_expiry_and_sql_invalidation(direct_params, monkeypatch):
    executed = []
    now = [100.0]
    monkeypatch.setattr("redshift_plugin.service.time.monotonic", lambda: now[0])

    class CountingCatalog(Catalog):
        def execute(self, sql, operation, schema=None):
            executed.append(sql)
            if sql == "SELECT 1":
                return Result(rows=[[1]])
            return super().execute(sql, operation, schema)

    service = Service(CountingCatalog)
    try:
        def schemas(config=direct_params, **kwargs):
            return service.handle("get_schemas", {"params": config, **kwargs}, Operation(10))

        assert schemas() == ["public"]
        service.release("editor-session")
        assert schemas() == ["public"]
        assert len(executed) == 1
        schemas(dict(direct_params, connection_id="other"))
        schemas(dict(direct_params, extra=dict(direct_params["extra"], username="other")))
        schemas(session_id="editor-session")
        assert len(executed) == 4
        now[0] += 1740
        schemas()
        assert len(executed) == 4
        now[0] += 61
        schemas()
        assert len(executed) == 5
        service.handle("execute_query", {"params": direct_params, "query": "SELECT 1"}, Operation(10))
        schemas()
        assert len(executed) == 7
        service.handle("initialize", {"settings": {"schema_cache_minutes": 2880}}, Operation(10))
        schemas()
        now[0] += 86400
        schemas()
        assert len(executed) == 8
        now[0] += 86401
        schemas()
        assert len(executed) == 9
        service.handle("initialize", {"settings": {"schema_cache_minutes": 0}}, Operation(10))
        schemas()
        schemas()
        assert len(executed) == 11
        override = dict(direct_params, extra=dict(direct_params["extra"], schema_cache_minutes="1440"))
        schemas(override)
        now[0] += 3600
        schemas(override)
        assert len(executed) == 12
        now[0] += 82801
        schemas(override)
        assert len(executed) == 13
    finally:
        service.close()


@pytest.mark.parametrize("fixture_name", ["direct_params", "api_params"])
def test_extended_explorer_metadata(request, fixture_name):
    params = request.getfixturevalue(fixture_name)

    class ExtendedCatalog(Catalog):
        def execute(self, sql, operation, schema=None):
            if sql.startswith("SHOW VIEW"):
                assert sql == 'SHOW VIEW "public"."daily""summary"'
                return Result(rows=[["CREATE VIEW daily AS SELECT 1"]])
            if sql.startswith("SHOW EXTERNAL TABLE"):
                assert sql == 'SHOW EXTERNAL TABLE "spectrum"."events"'
                return Result(rows=[["CREATE EXTERNAL TABLE events ... PARTITIONED BY (ds DATE)"]])
            if sql.startswith("SHOW CONSTRAINTS PRIMARY"):
                assert sql.endswith('"dev"."public"."orders"')
                return Result(rows=[["dev", "public", "orders", "orders_pk", "amount", 1]])
            if sql.startswith("SHOW CONSTRAINTS FOREIGN"):
                assert sql.endswith('"dev"."public"."orders"')
                return Result(rows=[
                    ["dev", "public", "parent", "b", "dev", "public", "orders", "parent_b", 2, "orders_fk", "p", None, None, None],
                    ["dev", "public", "parent", "a", "dev", "public", "orders", "parent_a", 1, "orders_fk", "p", None, None, None],
                    ["other", "public", "parent", "a", "dev", "public", "orders", "hidden", 1, "other_fk", "p", None, None, None],
                ])
            if sql.startswith("SELECT table_type"):
                return Result(rows=[["EXTERNAL TABLE" if "('spectrum')" in sql else "TABLE"]])
            if "svv_all_columns" in sql and "('spectrum')" in sql:
                return Result(rows=[["payload", "varchar", "yes", None, None]])
            if sql.startswith("SHOW PARAMETERS"):
                assert sql == 'SHOW PARAMETERS OF FUNCTION "dev"."public"."total"(numeric)'
                return Result(rows=[["dev", "public", "total", "amount", 1, "IN", "numeric"]])
            if sql.startswith("SHOW PROCEDURE"):
                assert sql == 'SHOW PROCEDURE "public"."refresh"()'
                return Result(rows=[["CREATE PROCEDURE refresh() ..."]])
            if "pg_get_functiondef" in sql:
                return Result(rows=[[sql.split("=")[-1]]])
            return super().execute(sql, operation, schema)

    service = Service(ExtendedCatalog)

    def call(method, schema="public", **options):
        return service.handle(method, dict(params=params, schema=schema, **options), Operation(10))

    try:
        assert call("get_view_definition", view_name='daily"summary').startswith("CREATE VIEW")
        assert call("get_columns", "spectrum", table="events")[0]["is_pk"] is False
        assert call("get_foreign_keys", "spectrum", table="events") == []
        assert "PARTITIONED BY" in call("get_table_ddl", "spectrum", table="events")
        assert call("get_columns", table="orders")[0]["is_pk"] is True
        keys = call("get_foreign_keys", table="orders")
        assert [(key["column_name"], key["seq_in_fk"]) for key in keys] == [("parent_a", 1), ("parent_b", 2)]
        assert call("get_routine_parameters", routine_name="total", identity_args="numeric") == [
            dict(name="amount", ordinal_position=1, mode="IN", data_type="numeric"),
        ]
        definition = "get_routine_definition"
        assert call(definition, routine_name="refresh", identity_args="",
                    routine_type="PROCEDURE").startswith("CREATE PROCEDURE")
        assert call(definition, routine_name="total", identity_args="numeric") == "('numeric')"
        assert call(definition, routine_name="total", identity_args="integer") == "('integer')"
        with pytest.raises(PluginError, match="overload"):
            call(definition, routine_name="total")
    finally:
        service.close()
