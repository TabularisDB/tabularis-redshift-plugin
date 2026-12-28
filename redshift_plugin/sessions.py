"""Amazon Redshift server session monitoring and lock-wait inspection."""

from .backends import StatementError, classify_statement_error_text
from .config import PluginError

MAX_INT32 = 2_147_483_647

LIST_SESSIONS_SQL = (
    "SELECT "
    "s.session_id, "
    "COALESCE(NULLIF(TRIM(u.usename), ''), TRIM(CAST(s.user_id AS VARCHAR(64))), ''), "
    "TRIM(COALESCE(s.database_name, '')), "
    "TRIM(COALESCE(q.query_type, '')), "
    "TRIM(COALESCE(q.status, '')), "
    "q.query_text, "
    "CASE WHEN q.elapsed_time IS NOT NULL "
    "THEN q.elapsed_time / 1000 ELSE NULL END, "
    "CASE WHEN s.session_id = PG_BACKEND_PID() THEN 1 ELSE 0 END "
    "FROM sys_session_history s "
    "LEFT JOIN pg_user u "
    "ON TRIM(CAST(s.user_id AS VARCHAR(64))) = CAST(u.usesysid AS VARCHAR(64)) "
    "LEFT JOIN sys_query_history q "
    "ON q.session_id = s.session_id "
    "AND q.status IN ('running', 'planning', 'queued', 'returning') "
    "WHERE s.status = 'active' "
    "ORDER BY s.session_id, q.start_time"
)

LIST_WAITS_SQL = (
    "SELECT DISTINCT w.pid, b.pid "
    "FROM pg_locks w "
    "JOIN pg_locks b "
    "ON w.pid <> b.pid "
    "AND w.pid <> PG_BACKEND_PID() "
    "AND b.pid <> PG_BACKEND_PID() "
    "AND NOT w.granted "
    "AND b.granted "
    "AND ("
    "(w.relation IS NOT NULL AND w.relation = b.relation "
    "AND ((w.database IS NULL AND b.database IS NULL) OR w.database = b.database) "
    "AND (w.mode = 'AccessExclusiveLock' OR b.mode = 'AccessExclusiveLock' "
    "OR (w.mode <> 'AccessShareLock' AND b.mode <> 'AccessShareLock'))) "
    "OR (w.transaction IS NOT NULL AND w.transaction = b.transaction)"
    ")"
)


def parse_session_pid(raw) -> int:
    """Validate a Redshift backend PID strictly before opening a connection."""
    if (
        not isinstance(raw, str)
        or not raw
        or not raw.isascii()
        or not raw.isdigit()
        or (len(raw) > 1 and raw[0] == "0")
    ):
        raise PluginError(
            "Invalid Redshift session_id: expected a positive integer PID",
            -32602,
        )
    pid = int(raw)
    if pid <= 0 or pid > MAX_INT32:
        raise PluginError(
            "Invalid Redshift session_id: expected a positive integer PID",
            -32602,
        )
    return pid


def _non_empty(value):
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _as_int(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return None


def _as_non_negative_int(value):
    parsed = _as_int(value)
    return parsed if parsed is not None and parsed >= 0 else None


def _error_code(error):
    response = getattr(error, "response", {})
    code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
    if not code and error.args and isinstance(error.args[0], dict):
        code = error.args[0].get("C")
    return code


def _error_detail(error) -> str:
    if error.args and isinstance(error.args[0], dict):
        message = error.args[0].get("M")
        if isinstance(message, str):
            return message
    return str(error)


def _error_category(error):
    if isinstance(error, StatementError):
        return error.category
    code = _error_code(error)
    if code in ("42501", "AccessDeniedException"):
        return "insufficient_privileges"
    if code in ("42P01", "0A000"):
        return "unsupported"
    return classify_statement_error_text(_error_detail(error))


def parse_session_rows(rows) -> list[dict]:
    """Map SYS_SESSION_HISTORY + SYS_QUERY_HISTORY rows to deduplicated ServerSessions."""
    order = []
    by_id = {}

    for row in rows:
        if len(row) < 8:
            continue
        pid = _as_int(row[0])
        if pid is None or pid <= 0:
            continue
        sid = str(pid)
        user = _non_empty(row[1]) or ""
        database = _non_empty(row[2])
        query_type = _non_empty(row[3])
        query_status = _non_empty(row[4])
        query_text = _non_empty(row[5])
        duration_ms = _as_non_negative_int(row[6])
        is_current = _as_int(row[7]) == 1

        active = any(v is not None for v in (query_status, query_text, duration_ms))
        if active:
            candidate = {
                "id": sid,
                "user": user,
                "host": None,
                "database": database,
                "command": query_type or "Query",
                "state": query_status.lower() if query_status else "active",
                "duration_ms": duration_ms,
                "query": query_text,
                "is_current": is_current,
            }
        else:
            candidate = {
                "id": sid,
                "user": user,
                "host": None,
                "database": database,
                "command": None,
                "state": "idle",
                "duration_ms": None,
                "query": None,
                "is_current": is_current,
            }

        existing = by_id.get(sid)
        if existing is None:
            order.append(sid)
            by_id[sid] = candidate
        else:
            existing_idle = existing["command"] is None and existing["query"] is None
            if existing_idle and active:
                by_id[sid] = candidate
            elif existing["query"] is None and candidate["query"] is not None:
                by_id[sid] = candidate
            elif is_current and not existing["is_current"]:
                existing["is_current"] = True

    return [by_id[sid] for sid in order]


def parse_wait_rows(rows) -> list[dict]:
    seen = set()
    waits = []
    for row in rows:
        if len(row) < 2:
            continue
        waiting = _as_int(row[0])
        blocking = _as_int(row[1])
        if waiting is None or blocking is None or waiting <= 0 or blocking <= 0:
            continue
        if waiting == blocking:
            continue
        edge = (str(waiting), str(blocking))
        if edge not in seen:
            seen.add(edge)
            waits.append({
                "waiting_session_id": edge[0],
                "blocking_session_id": edge[1],
            })
    return waits


def classify_waits_error(error, safe_message: str) -> dict:
    category = _error_category(error)

    if category == "insufficient_privileges":
        return {
            "status": "insufficient_privileges",
            "waits": [],
            "message": safe_message,
        }
    if category == "unsupported":
        return {
            "status": "unsupported",
            "waits": [],
        }
    return {
        "status": "unavailable",
        "waits": [],
        "message": safe_message,
    }


def _execute_session_query(entry, sql: str, operation):
    execute = (
        getattr(entry.client, "execute_stateless", None)
        or getattr(entry.client, "execute_catalog", None)
        or entry.client.execute
    )
    return execute(sql, operation)


def _execute_session_action(entry, sql: str, pid: int, operation) -> None:
    try:
        result = _execute_session_query(entry, sql, operation)
    except PluginError:
        raise
    except Exception as error:
        if _error_category(error) == "insufficient_privileges":
            raise PluginError(
                "The database identity lacks permission for this operation."
            ) from None
        raise
    if result.rows and result.rows[0]:
        outcome = result.rows[0][0]
        if (
            outcome is False
            or _as_int(outcome) == 0
            or (isinstance(outcome, str) and outcome.strip().lower() in ("0", "false", "f"))
        ):
            raise PluginError(f"Redshift session {pid} no longer exists.")


def list_server_sessions(entry, operation) -> list[dict]:
    result = _execute_session_query(entry, LIST_SESSIONS_SQL, operation)
    if result.truncated:
        raise PluginError(
            "Server session list exceeds configured result limits; increase max_rows/max_bytes"
        )
    return parse_session_rows(result.rows)


def cancel_server_session(entry, pid: int, operation) -> None:
    _execute_session_action(entry, f"SELECT PG_CANCEL_BACKEND({pid})", pid, operation)
    return None


def terminate_server_session(entry, pid: int, operation) -> None:
    _execute_session_action(entry, f"SELECT PG_TERMINATE_BACKEND({pid})", pid, operation)
    return None


def list_server_session_waits(entry, operation, safe_error_fn) -> dict:
    try:
        result = _execute_session_query(entry, LIST_WAITS_SQL, operation)
    except StatementError as error:
        return classify_waits_error(error, safe_error_fn(error)["message"])
    except PluginError:
        raise
    except Exception as error:
        return classify_waits_error(error, safe_error_fn(error)["message"])
    if result.truncated:
        return {
            "status": "unavailable",
            "waits": [],
            "message": "Lock-wait results exceeded configured result limits; increase max_rows/max_bytes",
        }
    return {
        "status": "available",
        "waits": parse_wait_rows(result.rows),
    }
