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
from .results import Result, api_value


CATALOG_FETCH_ROWS = 32
EXPIRED_DATA_API_SESSION = re.compile(
    r"\bsession(?:id| id)?(?: [0-9a-f-]{36})? (?:has expired|is expired)\b",
    re.IGNORECASE,
)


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
        if first in ("BEGIN", "END", "ABORT", "GRANT", "REVOKE"):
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
        allowed = {"SELECT", "INSERT", "UPDATE", "DELETE", "CREATE", "ALTER", "DROP",
                   "TRUNCATE", "COMMIT", "ROLLBACK", "BEGIN", "START", "END", "ABORT", "GRANT", "REVOKE"}
        if kind not in allowed:
            raise PluginError("Direct supports SELECT, DML, DDL and transaction statements; this statement type is not supported")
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


class DataAPI:
    def __init__(self, config, client=None):
        self.config = config
        self.client = client or aws.data_client(config)
        self.session_id = None
        self.in_transaction = False

    def target(self):
        args = {"Database": self.config.get("database")}
        key = "ClusterIdentifier" if self.config.get("target") == "provisioned" else "WorkgroupName"
        args[key] = self.config.get("cluster" if key == "ClusterIdentifier" else "workgroup")
        if self.config.get("auth") == "secret":
            args["SecretArn"] = self.config.get("secret_arn")
        elif self.config.get("auth") == "db_user":
            args["DbUser"] = self.config.get("username")
        return args

    def execute(self, sql, operation, schema=None):
        kind = statement(sql)
        first = next((token.value.upper() for token in sqlparse.parse(sql)[0].flatten()
                      if not token.is_whitespace and token.ttype not in sqlparse.tokens.Comment), "")
        if kind in ("BEGIN", "START", "COMMIT", "ROLLBACK") or first in ("END", "ABORT", "BEGIN", "START", "COMMIT", "ROLLBACK"):
            raise PluginError("Data API editor transactions are not supported; use autocommit statements")
        if schema:
            # SET and the statement must share the API session, without a batch SQL splitter.
            self._execute("SET search_path TO " + identifier(schema), operation)
        return self._execute(sql, operation)

    def _execute(self, sql, operation):
        operation.check()
        # A session already binds the database, target and DB authentication.
        destination = {"SessionId": self.session_id} if self.session_id else self.target()
        args = dict(destination, Sql=sql, ClientToken=str(uuid.uuid4()), SessionKeepAliveSeconds=60)
        # Botocore retries this same request and ClientToken with standard jitter/backoff.
        try:
            response = self.client.execute_statement(**args)
        except ClientError as error:
            details = error.response.get("Error", {})
            if (self.session_id and details.get("Code") == "ValidationException"
                    and EXPIRED_DATA_API_SESSION.search(details.get("Message", ""))):
                raise PluginError(
                    "The Redshift Data API session expired. This statement was not submitted. "
                    "Open a new SQL tab to start a new session."
                ) from None
            raise
        statement_id = response["Id"]
        self.session_id = response.get("SessionId", self.session_id)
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
                    raise PluginError(f"Data API SQL {state.lower()}; statement ID {statement_id}. Inspect Redshift query history for details.")
                if state == "FINISHED":
                    finished = True
                    break
                if state not in ("SUBMITTED", "PICKED", "STARTED"):
                    raise PluginError("Unexpected Data API statement status; outcome uncertain")
                operation.event.wait(random.uniform(delay / 2, delay))
                delay = min(2, delay * 1.7)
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
                    if not result.add([api_value(cell, result.types[i]) for i, cell in enumerate(row)], self.config):
                        break
                token = page.get("NextToken")
                if result.truncated or not token:
                    break
            return result
        except Exception:
            if not finished:
                cancel()
                # Never resubmit SQL or switch transport following an uncertain response.
            raise
        finally:
            with operation.lock:
                operation.callback = None

    def close(self):
        # Data API has no close-session operation; server expiry is bounded to 60 seconds.
        self.session_id = None
        self.client.close()


def backend(config):
    return Direct(config) if config.get("mode") == "direct" else DataAPI(config)
