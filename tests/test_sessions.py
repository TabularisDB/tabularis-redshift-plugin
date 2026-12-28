import pytest

from redshift_plugin.backends import DataAPI, StatementError
from redshift_plugin.config import Config, PluginError
from redshift_plugin.operations import Operation
from redshift_plugin.results import Result
from redshift_plugin.rpc import safe_error
from redshift_plugin.service import Service
from redshift_plugin.sessions import (
    LIST_SESSIONS_SQL,
    LIST_WAITS_SQL,
    classify_waits_error,
    parse_session_pid,
    parse_session_rows,
    parse_wait_rows,
)


class FakeSessionClient:
    def __init__(self, handler):
        self.handler = handler
        self.in_transaction = False
        self.calls = []
        self.catalog_calls = []
        self.closed = False

    def execute_catalog(self, sql, operation):
        self.catalog_calls.append(sql)
        return self.handler(sql)

    def execute(self, sql, operation, schema=None):
        self.calls.append(sql)
        return self.handler(sql)

    def close(self):
        self.closed = True


class StubDataApiBoto:
    def __init__(self, responses):
        self.responses = list(responses)
        self.execute_calls = []
        self.closed = False

    def execute_statement(self, **kwargs):
        self.execute_calls.append(kwargs)
        return {"Id": f"stmt-{len(self.execute_calls)}"}

    def describe_statement(self, Id):
        return self.responses.pop(0)

    def get_statement_result(self, Id):
        return self.responses.pop(0)

    def cancel_statement(self, Id):
        pass

    def close(self):
        self.closed = True


@pytest.mark.parametrize("raw", ["1", "42", "2147483647"])
def test_parse_session_pid_accepts_positive_int32(raw):
    assert parse_session_pid(raw) == int(raw)


@pytest.mark.parametrize("raw", [
    None,
    "",
    "0",
    "01",
    "-5",
    "+5",
    " 42",
    "42 ",
    "42; DROP TABLE t",
    "abc",
    "2147483648",
    42,
])
def test_parse_session_pid_rejects_invalid_values(raw):
    with pytest.raises(PluginError) as exc_info:
        parse_session_pid(raw)
    assert exc_info.value.code == -32602


def test_parse_session_rows_handles_idle_active_states_and_keeps_one_query_per_pid():
    rows = [
        [10, "alice", "dev", "", "", None, None, 0],
        [42, "admin", "dev", "SELECT", "queued", "SELECT 1", 250, 1],
        [42, "admin", "dev", "SELECT", "running", "SELECT 2", 100, 1],
        [43, "etl", "analytics", "", "planning", "COPY t FROM 's3://b'", 80, 0],
    ]
    assert parse_session_rows(rows) == [
        {
            "id": "10",
            "user": "alice",
            "host": None,
            "database": "dev",
            "command": None,
            "state": "idle",
            "duration_ms": None,
            "query": None,
            "is_current": False,
        },
        {
            "id": "42",
            "user": "admin",
            "host": None,
            "database": "dev",
            "command": "SELECT",
            "state": "queued",
            "duration_ms": 250,
            "query": "SELECT 1",
            "is_current": True,
        },
        {
            "id": "43",
            "user": "etl",
            "host": None,
            "database": "analytics",
            "command": "Query",
            "state": "planning",
            "duration_ms": 80,
            "query": "COPY t FROM 's3://b'",
            "is_current": False,
        },
    ]


def test_sql_queries_cover_active_states_lock_modes_and_observer_exclusion():
    for state in ("running", "planning", "queued", "returning"):
        assert f"'{state}'" in LIST_SESSIONS_SQL
    assert "pg_user" in LIST_SESSIONS_SQL
    assert "u.usename" in LIST_SESSIONS_SQL
    assert "u.usesysid" in LIST_SESSIONS_SQL
    assert "svv_user_info" not in LIST_SESSIONS_SQL
    assert "q.elapsed_time / 1000" in LIST_SESSIONS_SQL
    assert "sys_session_history" in LIST_SESSIONS_SQL
    assert "sys_query_history" in LIST_SESSIONS_SQL

    assert "AccessExclusiveLock" in LIST_WAITS_SQL
    assert "AccessShareLock" in LIST_WAITS_SQL
    assert "w.pid <> PG_BACKEND_PID()" in LIST_WAITS_SQL
    assert "b.pid <> PG_BACKEND_PID()" in LIST_WAITS_SQL


def test_parse_wait_rows_deduplicates_and_filters_self_waits():
    rows = [
        [20, 10],
        [20, 10],
        [30, 30],
        ["bad", 10],
        [21, 20],
    ]
    assert parse_wait_rows(rows) == [
        {"waiting_session_id": "20", "blocking_session_id": "10"},
        {"waiting_session_id": "21", "blocking_session_id": "20"},
    ]


def test_classify_waits_error():
    priv = Exception({"C": "42501", "M": "permission denied for relation pg_locks"})
    assert classify_waits_error(priv, "Permission denied")["status"] == "insufficient_privileges"

    xx000_priv = Exception({"C": "XX000", "M": "Insufficient privileges"})
    assert classify_waits_error(xx000_priv, safe_error(xx000_priv)["message"]) == {
        "status": "insufficient_privileges",
        "waits": [],
        "message": "The database identity lacks permission for this operation.",
    }
    assert safe_error(xx000_priv) == {
        "code": -32000,
        "message": "The database identity lacks permission for this operation.",
    }

    unsup = Exception({"C": "42P01", "M": "relation pg_locks does not exist"})
    assert classify_waits_error(unsup, "Not supported") == {
        "status": "unsupported",
        "waits": [],
    }

    stmt_priv = StatementError("Data API SQL failed; statement ID s1.", category="insufficient_privileges")
    assert classify_waits_error(stmt_priv, str(stmt_priv))["status"] == "insufficient_privileges"

    stmt_unsup = StatementError("Data API SQL failed; statement ID s2.", category="unsupported")
    assert classify_waits_error(stmt_unsup, str(stmt_unsup)) == {
        "status": "unsupported",
        "waits": [],
    }

    other = RuntimeError("transient error")
    assert classify_waits_error(other, "Request failed") == {
        "status": "unavailable",
        "waits": [],
        "message": "Request failed",
    }


def test_service_server_sessions_uses_catalog_path_and_cleans_up(direct_params):
    clients = []

    def handler(sql):
        if sql == LIST_SESSIONS_SQL:
            return Result(
                columns=["id", "user", "db", "type", "status", "text", "ms", "cur"],
                rows=[[101, "bob", "analytics", "SELECT", "running", "SELECT 1", 50, 1]],
            )
        if sql == LIST_WAITS_SQL:
            return Result(columns=["w", "b"], rows=[[200, 101]])
        return Result(columns=["ok"], rows=[[1]])

    def factory(_config):
        client = FakeSessionClient(handler)
        clients.append(client)
        return client

    service = Service(factory)
    sessions = service.handle("list_server_sessions", {"params": direct_params}, Operation(10))
    assert len(sessions) == 1
    assert sessions[0]["id"] == "101"
    assert sessions[0]["is_current"] is True
    assert clients[-1].catalog_calls == [LIST_SESSIONS_SQL]
    assert clients[-1].calls == []
    assert clients[-1].closed is True
    assert service.sessions == {}

    waits = service.handle("list_server_session_waits", {"params": direct_params}, Operation(10))
    assert waits == {
        "status": "available",
        "waits": [{"waiting_session_id": "200", "blocking_session_id": "101"}],
    }
    assert clients[-1].catalog_calls == [LIST_WAITS_SQL]

    assert service.handle(
        "cancel_server_session",
        {"params": direct_params, "session_id": "200"},
        Operation(10),
    ) is None
    assert clients[-1].catalog_calls == ["SELECT PG_CANCEL_BACKEND(200)"]
    assert clients[-1].closed is True
    assert service.sessions == {}

    assert service.handle(
        "terminate_server_session",
        {"params": direct_params, "session_id": "200"},
        Operation(10),
    ) is None
    assert clients[-1].catalog_calls == ["SELECT PG_TERMINATE_BACKEND(200)"]
    assert clients[-1].closed is True
    assert service.sessions == {}


@pytest.mark.parametrize("method", ["cancel_server_session", "terminate_server_session"])
def test_cancel_and_terminate_raise_when_pid_not_found(direct_params, method):
    service = Service(lambda _cfg: FakeSessionClient(lambda _sql: Result(columns=["ok"], rows=[[0]])))
    with pytest.raises(PluginError, match="no longer exists"):
        service.handle(method, {"params": direct_params, "session_id": "999999"}, Operation(10))


@pytest.mark.parametrize("method", ["cancel_server_session", "terminate_server_session"])
def test_direct_xx000_insufficient_privileges_raises_clear_permission_error(direct_params, method):
    def handler(_sql):
        raise RuntimeError({"S": "ERROR", "C": "XX000", "M": "Insufficient privileges"})

    service = Service(lambda _cfg: FakeSessionClient(handler))
    with pytest.raises(PluginError, match="lacks permission"):
        service.handle(method, {"params": direct_params, "session_id": "200"}, Operation(10))


def test_direct_xx000_insufficient_privileges_on_waits(direct_params):
    def handler(_sql):
        raise RuntimeError({"S": "ERROR", "C": "XX000", "M": "Insufficient privileges"})

    service = Service(lambda _cfg: FakeSessionClient(handler))
    waits = service.handle("list_server_session_waits", {"params": direct_params}, Operation(10))
    assert waits == {
        "status": "insufficient_privileges",
        "waits": [],
        "message": "The database identity lacks permission for this operation.",
    }


def test_truncation_raises_for_sessions_and_returns_unavailable_for_waits(direct_params):
    def handler(_sql):
        return Result(columns=["a"], rows=[[1]], truncated=True)

    service = Service(lambda _cfg: FakeSessionClient(handler))
    with pytest.raises(PluginError, match="result limits"):
        service.handle("list_server_sessions", {"params": direct_params}, Operation(10))

    waits = service.handle("list_server_session_waits", {"params": direct_params}, Operation(10))
    assert waits["status"] == "unavailable"
    assert waits["waits"] == []
    assert "result limits" in waits["message"]


def test_connection_failure_on_waits_raises_rpc_error(direct_params):
    def failing_factory(_config):
        raise PluginError("Timed out opening the Redshift connection")

    service = Service(failing_factory)
    with pytest.raises(PluginError, match="Timed out"):
        service.handle("list_server_session_waits", {"params": direct_params}, Operation(10))


def test_data_api_sessions_omits_keepalive_and_classifies_waits_errors(api_params):
    # 1. Success on list_server_sessions without SessionKeepAliveSeconds
    boto_ok = StubDataApiBoto([
        {"Status": "FINISHED", "HasResultSet": True},
        {
            "ColumnMetadata": [
                {"name": "session_id", "typeName": "int4"},
                {"name": "user_name", "typeName": "varchar"},
                {"name": "db_name", "typeName": "varchar"},
                {"name": "query_type", "typeName": "varchar"},
                {"name": "status", "typeName": "varchar"},
                {"name": "query_text", "typeName": "varchar"},
                {"name": "duration_ms", "typeName": "int8"},
                {"name": "is_current", "typeName": "int4"},
            ],
            "Records": [[
                {"longValue": 55},
                {"stringValue": "analyst"},
                {"stringValue": "dev"},
                {"stringValue": "SELECT"},
                {"stringValue": "running"},
                {"stringValue": "SELECT 1"},
                {"longValue": 120},
                {"longValue": 1},
            ]],
        },
    ])
    service = Service(lambda cfg: DataAPI(cfg, client=boto_ok))
    sessions = service.handle("list_server_sessions", {"params": api_params}, Operation(10))
    assert sessions[0]["id"] == "55"
    assert sessions[0]["user"] == "analyst"
    assert "SessionKeepAliveSeconds" not in boto_ok.execute_calls[0]

    # 2. Data API Insufficient privileges (XX000) on waits and cancel/terminate -> clear permission error without leaking raw text
    boto_priv = StubDataApiBoto([
        {"Status": "FAILED", "Error": "ERROR: Insufficient privileges (secret-sql)"},
    ])
    service_priv = Service(lambda cfg: DataAPI(cfg, client=boto_priv))
    waits_priv = service_priv.handle("list_server_session_waits", {"params": api_params}, Operation(10))
    assert waits_priv["status"] == "insufficient_privileges"
    assert "lacks permission" in waits_priv["message"]
    assert "secret-sql" not in waits_priv["message"]
    assert "SessionKeepAliveSeconds" not in boto_priv.execute_calls[0]

    for method in ("cancel_server_session", "terminate_server_session"):
        boto_action_priv = StubDataApiBoto([
            {"Status": "FAILED", "Error": "ERROR: Insufficient privileges (secret-sql)"},
        ])
        service_action_priv = Service(lambda cfg: DataAPI(cfg, client=boto_action_priv))
        with pytest.raises(PluginError, match="lacks permission") as exc_info:
            service_action_priv.handle(
                method,
                {"params": api_params, "session_id": "200"},
                Operation(10),
            )
        assert "secret-sql" not in str(exc_info.value)

    # 3. Data API missing PID (returns 0) raises session-not-found error
    boto_missing = StubDataApiBoto([
        {"Status": "FINISHED", "HasResultSet": True},
        {
            "ColumnMetadata": [{"name": "pg_terminate_backend", "typeName": "int4"}],
            "Records": [[{"longValue": 0}]],
        },
    ])
    service_missing = Service(lambda cfg: DataAPI(cfg, client=boto_missing))
    with pytest.raises(PluginError, match="no longer exists"):
        service_missing.handle(
            "terminate_server_session",
            {"params": api_params, "session_id": "999999"},
            Operation(10),
        )

    # 4. Data API missing relation on pg_locks -> unsupported
    boto_unsup = StubDataApiBoto([
        {"Status": "FAILED", "Error": "ERROR: relation \"pg_locks\" does not exist"},
    ])
    service_unsup = Service(lambda cfg: DataAPI(cfg, client=boto_unsup))
    waits_unsup = service_unsup.handle("list_server_session_waits", {"params": api_params}, Operation(10))
    assert waits_unsup == {"status": "unsupported", "waits": []}


def test_service_rejects_invalid_session_id_before_connecting(direct_params):
    connected = False

    def factory(_config):
        nonlocal connected
        connected = True
        return FakeSessionClient(lambda _sql: Result())

    service = Service(factory)
    for method in ("cancel_server_session", "terminate_server_session"):
        with pytest.raises(PluginError) as exc_info:
            service.handle(method, {"params": direct_params, "session_id": "0"}, Operation(10))
        assert exc_info.value.code == -32602
    assert connected is False
