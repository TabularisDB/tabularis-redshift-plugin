import time
import json
from unittest.mock import Mock
import boto3
from botocore.stub import Stubber, ANY
from botocore.awsrequest import AWSResponse
from botocore.config import Config as SDKConfig
from botocore.exceptions import ClientError
import pytest
from redshift_plugin.backends import DataAPI
from redshift_plugin.operations import Operation
from redshift_plugin.config import PluginError

SID = '12345678-1234-1234-1234-123456789abc'


def test_official_api_model_pagination_and_precision(api_config):
    client = boto3.client('redshift-data', region_name='eu-west-1', aws_access_key_id='fixture', aws_secret_access_key='fixture')
    stub = Stubber(client)
    stub.add_response('execute_statement', {'Id': SID}, dict(Database='dev',WorkgroupName='test-workgroup',Sql='select 1',ClientToken=ANY,SessionKeepAliveSeconds=60))
    stub.add_response('describe_statement', {'Id':SID,'Status':'FINISHED','HasResultSet':True,'ResultRows':2}, {'Id':SID})
    meta=[{'name':'n','typeName':'numeric'}]
    stub.add_response('get_statement_result', {'ColumnMetadata':meta,'Records':[[{'stringValue':'123.00000000000001'}]],'NextToken':'next'}, {'Id':SID})
    stub.add_response('get_statement_result', {'ColumnMetadata':meta,'Records':[[{'isNull':True}]]}, {'Id':SID,'NextToken':'next'})
    with stub:
        result = DataAPI(api_config,client).execute('select 1',Operation(10))
    stub.assert_no_pending_responses()
    assert result.rows == [['123.00000000000001'], [None]]
    assert result.types == ['numeric']


def test_data_api_varbyte_base64_and_blob_match_direct_encoding(api_config):
    client = Mock()
    client.execute_statement.return_value = {"Id": SID}
    client.describe_statement.return_value = {"Status": "FINISHED", "HasResultSet": True}
    client.get_statement_result.return_value = {
        "ColumnMetadata": [{"name": "binary", "typeName": "varbyte"},
                           {"name": "text", "typeName": "varchar"}],
        "Records": [[{"stringValue": "AP8="}, {"stringValue": "00FF"}],
                    [{"blobValue": b"\x00\xff"}, {"stringValue": ""}],
                    [{"stringValue": ""}, {"isNull": True}],
                    [{"isNull": True}, {"stringValue": "NULL"}]],
    }
    result = DataAPI(api_config, client).execute("SELECT 1", Operation(10))
    assert result.types == ["varbyte", "varchar"]
    assert result.rows == [["base64:AP8=", "00FF"], ["base64:AP8=", ""],
                           ["base64:", None], [None, "NULL"]]


def test_data_api_geometry_unwraps_base64_encoded_hex():
    from redshift_plugin.results import api_value

    field = {"stringValue": "MDEwMTAwMDAyMEU2MTAwMDAwMDAwMDAwMDAwMDAwRjAzRjAwMDAwMDAwMDAwMDAwNDA="}
    assert api_value(field, "geometry") == "0101000020E6100000000000000000F03F0000000000000040"


def test_cancel_is_remote_and_no_reexecution(api_config):
    client = Mock()
    client.execute_statement.return_value = {'Id':SID}
    op = Operation(10)
    def describe(**kwargs):
        op.event.set()
        return {'Status':'STARTED'}
    client.describe_statement.side_effect = describe
    with pytest.raises(PluginError, match='uncertain'):
        DataAPI(api_config,client).execute('update t set x=1',op)
    client.cancel_statement.assert_called_once_with(Id=SID)
    assert client.execute_statement.call_count == 1


def test_sql_failure_redacts_server_error(api_config):
    client=Mock()
    client.execute_statement.return_value={'Id':SID}
    client.describe_statement.return_value={'Status':'FAILED','Error':'secret sql password'}
    with pytest.raises(PluginError) as error:
        DataAPI(api_config,client).execute('select 1',Operation(10))
    assert 'secret sql' not in str(error.value)
    client.cancel_statement.assert_not_called()


def test_no_results_and_session_reuse(api_config):
    client=Mock()
    client.execute_statement.return_value={'Id':SID,'SessionId':SID}
    client.describe_statement.return_value={'Status':'FINISHED','HasResultSet':False,'ResultRows':7}
    db=DataAPI(api_config,client)
    assert db.execute('delete from t',Operation(10)).affected == 7
    db.execute('select 1',Operation(10))
    calls=client.execute_statement.call_args_list
    assert calls[0].kwargs['ClientToken'] != calls[1].kwargs['ClientToken']
    assert calls[1].kwargs == {
        'SessionId': SID, 'Sql': 'select 1', 'ClientToken': calls[1].kwargs['ClientToken'],
        'SessionKeepAliveSeconds': 60,
    }
    client.get_statement_result.assert_not_called()
    db.close()
    assert db.session_id is None


def test_expired_data_api_session_reports_rejection_without_resubmitting(api_config):
    client = Mock()
    client.execute_statement.side_effect = ClientError({
        "Error": {"Code": "ValidationException", "Message": f"Session {SID} has expired."}
    }, "ExecuteStatement")
    db = DataAPI(api_config, client)
    db.session_id = SID

    with pytest.raises(PluginError, match="session expired.*not submitted") as failure:
        db.execute("GRANT SELECT ON fixture TO reader", Operation(10))

    assert SID not in str(failure.value)
    client.execute_statement.assert_called_once()
    client.describe_statement.assert_not_called()


def test_timeout_before_submit(api_config):
    client=Mock()
    op=Operation(1)
    op.deadline=time.monotonic()-1
    with pytest.raises(PluginError):
        DataAPI(api_config,client).execute('select 1',op)
    client.execute_statement.assert_not_called()


def test_target_auth_combinations(api_config):
    db=DataAPI(api_config,Mock())
    api_config.values.update(target='provisioned',cluster='test-cluster',auth='db_user',username='reader')
    assert db.target() == dict(Database='dev',ClusterIdentifier='test-cluster',DbUser='reader')
    api_config.values.update(auth='secret',secret_arn='arn:aws:secretsmanager:eu-west-1:123456789012:secret:test')
    assert 'DbUser' not in db.target()
    assert 'SecretArn' in db.target()


def test_sdk_throttle_retry_reuses_client_token(monkeypatch):
    client=boto3.client('redshift-data',region_name='eu-west-1',aws_access_key_id='fixture',aws_secret_access_key='fixture',config=SDKConfig(retries={'mode':'standard','total_max_attempts':3}))
    sent=[]
    class Raw:
        def __init__(self,payload): self.payload=payload
        def stream(self,*args,**kwargs): yield json.dumps(self.payload).encode()
    def send(request):
        sent.append(json.loads(request.body))
        if len(sent)==1:
            return AWSResponse(request.url,400,{},Raw({'__type':'ThrottlingException','message':'fixture throttle'}))
        return AWSResponse(request.url,200,{},Raw({'Id':SID}))
    monkeypatch.setattr(client._endpoint.http_session,'send',send)
    monkeypatch.setattr('botocore.endpoint.time.sleep',lambda _:None)
    client.execute_statement(Database='dev',WorkgroupName='test-workgroup',Sql='select 1',ClientToken='fixed-execution-token')
    assert len(sent)==2
    assert sent[0]['ClientToken']==sent[1]['ClientToken']=='fixed-execution-token'
    client.close()


def test_accepted_statement_lost_poll_does_not_resubmit(api_config):
    client=Mock()
    client.execute_statement.return_value={'Id':SID}
    client.describe_statement.side_effect=TimeoutError('fixture')
    with pytest.raises(TimeoutError):
        DataAPI(api_config,client).execute('delete from t',Operation(10))
    assert client.execute_statement.call_count==1
    client.cancel_statement.assert_called_once_with(Id=SID)


@pytest.mark.parametrize('sql',['BEGIN','START TRANSACTION','END','-- comment\nABORT'])
def test_api_transactions_not_falsely_reported_supported(api_config,sql):
    client=Mock()
    with pytest.raises(PluginError,match='transactions'):
        DataAPI(api_config,client).execute(sql,Operation(10))
    client.execute_statement.assert_not_called()


def test_explicit_transactions_share_session_and_release_rolls_back(api_params):
    from redshift_plugin.service import Service

    client = Mock()
    client.execute_statement.return_value = {"Id": SID, "SessionId": SID}
    client.describe_statement.return_value = {"Status": "FINISHED", "HasResultSet": False}
    service = Service(lambda config: DataAPI(config, client))

    def run(sql):
        return service.handle("execute_query", {
            "params": api_params, "session_id": "tx", "query": sql,
        }, Operation(10))

    try:
        assert run("BEGIN")["in_transaction"]
        assert run("INSERT INTO fixture VALUES (1)")["in_transaction"]
        with pytest.raises(PluginError, match="unavailable"):
            run("TRUNCATE fixture")
        assert run("COMMIT")["in_transaction"] is False
        assert run("BEGIN")["in_transaction"]
        service.handle("release_session", {"session_id": "tx"}, Operation(10))
        assert not service.sessions
        calls = [call.kwargs for call in client.execute_statement.call_args_list]
        assert [call["Sql"] for call in calls] == [
            "BEGIN", "INSERT INTO fixture VALUES (1)", "COMMIT", "BEGIN", "ROLLBACK",
        ]
        assert all(call["SessionId"] == SID for call in calls[1:])
        assert len({call["ClientToken"] for call in calls}) == len(calls)
    finally:
        service.close()


def test_uncertain_commit_allows_only_rollback(api_config):
    client = Mock()
    client.execute_statement.return_value = {"Id": SID, "SessionId": SID}
    client.describe_statement.side_effect = [
        {"Status": "FINISHED"}, TimeoutError(), {"Status": "FINISHED"},
    ]
    db = DataAPI(api_config, client)
    db.execute("BEGIN", Operation(10), editor_session=True)
    with pytest.raises(TimeoutError):
        db.execute("COMMIT", Operation(10), editor_session=True)
    assert db.transaction_uncertain
    with pytest.raises(PluginError, match="uncertain"):
        db.execute("SELECT 1", Operation(10))
    db.execute("ROLLBACK", Operation(10), editor_session=True)
    assert not db.in_transaction and not db.transaction_uncertain
    client.cancel_statement.assert_called_once_with(Id=SID)


def test_native_transactional_batch_parameters_and_retained_pages(api_params):
    from redshift_plugin.service import Service

    client = boto3.client("redshift-data", region_name="eu-west-1",
                          aws_access_key_id="fixture", aws_secret_access_key="fixture")
    stub = Stubber(client)
    queries = ["SELECT CAST(:number AS INTEGER)", "UPDATE fixture SET n = :number"]
    stub.add_response("batch_execute_statement", {"Id": SID, "SessionId": SID}, {
        "Database": "dev", "WorkgroupName": "test-workgroup", "Sqls": queries,
        "ClientToken": ANY, "SessionKeepAliveSeconds": 60, "ExecutionMode": "TRANSACTION",
        "Parameters": [{"name": "number", "value": "42"}],
    })
    stub.add_response("describe_statement", {"Id": SID, "Status": "FINISHED", "SubStatements": [
        {"Id": SID + ":1", "Status": "FINISHED", "HasResultSet": True, "Duration": 2000000},
        {"Id": SID + ":2", "Status": "FINISHED", "HasResultSet": False, "ResultRows": 1},
    ]}, {"Id": SID})
    stub.add_response("get_statement_result", {
        "ColumnMetadata": [{"name": "n", "typeName": "integer"}],
        "Records": [[{"longValue": 42}], [{"longValue": 43}]],
    }, {"Id": SID + ":1"})
    service = Service(lambda config: DataAPI(config, client))
    params = {"params": api_params, "queries": queries, "parameters": {"number": "42"}, "limit": 1, "session_id": "batch"}
    try:
        with stub:
            first = service.handle("execute_query_batch", params, Operation(10))
            second = service.handle("execute_query_batch", dict(params, page=2), Operation(10))
            back = service.handle("execute_query_batch", params, Operation(10))
            all_rows = service.handle("execute_query_batch", dict(params, limit=None), Operation(10))
        assert first["results"][0]["result"]["rows"] == [[42]]
        assert second["results"][0]["result"]["rows"] == [[43]]
        assert first["results"][0]["execution_time_ms"] == 2
        assert first["results"][1]["result"]["affected_rows"] == 1
        assert all_rows["results"][0]["result"]["rows"] == [[42], [43]]
        assert back == first and not first["in_transaction"]
        stub.assert_no_pending_responses()
    finally:
        service.close()


def test_failed_batch_reports_each_item_and_rejects_transaction_controls(api_config):
    client = Mock()
    client.batch_execute_statement.return_value = {"Id": SID}
    client.describe_statement.return_value = {"Status": "FAILED", "Error": "private value"}
    db = DataAPI(api_config, client)
    for sql in ("ROLLBACK", "TRUNCATE fixture"):
        with pytest.raises(PluginError, match="owns its transaction"):
            db.execute_batch(["SELECT 1", sql], Operation(10))
    client.batch_execute_statement.assert_not_called()
    results = db.execute_batch(["SELECT 1", "UPDATE fixture SET n = 1"], Operation(10))
    assert len(results) == 2
    assert all(result is None and SID in error and "private value" not in error
               for result, error, _ in results)
