"""Official AWS drivers for SQL and HTTPS execution."""

import random
import re
import time
import uuid
import redshift_connector
import sqlparse
from botocore.exceptions import ClientError
from redshift_connector.config import FC_BINARY
from redshift_connector.utils.oids import RedshiftOID
from redshift_connector.utils.type_utils import bytea_recv
from . import aws
from .config import PluginError
from .operations import Operation
from .results import Result, api_value


CATALOG_FETCH_ROWS = 32
EXPIRED_DATA_API_SESSION = re.compile(
    r"\bsession(?:id| id)?(?: [0-9a-f-]{36})? (?:has expired|is expired)\b",
    re.IGNORECASE,
)
TX_START = frozenset({"BEGIN", "START"})
TX_END = frozenset({"COMMIT", "ROLLBACK", "END", "ABORT"})
CURSOR_FETCH = re.compile(r'FETCH\s+FORWARD\s+([1-9][0-9]{0,8})\s+FROM\s+(?:"(?:[^"]|"")+"|[a-z_][a-z_0-9$]*)\s*;?', re.I)


def statement(sql):
    if not isinstance(sql, str) or not sql.strip() or len(sql.encode()) > 100000:
        raise PluginError("SQL must contain one statement, at most 100 KB", -32602)
    parts = sqlparse.parse(sql)
    if len(parts) != 1:
        raise PluginError("Send one SQL statement per request; scripts must be split by the host", -32602)
    kind = parts[0].get_type()
    if kind == "UNKNOWN":
        first = next((token.value.upper() for token in parts[0].flatten()
                      if not token.is_whitespace and token.ttype not in sqlparse.tokens.Comment), "")
        if first in {"BEGIN", "END", "ABORT", "GRANT", "REVOKE", "SHOW", "EXPLAIN", "CALL", "START", "FETCH"}:
            kind = first
    return kind


def identifier(name):
    return '"' + str(name).replace('"', '""') + '"'


def connect_direct(config):
    options = dict(host=config.get("host"), port=config.get("port"),
                   database=config.get("database"), user=config.get("username", ""),
                   password=config.get("password", "") if config.get("auth") == "database" else "", ssl=True,
                   sslmode=config.get("tls"), timeout=config.get("timeout") + 5,
                   numeric_to_float=False, application_name="Tabularis Amazon Redshift")
    if config.get("auth") == "iam":
        credentials = aws.session(config).get_credentials().get_frozen_credentials()
        options.update(iam=True, iam_disable_cache=True, region=config.get("region"),
                       access_key_id=credentials.access_key,
                       secret_access_key=credentials.secret_key,
                       session_token=credentials.token,
                       is_serverless=config.get("target") == "serverless")
        if config.get("target") == "serverless":
            options.update(serverless_acct_id=config.get("account_id"),
                           serverless_work_group=config.get("workgroup"))
        else:
            options.update(cluster_identifier=config.get("cluster"), db_user=config.get("username"))
    connection = redshift_connector.connect(**options)
    # Keep VARBYTE as bytes. The SDK's default decoder interprets it as UTF-8
    # (aws/amazon-redshift-python-driver#261). This dispatch table is per connection.
    connection.redshift_types[RedshiftOID.VARBYTE] = (FC_BINARY, bytea_recv)
    connection.autocommit = True
    return connection


class Direct:
    def __init__(self, config, connector=connect_direct):
        self.config = config
        self.connector = connector
        self.connection = connector(config)
        with self.connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            self.pid = int(cursor.fetchone()[0])
            cursor.execute(f"SET statement_timeout TO {config.get('timeout') * 1000}")
        self.closed = False

    @property
    def in_transaction(self):
        return self.connection.in_transaction

    def execute_catalog(self, sql, operation):
        return self.execute(sql, operation, fetch_size=CATALOG_FETCH_ROWS)

    def execute(self, sql, operation, schema=None, *, fetch_size=1):
        kind = statement(sql)
        # This is a result-streaming restriction, never a read-only security check.
        allowed = {"SELECT", "SHOW", "EXPLAIN", "CALL", "FETCH", "INSERT", "UPDATE", "DELETE", "CREATE", "ALTER", "DROP",
                   "TRUNCATE", "COMMIT", "ROLLBACK", "BEGIN", "END", "ABORT", "GRANT", "REVOKE"}
        if kind not in allowed:
            raise PluginError("Direct supports SELECT, DML, DDL and transaction statements; this statement type is not supported")
        if kind == "FETCH":
            fetch = CURSOR_FETCH.fullmatch(sqlparse.format(sql, strip_comments=True).strip())
            if not self.in_transaction or not fetch or int(fetch[1]) > self.config.get("max_rows"):
                raise PluginError("Use FETCH FORWARD n FROM cursor in a transaction, within max_rows")
        operation.check()
        own_transaction = kind == "SELECT" and not self.in_transaction
        result = Result()

        def cancel():
            try:
                with self.connector(self.config) as control:
                    control.autocommit = True
                    with control.cursor() as cursor:
                        cursor.execute(f"CANCEL {self.pid}")
            except Exception:
                pass  # The caller always reports cancellation as potentially uncertain.

        with operation.lock:
            operation.callback = cancel
        try:
            with self.connection.cursor() as cursor:
                if schema and kind not in ("COMMIT", "ROLLBACK", "END", "ABORT"):
                    cursor.execute("SET search_path TO " + identifier(schema))
                if kind == "SELECT":
                    if own_transaction:
                        cursor.execute("BEGIN")
                    name = "tabularis_" + uuid.uuid4().hex
                    cursor.execute(f"DECLARE {name} CURSOR FOR {sql.rstrip().rstrip(';')}")
                    while True:
                        operation.check()
                        # The SDK buffers each FETCH. Only fixed catalog projections use larger batches.
                        cursor.execute(f"FETCH FORWARD {fetch_size} FROM {name}")
                        if not result.columns:
                            result.columns = [c[0] for c in cursor.description]
                            result.types = [str(c[1]) for c in cursor.description]
                        batch = cursor.fetchmany(fetch_size)
                        for row in batch:
                            if not result.add(row, self.config):
                                break
                        if result.truncated or len(batch) < fetch_size:
                            break
                    cursor.execute(f"CLOSE {name}")
                    if own_transaction:
                        cursor.execute("COMMIT")
                else:
                    cursor.execute(sql)
                    if kind in {"SHOW", "EXPLAIN", "CALL", "FETCH"} and cursor.description:
                        result.columns = [column[0] for column in cursor.description]
                        result.types = [str(column[1]) for column in cursor.description]
                        while not result.truncated:
                            operation.check()
                            batch = cursor.fetchmany(CATALOG_FETCH_ROWS)
                            if not batch:
                                break
                            for row in batch:
                                if not result.add(row, self.config):
                                    break
                    else:
                        result.affected = max(0, cursor.rowcount)
            operation.check()
            return result
        except Exception:
            cancel()
            if own_transaction:
                try:
                    self.connection.rollback()
                except Exception:
                    pass
            raise
        finally:
            # Wait for cancellation before permitting another statement on this session.
            with operation.lock:
                operation.callback = None

    def close(self):
        if not self.closed:
            self.closed = True
            self.connection.close()


class StatementError(PluginError):
    """Sanitized SQL execution failure carrying an optional error category."""

    def __init__(self, message, *, category=None):
        super().__init__(message)
        self.category = category


def classify_statement_error_text(text):
    lower = (text or "").lower()
    if (
        "insufficient privileges" in lower
        or "permission denied" in lower
        or "must be superuser" in lower
        or "not authorized" in lower
        or "access denied" in lower
    ):
        return "insufficient_privileges"
    if "does not exist" in lower or "not supported" in lower:
        return "unsupported"
    return None


class DataAPI:
    def __init__(self, config, client=None):
        self.config = config
        self.client = client or aws.data_client(config)
        self.session_id = None
        self.in_transaction = False
        self.transaction_uncertain = False
        self.last_statement = 0.0

    def target(self):
        args = {"Database": self.config.get("database")}
        key = "ClusterIdentifier" if self.config.get("target") == "provisioned" else "WorkgroupName"
        args[key] = self.config.get("cluster" if key == "ClusterIdentifier" else "workgroup")
        if self.config.get("auth") == "secret":
            args["SecretArn"] = self.config.get("secret_arn")
        elif self.config.get("auth") == "db_user":
            args["DbUser"] = self.config.get("username")
        return args

    def execute(self, sql, operation, schema=None, *, parameters=None, editor_session=False):
        kind = statement(sql)
        control = kind in TX_START | TX_END
        if control and not editor_session:
            raise PluginError("Data API transactions require a retained SQL editor session")
        # ROLLBACK TO is not a transaction boundary and Redshift has no savepoints.
        if control and not re.fullmatch(
            r"(?i)(?:BEGIN(?:\s+(?:WORK|TRANSACTION))?|START\s+TRANSACTION|"
            r"(?:COMMIT|END|ROLLBACK|ABORT)(?:\s+(?:WORK|TRANSACTION))?)",
            sqlparse.format(sql, strip_comments=True).strip().rstrip(";").strip(),
        ):
            raise PluginError("Unsupported Data API transaction command")
        if self.transaction_uncertain and kind not in {"ROLLBACK", "ABORT"}:
            raise PluginError("Data API transaction outcome is uncertain; roll back or close this SQL tab")
        if self.in_transaction and kind not in TX_START | TX_END | {"SELECT", "INSERT", "UPDATE", "DELETE", "MERGE", "EXPLAIN", "SHOW"}:
            raise PluginError("This SQL command is unavailable inside an explicit Data API transaction")
        if kind in TX_START and self.in_transaction:
            raise PluginError("A Data API transaction is already open")
        if kind in TX_END and not (self.session_id and (self.in_transaction or self.transaction_uncertain)):
            raise PluginError("No Data API transaction is open in this tab")
        if schema and kind not in TX_END:
            # SET and the statement must share the API session, without a batch SQL splitter.
            self._execute("SET search_path TO " + identifier(schema), operation)
        if control:
            self.transaction_uncertain = True
        result = self._execute("BEGIN" if kind == "START" else sql, operation, parameters=parameters)
        if control:
            if kind in TX_START and not self.session_id:
                raise PluginError("Data API did not return a session for the transaction; close this SQL tab")
            self.in_transaction = kind in TX_START
            self.transaction_uncertain = False
        return result

    def execute_batch(self, queries, operation, schema=None, *, parameters=None):
        if self.in_transaction or self.transaction_uncertain:
            raise PluginError("Run batch statements individually while a Data API transaction is open")
        if not 1 <= len(queries) <= 40:
            raise PluginError("A Data API batch must contain 1 to 40 statements", -32602)
        if any(statement(sql) in TX_START | TX_END | {"TRUNCATE"} for sql in queries):
            raise PluginError("A Data API batch owns its transaction; run transaction controls and TRUNCATE separately")
        if schema:
            self._execute("SET search_path TO " + identifier(schema), operation)
        return self._execute(queries, operation, parameters=parameters)

    def execute_stateless(self, sql, operation):
        return self._execute(sql, operation, keepalive=False)

    def _execute(self, sql, operation, *, parameters=None, keepalive=True):
        operation.check()
        # A session already binds the database, target and DB authentication.
        destination = {"SessionId": self.session_id} if self.session_id else self.target()
        batch = isinstance(sql, list)
        args = dict(destination, ClientToken=str(uuid.uuid4()))
        if keepalive:
            args["SessionKeepAliveSeconds"] = 60
        if parameters:
            args["Parameters"] = parameters
        if batch:
            args.update(Sqls=sql, ExecutionMode="TRANSACTION")
        else:
            args["Sql"] = sql
        # Botocore retries this same request and ClientToken with standard jitter/backoff.
        try:
            submit = self.client.batch_execute_statement if batch else self.client.execute_statement
            response = submit(**args)
        except ClientError as error:
            details = error.response.get("Error", {})
            if (self.session_id and details.get("Code") == "ValidationException"
                    and EXPIRED_DATA_API_SESSION.search(details.get("Message", ""))):
                self.in_transaction = self.transaction_uncertain = False
                raise PluginError(
                    "The Redshift Data API session expired. This statement was not submitted. "
                    "Open a new SQL tab to start a new session."
                ) from None
            raise
        statement_id = response["Id"]
        self.session_id = response.get("SessionId", self.session_id)
        self.last_statement = time.monotonic()
        finished = False

        def cancel():
            try:
                self.client.cancel_statement(Id=statement_id)
            except Exception:
                pass

        with operation.lock:
            operation.callback = cancel
        try:
            delay = 0.1
            while True:
                operation.check()
                status = self.client.describe_statement(Id=statement_id)
                state = status["Status"]
                if state in ("FAILED", "ABORTED"):
                    finished = True
                    if batch:
                        return [(None, f"Data API batch {state.lower()}; statement ID {statement_id}. "
                                       "The batch did not complete successfully.", None) for _ in sql]
                    category = classify_statement_error_text(status.get("Error"))
                    if category == "insufficient_privileges":
                        message = (
                            "The database identity lacks permission for this operation "
                            f"(Data API statement ID {statement_id})."
                        )
                    else:
                        message = (
                            f"Data API SQL {state.lower()}; statement ID {statement_id}. "
                            "Inspect Redshift query history for details."
                        )
                    raise StatementError(message, category=category)
                if state == "FINISHED":
                    finished = True
                    self.last_statement = time.monotonic()
                    break
                if state not in ("SUBMITTED", "PICKED", "STARTED"):
                    raise PluginError("Unexpected Data API statement status; outcome uncertain")
                operation.event.wait(random.uniform(delay / 2, delay))
                delay = min(2, delay * 1.7)
            if not batch:
                return self._result(statement_id, status, operation)
            substatements = status.get("SubStatements", [])
            if len(substatements) != len(sql):
                raise PluginError("Data API batch finished but returned unexpected statement metadata")
            remaining_rows, remaining_bytes = self.config.get("max_rows"), self.config.get("max_bytes")
            results = []
            for sub in substatements:
                result = self._result(sub["Id"], sub, operation, limits=(remaining_rows, remaining_bytes))
                remaining_rows -= len(result.rows)
                remaining_bytes -= result.size
                duration = sub.get("Duration", -1)
                results.append((result, None, duration / 1_000_000 if duration >= 0 else None))
            return results
        except Exception:
            if not finished:
                cancel()
                # Never resubmit SQL or switch transport following an uncertain response.
            raise
        finally:
            with operation.lock:
                operation.callback = None

    def _result(self, statement_id, status, operation, *, limits=None):
        result = Result(affected=max(0, status.get("ResultRows", 0)))
        if not status.get("HasResultSet"):
            return result
        result.affected = 0
        token = None
        while True:
            operation.check()
            page_args = {"Id": statement_id}
            if token:
                page_args["NextToken"] = token
            page = self.client.get_statement_result(**page_args)
            if not result.columns:
                result.columns = [c.get("label") or c.get("name", "") for c in page["ColumnMetadata"]]
                result.types = [c.get("typeName", "unknown") for c in page["ColumnMetadata"]]
            for row in page.get("Records", []):
                if not result.add([api_value(cell, result.types[i]) for i, cell in enumerate(row)],
                                  self.config, limits=limits):
                    break
            token = page.get("NextToken")
            if result.truncated or not token:
                return result

    def close(self):
        if (self.session_id and (self.in_transaction or self.transaction_uncertain)
                and time.monotonic() - self.last_statement < 60):
            try:
                self._execute("ROLLBACK", Operation(5))
            except Exception:
                pass  # An unreachable session only has its bounded server keepalive.
        # Data API has no close-session operation; server expiry is bounded to 60 seconds.
        self.session_id = None
        self.in_transaction = self.transaction_uncertain = False
        self.client.close()


def backend(config):
    return Direct(config) if config.get("mode") == "direct" else DataAPI(config)
