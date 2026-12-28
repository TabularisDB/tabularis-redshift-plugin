"""Concurrent JSON-RPC line transport; stdout is reserved for protocol messages."""

from concurrent.futures import ThreadPoolExecutor
import json
import logging
import socket
import ssl
import sys
import threading
import time
from redshift_connector.error import InterfaceError, OperationalError
from .config import PluginError
from .catalog_store import CatalogStore, default_path
from .operations import Operation
from .service import Service


def direct_error(error):
    if not isinstance(error, (InterfaceError, OperationalError)):
        return None
    detail = error.args[0] if error.args and isinstance(error.args[0], str) else ""
    cause = error.args[1] if len(error.args) > 1 else None
    # Match SDK-generated diagnostics and return fixed messages instead of raw exceptions.
    if isinstance(cause, ssl.SSLCertVerificationError):
        if cause.verify_code in (62, 64):
            return "Redshift TLS hostname verification failed. Check whether the endpoint matches the server certificate."
        return "Redshift TLS certificate verification failed. Check the certificate chain presented by the endpoint."
    if isinstance(cause, ssl.SSLError) or detail == "Server refuses SSL":
        return "Redshift could not negotiate TLS. Check whether the endpoint or load balancer forwards the Redshift TLS handshake."
    if isinstance(cause, socket.gaierror) or detail == "Unable to determine ip for host %s port %s":
        return "Redshift endpoint could not be resolved. Check the DNS name and VPN connection."
    if isinstance(cause, TimeoutError) or detail == "connection time out":
        return "Timed out opening the Redshift connection. Check the network route and load balancer target."
    if detail.startswith("BrokenPipe: server socket closed") or detail == "connection is closed" or isinstance(
        cause, (ConnectionResetError, BrokenPipeError)
    ):
        return ("The Redshift connection closed unexpectedly. Open a new SQL tab and check the load balancer "
                "and idle timeout if it recurs. For writes, verify the SQL outcome before retrying.")
    if "no password was provided" in detail:
        return "Redshift requested a database password. Re-enter it in the connection settings."
    return None


def safe_error(error):
    if isinstance(error, PluginError):
        return {"code": error.code, "message": str(error)}
    name = type(error).__name__
    codes = {
        '28P01': 'Database authentication failed; check the selected database credentials.',
        '28000': 'Database authentication or authorization failed.',
        '42501': 'The database identity lacks permission for this operation.',
        '57014': 'Redshift cancelled the statement; inspect transaction state before continuing.',
        'AccessDeniedException': 'AWS denied access. Check the selected profile, role and service permissions.',
        'ValidationException': 'AWS rejected the Data API request parameters. Verify the database, target and region. If this happens in an existing SQL tab, reconnect to open a fresh Data API session.',
        'ExpiredTokenException': 'AWS temporary credentials expired. Refresh the named profile or replace temporary credentials, then reconnect.',
        'ThrottlingException': 'AWS throttling persisted after SDK retries. The SQL outcome may be uncertain; inspect query history before retrying.',
    }
    response = getattr(error, 'response', {})
    code = response.get('Error', {}).get('Code') if isinstance(response, dict) else None
    detail_message = None
    if not code and error.args and isinstance(error.args[0], dict):
        code = error.args[0].get('C')
        detail_message = error.args[0].get('M')
    if code in codes:
        return {'code': -32000, 'message': codes[code]}
    if code == 'XX000' and isinstance(detail_message, str) and 'insufficient privileges' in detail_message.lower():
        return {'code': -32000, 'message': codes['42501']}
    if message := direct_error(error):
        return {"code": -32000, "message": message}
    if name in ("SSOTokenLoadError", "UnauthorizedSSOTokenError", "TokenRetrievalError"):
        message = "AWS SSO login expired or missing. Run aws sso login --profile YOUR_TEST_PROFILE, then reconnect."
    elif name in ("NoCredentialsError", "PartialCredentialsError", "ProfileNotFound"):
        message = "AWS credentials are unavailable. Check the explicitly selected profile or temporary credentials."
    else:
        # SDK and SQL exception messages can contain SQL, tokens, URIs or passwords.
        message = f"{name}: request failed; check credentials, permissions, endpoint and Redshift query history. SQL outcome may be uncertain; do not retry mutations blindly."
    return {"code": -32000, "message": message}


class Server:
    def __init__(self, service=None, output=None):
        self.service = service or Service()
        self.output = output or sys.stdout
        self.output_lock = threading.Lock()
        self.lock = threading.Lock()
        self.active = {}
        self.pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="redshift")
        self.cancellers = ThreadPoolExecutor(max_workers=8, thread_name_prefix="cancel")
        self.stop_cleanup = threading.Event()
        self.cleanup = threading.Thread(target=self.cleanup_loop, name="session-expiry", daemon=True)
        self.cleanup.start()

    def cleanup_loop(self):
        while not self.stop_cleanup.wait(10):
            if hasattr(self.service, 'prune'):
                with self.service.lock:
                    try:
                        self.service.prune()
                    except Exception:
                        pass

    def write(self, response):
        with self.output_lock:
            self.output.write(json.dumps(response, ensure_ascii=False, allow_nan=False) + "\n")
            self.output.flush()

    def receive(self, line):
        try:
            request = json.loads(line)
        except (ValueError, TypeError):
            self.write(dict(jsonrpc="2.0", id=None, error={"code": -32700, "message": "Parse error"}))
            return
        if (not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or
                not isinstance(request.get("method"), str) or
                not isinstance(request.get("params", {}), dict) or
                ("id" in request and (isinstance(request["id"], bool) or not isinstance(request["id"], (str, int, type(None)))))):
            self.write(dict(jsonrpc="2.0", id=None, error={"code": -32600, "message": "Invalid request"}))
            return
        method, params = request["method"], request.get("params", {})
        if "id" not in request:
            if method == "cancel":
                target = params.get("id")
                if isinstance(target, (str, int)):
                    with self.lock:
                        operation = self.active.get(target)
                    if operation:
                        operation.event.set()
                        self.cancellers.submit(operation.cancel)
            return
        rid = request["id"]
        with self.lock:
            if rid in self.active or (method != "shutdown" and len(self.active) >= 8):
                self.write(dict(jsonrpc="2.0", id=rid, error={"code": -32000, "message": "Duplicate ID or request capacity exceeded"}))
                return
            if method == "shutdown":
                self.write(dict(jsonrpc="2.0", id=rid, result=None))
                return True
            try:
                timeout = max(1, min(3600, int((params.get("params") or {}).get("extra", {}).get("timeout", 60))))
            except (ValueError, TypeError, AttributeError):
                timeout = 60
            operation = Operation(timeout)
            self.active[rid] = operation
        self.pool.submit(self.run, rid, method, params, operation)

    def run(self, rid, method, params, operation):
        def expire():
            operation.event.set()
            self.cancellers.submit(operation.cancel)

        timer = threading.Timer(max(0.01, operation.deadline - time.monotonic()), expire)
        timer.daemon = True
        timer.start()
        try:
            response = dict(jsonrpc="2.0", id=rid, result=self.service.handle(method, params, operation))
        except Exception as error:
            response = dict(jsonrpc="2.0", id=rid, error=safe_error(error))
        try:
            self.write(response)
        except (BrokenPipeError, OSError):
            pass
        finally:
            timer.cancel()
            timer.join()
            with self.lock:
                self.active.pop(rid, None)

    def close(self):
        self.stop_cleanup.set()
        self.cleanup.join()
        with self.lock:
            operations = list(self.active.values())
        for operation in operations:
            operation.event.set()
            self.cancellers.submit(operation.cancel)
        self.pool.shutdown(wait=True)
        self.cancellers.shutdown(wait=True)
        self.service.close()

    def serve(self, stream):
        try:
            while True:
                line = stream.readline(1048577)
                if not line:
                    break
                if len(line) > 1048576:
                    self.write(dict(jsonrpc="2.0", id=None, error={"code": -32600, "message": "Request exceeds 1 MiB"}))
                    break
                if line.strip() and self.receive(line):
                    break
        finally:
            self.close()


def main():
    logging.disable(logging.CRITICAL)
    # Tabularis expects UTF-8 over pipes, including on Windows.
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    Server(Service(catalog_store=CatalogStore(default_path()))).serve(sys.stdin)
