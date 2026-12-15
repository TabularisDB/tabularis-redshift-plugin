from unittest.mock import Mock
import pytest
from redshift_connector.config import FC_BINARY, FC_TEXT
from redshift_connector.utils.oids import RedshiftOID
from redshift_connector.utils.type_utils import text_recv
from redshift_plugin.backends import CATALOG_FETCH_ROWS, Direct, connect_direct
from redshift_plugin.config import Config
from redshift_plugin.operations import Operation


class Cursor:
    description=[('n',1700)]
    rowcount=3
    def __init__(self, connection):
        self.connection=connection
    def __enter__(self):
        return self
    def __exit__(self,*args):
        return False
    def execute(self,sql):
        self.connection.commands.append(sql)
        if sql=='BEGIN': self.connection.in_transaction=True
        if sql in ('COMMIT','ROLLBACK'): self.connection.in_transaction=False
    def fetchone(self):
        return [123]
    def fetchmany(self,size):
        rows = self.connection.rows[:size]
        del self.connection.rows[:size]
        return rows


class Connection:
    def __init__(self):
        self.commands=[]
        self.rows=[[1],[2],[3]]
        self.in_transaction=False
        self.closed=False
        self.redshift_types = {RedshiftOID.VARBYTE: (FC_TEXT, text_recv),
                               RedshiftOID.VARCHAR: (FC_TEXT, text_recv)}
    def cursor(self): return Cursor(self)
    def close(self): self.closed=True
    def rollback(self): self.in_transaction=False
    def __enter__(self): return self
    def __exit__(self,*args): self.close()


def test_direct_bounds_driver_buffer_and_preserves_transaction(direct_params):
    config=Config.parse(direct_params)
    connection=Connection()
    db=Direct(config,lambda _:connection)
    result=db.execute('select 1',Operation(10))
    assert result.rows==[[1],[2],[3]]
    fetches = [sql for sql in connection.commands if sql.startswith("FETCH")]
    assert len(fetches) == 4 and all(sql.startswith("FETCH FORWARD 1 ") for sql in fetches)
    assert 'BEGIN' in connection.commands and 'COMMIT' in connection.commands
    assert not connection.in_transaction
    connection.commands.clear()
    connection.in_transaction=True
    connection.rows=[[4]]
    db.execute('select 4',Operation(10))
    assert 'BEGIN' not in connection.commands and 'COMMIT' not in connection.commands
    assert connection.in_transaction
    db.close()
    assert connection.closed


def test_direct_catalog_fetches_bounded_batches(direct_params):
    connection = Connection()
    connection.rows = [[i] for i in range(CATALOG_FETCH_ROWS + 1)]
    db = Direct(Config.parse(direct_params), lambda _: connection)
    try:
        result = db.execute_catalog("SELECT table_name FROM svv_redshift_tables", Operation(10))
        assert result.rows == [[i] for i in range(CATALOG_FETCH_ROWS + 1)]
        fetches = [sql for sql in connection.commands if sql.startswith("FETCH")]
        assert len(fetches) == 2
        assert all(sql.startswith(f"FETCH FORWARD {CATALOG_FETCH_ROWS} ") for sql in fetches)
    finally:
        db.close()


def test_real_driver_options_no_iam_global_cache(direct_params,monkeypatch):
    direct_params['extra'].update(auth='iam',profile='explicit-test-only',region='eu-west-1',cluster='test-cluster')
    session=Mock()
    session.get_credentials.return_value.get_frozen_credentials.return_value=Mock(access_key='fixture-key',secret_key='fixture-secret',token='fixture-token')
    monkeypatch.setattr('redshift_plugin.backends.aws.session',lambda _:session)
    connect=Mock(return_value=Connection())
    monkeypatch.setattr('redshift_plugin.backends.redshift_connector.connect',connect)
    connect_direct(Config.parse(direct_params))
    options=connect.call_args.kwargs
    assert options['iam_disable_cache'] is True
    assert options['numeric_to_float'] is False
    assert options['sslmode']=='verify-full'
    assert options['session_token']=='fixture-token'


def test_direct_cancel_targets_own_backend(direct_params):
    config=Config.parse(direct_params)
    connection=Connection()
    control=Connection()
    clients=iter([connection,control])
    db=Direct(config,lambda _:next(clients))
    operation=Operation(10)
    original=connection.cursor
    def cursor():
        c=original()
        run=c.execute
        def execute(sql):
            run(sql)
            if sql.startswith('DECLARE'):
                operation.cancel()
        c.execute=execute
        return c
    connection.cursor=cursor
    with pytest.raises(Exception):
        db.execute('select 1',operation)
    assert 'CANCEL 123' in control.commands


def test_direct_varbyte_uses_binary_decoder_per_connection(direct_params, monkeypatch):
    connection = Connection()
    untouched = Connection()
    monkeypatch.setattr("redshift_plugin.backends.redshift_connector.connect", lambda **_: connection)
    connect_direct(Config.parse(direct_params))
    wire_format, decode = connection.redshift_types[RedshiftOID.VARBYTE]
    assert wire_format == FC_BINARY
    for raw in (b"\x00\xff", b"6162", b""):
        assert decode(b"x" + raw + b"y", 1, len(raw)) == raw
    assert connection.redshift_types[RedshiftOID.VARCHAR] == (FC_TEXT, text_recv)
    assert untouched.redshift_types[RedshiftOID.VARBYTE] == (FC_TEXT, text_recv)


def test_begin_and_failed_transaction_rollback(direct_params):
    connection=Connection()
    db=Direct(Config.parse(direct_params),lambda _:connection)
    db.execute('BEGIN',Operation(10))
    assert db.in_transaction
    connection.commands.clear()
    db.execute('ROLLBACK',Operation(10),schema='public')
    assert connection.commands==['ROLLBACK']
    assert not db.in_transaction


@pytest.mark.parametrize("sql", ["SHOW search_path", "EXPLAIN SELECT 1", "CALL demo(1)"])
def test_direct_statement_rowsets_use_grid_without_declare(direct_params, sql):
    connection = Connection()
    db = Direct(Config.parse(direct_params), lambda _: connection)
    try:
        connection.commands.clear()
        result = db.execute(sql, Operation(10))
        assert connection.commands == [sql]
        assert result.page(2, 1)["rows"] == [[2]]
    finally:
        db.close()


def test_direct_refcursor_fetch_requires_a_transaction_and_a_bounded_count(direct_params):
    from redshift_plugin.config import PluginError

    connection = Connection()
    db = Direct(Config.parse(direct_params), lambda _: connection)
    try:
        with pytest.raises(PluginError, match="FETCH FORWARD"):
            db.execute("FETCH FORWARD 2 FROM c", Operation(10))
        db.execute("BEGIN", Operation(10))
        with pytest.raises(PluginError, match="FETCH FORWARD"):
            db.execute("FETCH ALL FROM c", Operation(10))
        result = db.execute('FETCH FORWARD 3 FROM "cursor name" /* page 2 */', Operation(10))
        assert result.rows == [[1], [2], [3]]
        db.execute("ROLLBACK", Operation(10))
        assert not db.in_transaction
    finally:
        db.close()
