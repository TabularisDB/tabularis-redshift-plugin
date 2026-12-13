"""Tabularis contract, session ownership and execution caches."""

from collections import OrderedDict
import json
from dataclasses import dataclass, field
import threading
import time
import uuid
from .backends import backend
from .catalog_store import MAX_BYTES as CATALOG_MAX_BYTES, MAX_ENTRIES as CATALOG_MAX_ENTRIES
from .config import Config, PluginError, cache_retention_minutes


DEFAULT_CATALOG_MINUTES = 30
CLEAR_CATALOG_METHOD = "redshift_clear_schema_cache"
CATALOG_OPEN_WINDOW = 15
CATALOG_IDENTITY_SQL = "SELECT current_namespace, current_database(), CAST(current_user AS VARCHAR(128)), current_user_id"
CATALOG_METHODS = frozenset({
    "get_databases", "get_schemas", "get_tables", "get_views", "get_routines",
    "get_columns", "get_view_columns", "get_schema_snapshot", "get_all_columns_batch",
})


def literal(text):
    # Keep backslashes outside string literals regardless of server escape settings.
    pieces = str(text).split("\\")
    return "(" + " || CHR(92) || ".join("'" + piece.replace("'", "''") + "'" for piece in pieces) + ")"


def catalog_identity(entry, operation):
    execute = getattr(entry.client, "execute_catalog", entry.client.execute)
    results = execute(CATALOG_IDENTITY_SQL, operation)
    if results.truncated or len(results.rows) != 1 or len(results.rows[0]) != 4:
        return None
    namespace, database, user, user_id = results.rows[0]
    if (not all(isinstance(value, str) and value.strip() for value in (namespace, database, user))
            or type(user_id) is not int):
        return None
    try:
        namespace = uuid.UUID(namespace.strip())
    except ValueError:
        return None
    return str(namespace), database, user, user_id


@dataclass
class Session:
    config: Config
    client: object = None
    lock: object = field(default_factory=threading.Lock)
    touched: float = field(default_factory=time.monotonic)


class Service:
    def __init__(self, factory=backend, catalog_store=None):
        self.factory = factory
        self.lock = threading.RLock()
        self.sessions = {}
        self.cache = OrderedDict()
        self.catalog_cache = OrderedDict()
        self.catalog_bytes = 0
        self.catalog_generation = 0
        self.catalog_minutes = DEFAULT_CATALOG_MINUTES
        self.catalog_store = catalog_store
        self.catalog_open_identities = OrderedDict()
        self.closed = False

    def release(self, sid):
        with self.lock:
            entry = self.sessions.get(sid)
            if entry:
                if not entry.lock.acquire(blocking=False):
                    raise PluginError("Session is busy; cancel the active request before releasing it")
                try:
                    if entry.client:
                        entry.client.close()
                    del self.sessions[sid]
                finally:
                    entry.lock.release()
            self.cache = OrderedDict((key, value) for key, value in self.cache.items() if key[2] != sid)
        return None

    def close(self):
        with self.lock:
            self.closed = True
            for entry in self.sessions.values():
                if entry.client:
                    try:
                        entry.client.close()
                    except Exception:
                        pass
            self.sessions.clear()
            self.cache.clear()
            self.catalog_cache.clear()
            self.catalog_open_identities.clear()
            self.catalog_bytes = 0
            self.catalog_generation += 1

    def prune(self):
        now = time.monotonic()
        self.cache = OrderedDict((k, v) for k, v in self.cache.items() if now - v[0] < 300)
        for key, (stored_at, minutes, payload) in list(self.catalog_cache.items()):
            if (now - stored_at) / 60 >= minutes:
                del self.catalog_cache[key]
                self.catalog_bytes -= len(payload)
        for sid, entry in list(self.sessions.items()):
            if now - entry.touched > 300 and not entry.lock.locked():
                self.release(sid)

    def acquire(self, config, sid, operation):
        with self.lock:
            if self.closed:
                raise PluginError("Plugin is shutting down")
            self.prune()
            entry = self.sessions.get(sid)
            if entry and (entry.config.fingerprint != config.fingerprint or
                          entry.config.connection_id != config.connection_id):
                raise PluginError("Connection configuration changed; close the editor session and open a new one")
            if not entry:
                if len(self.sessions) >= 8:
                    raise PluginError("Eight sessions are already open; close an editor before opening another")
                entry = Session(config)
                self.sessions[sid] = entry
            # A busy session is rejected rather than queued across mode changes or closure.
            if not entry.lock.acquire(blocking=False):
                raise PluginError("This session already has an active request")
        try:
            operation.check()
            if entry.client is None:
                entry.client = self.factory(config)
            return entry
        except Exception:
            entry.lock.release()
            with self.lock:
                self.sessions.pop(sid, None)
            raise

    def invalidate_catalog(self, connection_id):
        with self.lock:
            self.catalog_generation += 1
            for key, (_, _, payload) in list(self.catalog_cache.items()):
                if key[0] == connection_id:
                    del self.catalog_cache[key]
                    self.catalog_bytes -= len(payload)
            return self.catalog_store is None or self.catalog_store.invalidate(connection_id)

    def clear_catalog_extension(self, params, operation):
        if params.get("method") != CLEAR_CATALOG_METHOD:
            raise PluginError("Unknown Redshift extension method", -32601)
        # The account preparation bridge calls the plugin without resolving database
        # credentials or tunnels. The UI supplies the ID from the saved connections.
        context = params.get("context")
        args = params.get("args")
        if (not isinstance(context, dict) or context.get("plugin_id") != "amazon-redshift"
                or context.get("scope") != "account-setup" or not isinstance(args, dict)
                or set(args) != {"connection_id"}):
            raise PluginError("Select an active saved Redshift connection", -32602)
        connection_id = args["connection_id"]
        if not isinstance(connection_id, str) or not connection_id.strip():
            raise PluginError("Select an active saved Redshift connection", -32602)
        operation.check()
        if not self.invalidate_catalog(connection_id):
            raise PluginError("Could not clear the local Redshift schema cache")
        return {"cleared": True}

    def store_catalog(self, key, generation, minutes, payload, *, stored_at=None, disk_scope=None, revision=None):
        if len(payload) > CATALOG_MAX_BYTES:
            return
        with self.lock:
            if self.closed or generation != self.catalog_generation:
                return
            if disk_scope is not None:
                if self.catalog_store.put(key[0], disk_scope, revision, minutes, payload) is False:
                    return
            elif revision is not None and revision != self.catalog_store.revision():
                return
            old = self.catalog_cache.pop(key, None)
            if old:
                self.catalog_bytes -= len(old[2])
            self.catalog_cache[key] = (time.monotonic() if stored_at is None else stored_at, minutes, payload)
            self.catalog_bytes += len(payload)
            while len(self.catalog_cache) > CATALOG_MAX_ENTRIES or self.catalog_bytes > CATALOG_MAX_BYTES:
                _, (_, _, removed) = self.catalog_cache.popitem(last=False)
                self.catalog_bytes -= len(removed)

    def lookup_catalog(self, key, minutes, operation):
        with self.lock:
            if self.closed:
                raise PluginError("Plugin is shutting down")
            operation.check()
            cached = self.catalog_cache.get(key)
            if cached and (time.monotonic() - cached[0]) / 60 < min(minutes, cached[1]):
                self.catalog_cache.move_to_end(key)
                return cached[2]
            return None

    def catalog_open_identity(self, route):
        with self.lock:
            verified = self.catalog_open_identities.get(route)
            if verified and time.monotonic() - verified[0] < CATALOG_OPEN_WINDOW:
                return verified[1]
            self.catalog_open_identities.pop(route, None)
            return None

    def handle(self, method, params, operation):
        if method == "extension":
            return self.clear_catalog_extension(params, operation)
        if method == "initialize":
            settings = params.get("settings") or {}
            if not isinstance(settings, dict):
                raise PluginError("Plugin settings must be an object", -32602)
            minutes = cache_retention_minutes(settings.get("schema_cache_minutes", DEFAULT_CATALOG_MINUTES))
            with self.lock:
                self.catalog_minutes = minutes
                self.catalog_cache.clear()
                self.catalog_open_identities.clear()
                self.catalog_bytes = 0
                self.catalog_generation += 1
            return None
        if method in ("get_routine_definition", "get_routine_parameters"):
            raise PluginError("Redshift routine discovery currently lists names and signatures only.")
        if method == "release_session":
            return self.release(params.get("session_id"))
        if method == "get_session_state":
            with self.lock:
                entry = self.sessions.get(params.get("session_id"))
                if not entry:
                    return {"in_transaction": False}
                if entry.lock.locked():
                    raise PluginError("Session is busy")
                if entry.config.get("mode") == "data_api":
                    raise PluginError("Method not found: get_session_state", -32601)
                return {"in_transaction": bool(entry.client and entry.client.in_transaction)}
        methods = {"test_connection", "ping", "execute_query", "get_databases", "get_schemas",
                   "get_tables", "get_views", "get_columns", "get_view_columns", "get_indexes",
                   "get_foreign_keys", "get_schema_snapshot", "get_all_columns_batch",
                   "get_all_foreign_keys_batch", "get_routines"}
        if method not in methods:
            raise PluginError(f"Method not found: {method}", -32601)
        config = Config.parse(params.get("params"))
        sid = params.get("session_id")
        if sid is not None and (not isinstance(sid, str) or not sid):
            raise PluginError("Invalid session_id", -32602)
        catalog_key = None
        generation = None
        minutes = 0
        disk_scope = None
        revision = None
        ssm_route = None
        if config.uses_ssm_forwarding and params["params"].get("connection_id"):
            ssm_route = (config.connection_id, config.fingerprint)
        if method == "test_connection" and ssm_route:
            with self.lock:
                self.catalog_open_identities.pop(ssm_route, None)
        if sid is None and method in CATALOG_METHODS and params["params"].get("connection_id"):
            # Never reuse metadata from a transaction or another saved connection.
            with self.lock:
                minutes = config.get("schema_cache_minutes", self.catalog_minutes)
                if minutes:
                    # Capture both fences before authentication or identity discovery can block.
                    generation = self.catalog_generation
                    if self.catalog_store:
                        revision = self.catalog_store.revision()
        owner = sid or ("request:" + uuid.uuid4().hex)
        entry = None
        try:
            if minutes:
                fingerprint = config.fingerprint
                identity = None
                if config.uses_ssm_forwarding:
                    identity = self.catalog_open_identity(ssm_route)
                    if identity is None:
                        # A new local route has to authenticate before using the cache.
                        entry = self.acquire(config, owner, operation)
                        identity = catalog_identity(entry, operation)
                    fingerprint = config.ssm_catalog_fingerprint(identity) if identity else None
                if fingerprint is not None:
                    scope = (
                        method,
                        str(params.get("schema") or "public"),
                        str(params.get("table") or params.get("view_name") or ""),
                    )
                    catalog_key = (config.connection_id, fingerprint, *scope)
                    payload = self.lookup_catalog(catalog_key, minutes, operation)
                    if payload is not None:
                        return json.loads(payload)
                    if self.catalog_store:
                        if identity is None and entry is None:
                            entry = self.acquire(config, owner, operation)
                            try:
                                identity = catalog_identity(entry, operation)
                            except Exception:
                                # An unsupported identity probe must not block a live catalog read.
                                operation.check()
                        if identity is not None:
                            disk_scope = config.persistent_catalog_scope(identity, scope)
                            saved_revision, saved = self.catalog_store.get(config.connection_id, disk_scope, minutes)
                            operation.check()
                            if saved and saved_revision == revision:
                                created, saved_minutes, payload = saved
                                try:
                                    result = json.loads(payload)
                                except (UnicodeError, ValueError, TypeError):
                                    pass
                                else:
                                    stored_at = time.monotonic() - max(0, time.time() - created)
                                    self.store_catalog(catalog_key, generation, min(minutes, saved_minutes),
                                                       payload, stored_at=stored_at, revision=revision)
                                    return result
            if entry is None:
                entry = self.acquire(config, owner, operation)
                if catalog_key is not None and config.uses_ssm_forwarding:
                    # A cache miss reads the catalog on a fresh socket. Bind the write to
                    # that socket's identity even if the opening check was recent.
                    if catalog_identity(entry, operation) != identity:
                        generation = None
                        with self.lock:
                            self.catalog_open_identities.pop(ssm_route, None)
            if method in ("test_connection", "ping"):
                if method == "test_connection" and ssm_route:
                    with self.lock:
                        cache_enabled = config.get("schema_cache_minutes", self.catalog_minutes)
                    if cache_enabled and (verified := catalog_identity(entry, operation)) is not None:
                        with self.lock:
                            self.catalog_open_identities[ssm_route] = (time.monotonic(), verified)
                            self.catalog_open_identities.move_to_end(ssm_route)
                            if len(self.catalog_open_identities) > CATALOG_MAX_ENTRIES:
                                self.catalog_open_identities.popitem(last=False)
                        return {"success": True}
                result = entry.client.execute("SELECT 1", operation)
                if not result.rows or str(result.rows[0][0]) != "1":
                    raise PluginError("Connection probe returned an unexpected result")
                return {"success": True} if method == "test_connection" else None
            if method == "execute_query":
                return self.execute(entry, owner, params, operation)
            result = self.metadata(entry, method, params, operation)
            if catalog_key is not None and generation is not None:
                operation.check()
                payload = json.dumps(result, ensure_ascii=False).encode()
                self.store_catalog(catalog_key, generation, minutes, payload,
                                   disk_scope=disk_scope, revision=revision)
            return result
        finally:
            if entry is not None:
                entry.touched = time.monotonic()
                entry.lock.release()
                # Non-editor requests must not retain transaction or authentication state.
                if not sid:
                    with self.lock:
                        if not entry.lock.locked():
                            try:
                                if entry.client:
                                    entry.client.close()
                            finally:
                                self.sessions.pop(owner, None)

    def execute(self, entry, owner, params, operation):
        try:
            page = int(params.get("page") or 1)
            limit = int(params.get("limit") or 100)
            if page < 1 or not 1 <= limit <= 10000:
                raise ValueError()
        except (ValueError, TypeError):
            raise PluginError("page must be positive; limit must be 1..10000", -32602) from None
        query = params.get("query")
        if not isinstance(query, str):
            raise PluginError("query must be a string", -32602)
        cache_owner = params.get("session_id") or ("connection:" + entry.config.connection_id)
        key = (entry.config.connection_id, entry.config.fingerprint, cache_owner,
               query, params.get("schema"))
        with self.lock:
            cached = self.cache.get(key)
        execution_id = params.get("execution_id")
        # Older hosts send the same request for Back and Run. Prefer the retained page.
        repeated_first_page = (
            page == 1 and cached is not None and not execution_id and params.get("new_execution") is not True
        )
        if repeated_first_page and not cached[1].columns:
            raise PluginError("The previous statement has no result pages and was not executed again. Open a new SQL tab to run it again.")
        if page > 1 or execution_id or repeated_first_page:
            if not cached:
                raise PluginError("Result expired or unavailable; query was NOT executed again")
            if execution_id and execution_id != cached[2]:
                raise PluginError("Execution no longer retained; query was NOT executed again")
            result = cached[1]
            execution_id = cached[2]
        else:
            with self.lock:
                self.cache.pop(key, None)
            # SQL can alter catalog visibility indirectly, even when it fails locally.
            self.invalidate_catalog(entry.config.connection_id)
            try:
                result = entry.client.execute(query, operation, params.get("schema"))
            finally:
                self.invalidate_catalog(entry.config.connection_id)
            execution_id = str(uuid.uuid4())
            with self.lock:
                self.cache[key] = (time.monotonic(), result, execution_id)
                while len(self.cache) > 8:
                    self.cache.popitem(last=False)
        response = result.page(page, limit)
        response["execution_id"] = execution_id
        if entry.config.get("mode") == "direct" and params.get("session_id"):
            return {"result": response, "in_transaction": entry.client.in_transaction}
        return response

    def metadata(self, entry, method, params, operation):
        if method in ("get_indexes", "get_foreign_keys"):
            return []
        if method == "get_all_foreign_keys_batch":
            return {}
        db = literal(entry.config.get("database"))
        schema = literal(params.get("schema") or "public")
        table = literal(params.get("table") or params.get("view_name") or "")

        def rows(sql):
            execute = getattr(entry.client, "execute_catalog", entry.client.execute)
            result = execute(sql, operation)
            if result.truncated:
                raise PluginError("Metadata exceeds configured result limits; increase max_rows/max_bytes")
            return result.rows

        def column_info(row):
            name, data_type, nullable, default_value, comment = row
            return dict(name=name, data_type=data_type, is_nullable=str(nullable).upper() == "YES",
                        default_value=default_value, is_pk=False, is_auto_increment=False,
                        comment=comment)

        if method == "get_databases":
            return [r[0] for r in rows("SELECT database_name FROM svv_redshift_databases ORDER BY database_name")]
        if method == "get_schemas":
            return [r[0] for r in rows(f"SELECT schema_name FROM svv_redshift_schemas WHERE database_name={db} ORDER BY schema_name")]
        if method == "get_routines":
            routines = rows(
                "SELECT function_name, schema_name, function_type, argument_type "
                "FROM svv_redshift_functions "
                f"WHERE database_name={db} AND schema_name={schema} "
                "ORDER BY function_name, function_type, argument_type"
            )
            return [
                dict(name=name, schema=namespace,
                     routine_type="PROCEDURE" if kind.strip().upper() == "STORED PROCEDURE" else "FUNCTION",
                     identity_args=arguments or "")
                for name, namespace, kind, arguments in routines
            ]
        if method in ("get_tables", "get_views"):
            kind = "VIEW" if method == "get_views" else "TABLE"
            return [dict(name=r[0], schema=r[1], comment=r[2]) for r in rows(
                f"SELECT table_name,schema_name,remarks FROM svv_redshift_tables WHERE database_name={db} AND schema_name={schema} AND table_type='{kind}' ORDER BY table_name")]
        if method in ("get_columns", "get_view_columns"):
            return [column_info(row) for row in rows(
                f"SELECT column_name,data_type,is_nullable,column_default,remarks FROM svv_redshift_columns WHERE database_name={db} AND schema_name={schema} AND table_name={table} ORDER BY ordinal_position")]
        catalog = rows(
            "SELECT t.table_name,c.column_name,c.data_type,c.is_nullable,c.column_default,c.remarks "
            "FROM svv_redshift_tables t LEFT JOIN svv_redshift_columns c "
            "ON c.database_name=t.database_name AND c.schema_name=t.schema_name AND c.table_name=t.table_name "
            f"WHERE t.database_name={db} AND t.schema_name={schema} AND t.table_type='TABLE' "
            "ORDER BY t.table_name,c.ordinal_position"
        )
        columns = {}
        for table_name, *row in catalog:
            data = columns.setdefault(table_name, [])
            if row[0] is not None:
                data.append(column_info(row))
        snapshot = columns if method == "get_all_columns_batch" else [
            dict(name=name, columns=data, foreign_keys=[]) for name, data in columns.items()
        ]
        if len(json.dumps(snapshot, ensure_ascii=False).encode()) > entry.config.get("max_bytes"):
            raise PluginError("Schema snapshot exceeds configured result limits")
        return snapshot
