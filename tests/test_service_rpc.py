import io
import json
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import pytest
from redshift_connector.error import InterfaceError, OperationalError
from redshift_plugin.service import Service
from redshift_plugin.operations import Operation
from redshift_plugin.results import Result
from redshift_plugin.rpc import Server, safe_error
from redshift_plugin.config import PluginError


@pytest.mark.parametrize(("error", "expected"), [
    (InterfaceError("Server refuses SSL"), "could not negotiate TLS"),
    (InterfaceError("BrokenPipe: server socket closed. fixture-secret"), "closed unexpectedly"),
    (InterfaceError("communication error", ConnectionResetError("fixture-secret")), "closed unexpectedly"),
    (OperationalError("connection time out", TimeoutError("fixture-secret")), "Timed out opening"),
    (InterfaceError("server requesting password authentication, but no password was provided"), "requested a database password"),
    (InterfaceError("fixture-secret"), "request failed"),
])
def test_direct_error_diagnostics_are_redacted(error, expected):
    message = safe_error(error)["message"]
    assert expected in message
    assert "fixture-secret" not in message


def test_direct_tls_hostname_error_survives_driver_wrapper():
    cause = ssl.SSLCertVerificationError("fixture-secret")
    cause.verify_code = 62
    message = safe_error(InterfaceError("communication error", cause))["message"]
    assert "hostname verification failed" in message
    assert "fixture-secret" not in message


class Fake:
    def __init__(self, config):
        self.config=config
        self.in_transaction=False
        self.calls=[]
        self.closed=False

    def execute(self, sql, operation, schema=None):
        self.calls.append(sql)
        return Result(columns=['n'],rows=[[1],[2],[3]])

    def close(self):
        self.closed=True


def test_pages_never_reexecute_and_release(direct_params):
    service=Service(Fake)
    params=dict(params=direct_params,session_id='editor',query='select 1',limit=1,page=1)
    service.handle('execute_query',params,Operation(10))
    client=service.sessions['editor'].client
    page=service.handle('execute_query',dict(params,page=2),Operation(10))
    assert page['result']['rows'] == [[2]]
    assert client.calls == ['select 1']
    service.release('editor')
    assert client.closed and not service.cache
    with pytest.raises(PluginError,match='NOT executed'):
        service.handle('execute_query',dict(params,page=2),Operation(10))
    service.close()


def test_connection_and_identity_isolation(direct_params,api_params):
    service=Service(Fake)
    def run(params,sid):
        return service.handle('execute_query',dict(params=params,session_id=sid,query='select 1'),Operation(10))
    with ThreadPoolExecutor(2) as pool:
        a=pool.submit(run,direct_params,'a')
        b=pool.submit(run,api_params,'b')
        a.result(); b.result()
    assert service.sessions['a'].client is not service.sessions['b'].client
    api_params['extra']['region']='us-east-1'
    with pytest.raises(PluginError,match='configuration changed'):
        run(api_params,'b')
    assert len(service.cache)==2
    service.close()


def test_bad_credentials_fail_test(direct_params):
    def fail(config):
        raise RuntimeError('password must never be shown')
    service=Service(fail)
    with pytest.raises(RuntimeError):
        service.handle('test_connection',dict(params=direct_params),Operation(10))
    assert not service.sessions
    assert 'password must' not in safe_error(RuntimeError('password must never be shown'))['message']


def test_rpc_concurrent_cancel_notification_and_eof():
    entered=threading.Event()
    class Blocking:
        closed=False
        def handle(self,method,params,operation):
            if method == 'long':
                entered.set()
                operation.event.wait(3)
                operation.check()
            return None
        def close(self):
            self.closed=True
    output=io.StringIO()
    service=Blocking()
    server=Server(service,output)
    server.receive(json.dumps(dict(jsonrpc='2.0',id=1,method='long')))
    assert entered.wait(1)
    server.receive('{"jsonrpc":"2.0","id":2,"method":"initialize"}')
    server.receive('{"jsonrpc":"2.0","method":"cancel","params":{"id":1}}')
    server.receive('{"jsonrpc":"2.0","method":"cancel","params":{"id":999}}')
    server.close()
    messages=[json.loads(line) for line in output.getvalue().splitlines()]
    assert {m['id'] for m in messages} == {1,2}
    assert next(m for m in messages if m['id']==1)['error']
    assert service.closed


def test_rpc_invalid_and_optional_methods():
    output=io.StringIO()
    server=Server(output=output)
    server.receive('not json')
    server.receive('[]')
    server.receive('{"jsonrpc":"2.0","method":"unknown","id":3}')
    server.close()
    errors={r['error']['code'] for r in map(json.loads,output.getvalue().splitlines())}
    assert errors == {-32700,-32600,-32601}


def test_rpc_shutdown_closes_transport_without_waiting_for_eof():
    output = io.StringIO()
    stream = io.StringIO(
        '{"jsonrpc":"2.0","id":"stop","method":"shutdown"}\n'
        '{"jsonrpc":"2.0","id":"later","method":"initialize"}\n'
    )
    Server(output=output).serve(stream)
    assert json.loads(output.getvalue()) == {"jsonrpc": "2.0", "id": "stop", "result": None}
    assert stream.readline()


def test_execution_identity_and_page_one_ambiguity(direct_params):
    service=Service(Fake)
    try:
        params = dict(params=direct_params, session_id='editor', query='select 1', limit=1, page=1)
        first = service.handle('execute_query', params, Operation(10))['result']
        second = service.handle('execute_query', dict(params, page=2), Operation(10))['result']
        repeated = service.handle('execute_query', params, Operation(10))['result']
        resized = service.handle('execute_query', dict(params, limit=2), Operation(10))['result']
        assert second['rows'] == [[2]]
        assert repeated == first
        assert resized['rows'] == [[1], [2]] and resized['execution_id'] == first['execution_id']
        explicit = service.handle('execute_query', dict(params, execution_id=first['execution_id']), Operation(10))['result']
        assert explicit == first
        assert len(service.sessions['editor'].client.calls) == 1
        new = service.handle('execute_query', dict(params, new_execution=True), Operation(10))['result']
        assert new['execution_id'] != first['execution_id']
        assert len(service.sessions['editor'].client.calls) == 2
    finally:
        service.close()


def test_repeated_first_page_does_not_rerun_statement_without_rows(direct_params):
    class Mutation(Fake):
        def execute(self, sql, operation, schema=None):
            self.calls.append(sql)
            return Result(affected=1)

    service = Service(Mutation)
    try:
        params = dict(params=direct_params, session_id='editor', query='delete from fixture', page=1)
        first = service.handle('execute_query', params, Operation(10))['result']
        assert first['affected_rows'] == 1
        with pytest.raises(PluginError, match='not executed again'):
            service.handle('execute_query', params, Operation(10))
        assert service.sessions['editor'].client.calls == ['delete from fixture']
    finally:
        service.close()


def test_idle_expiry_closes_session_and_invalidates_pages(direct_params):
    service=Service(Fake)
    params=dict(params=direct_params,session_id='editor',query='select 1')
    service.handle('execute_query',params,Operation(10))
    entry=service.sessions['editor']
    entry.touched-=301
    service.prune()
    assert entry.client.closed and not service.sessions and not service.cache
    service.close()
