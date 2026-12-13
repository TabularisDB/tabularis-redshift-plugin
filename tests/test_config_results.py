import datetime
import decimal
import json
import pytest
from redshift_plugin.config import Config, PluginError
from redshift_plugin.results import value, api_value, Result
from redshift_plugin.backends import statement


def test_config_roundtrip_and_no_fake_endpoint(api_params):
    c = Config.parse(json.loads(json.dumps(api_params)))
    assert c.get("mode") == "data_api"
    assert c.get("host") is None
    assert c.get("port") is None
    assert c.get("profile") == "explicit-test-only"


def test_mode_switch_requires_matching_auth(direct_params):
    direct_params['extra']['mode'] = 'data_api'
    with pytest.raises(PluginError, match="incompatible"):
        Config.parse(direct_params)


@pytest.mark.parametrize("field,value", [('mode','bad'),('timeout',0),('max_rows',100001),('tls','disable')])
def test_invalid_fields(direct_params, field, value):
    direct_params['extra'][field] = value
    with pytest.raises(PluginError):
        Config.parse(direct_params)


def test_explicit_aws_identity_required(api_params):
    del api_params['extra']['profile']
    with pytest.raises(PluginError, match="profile"):
        Config.parse(api_params)


@pytest.mark.parametrize("transport", [
    {"ssm_enabled": False, "ssm_target": "fixture"},
    {"ssh_enabled": True, "ssh_host": "bastion.example.invalid"},
    {"k8s_enabled": False, "k8s_resource_name": "fixture"},
])
def test_resolved_forwarding_requires_explicit_certificate_only_tls(direct_params, transport):
    direct_params.update(host="127.0.0.1", port=56222, **transport)
    with pytest.raises(PluginError, match="cannot verify the remote hostname"):
        Config.parse(direct_params)
    direct_params["extra"]["tls"] = "verify-ca"
    config = Config.parse(direct_params)
    assert (config.get("host"), config.get("port")) == ("127.0.0.1", 56222)


def test_standard_endpoint_overrides_legacy_extra(direct_params):
    direct_params.update(host="new.example.invalid", port=5440)
    config = Config.parse(direct_params)
    assert (config.get("host"), config.get("port")) == ("new.example.invalid", 5440)


def test_data_api_ignores_saved_tcp_fields(api_params):
    api_params.update(host="unused.example.invalid", port=5439)
    api_params["extra"].update(host="legacy.example.invalid", port="unused")
    config = Config.parse(api_params)
    assert (config.get("host"), config.get("port")) == (None, None)


@pytest.mark.parametrize(("target", "field"), [("provisioned", "cluster"), ("serverless", "workgroup")])
def test_data_api_uri_defines_destination(api_params, target, field):
    api_params.update(connection_uri=f"redshift-data://warehouse/dev?region=eu-west-1&target={target}",
                      host="warehouse", port=None)
    api_params["extra"].pop("mode")
    api_params["extra"].update(auth="data_api_iam", region="us-east-1")
    config = Config.parse(api_params)
    assert (config.get("mode"), config.get("target"), config.get(field), config.get("region")) == (
        "data_api", target, "warehouse", "eu-west-1")
    assert config.get("host") is None


def test_explicit_data_api_mode_ignores_saved_direct_url(api_params):
    api_params.update(connection_uri="redshift://old.example.com:5439/old_database",
                      host="old.example.com", port=5439, database="dashboard")
    api_params["extra"]["auth"] = "data_api_iam"
    config = Config.parse(api_params)
    assert (config.get("mode"), config.get("auth"), config.get("database")) == ("data_api", "iam", "dashboard")
    assert config.get("workgroup") == "test-workgroup"
    assert config.get("host") is None
    api_params["extra"].pop("region")
    with pytest.raises(PluginError, match="Required connection field: region"):
        Config.parse(api_params)


def test_explicit_direct_mode_ignores_saved_data_api_url(direct_params):
    direct_params["connection_uri"] = "redshift-data://old-workgroup/other?region=us-east-1&target=serverless"
    config = Config.parse(direct_params)
    assert (config.get("mode"), config.get("auth"), config.get("database")) == ("direct", "database", "dev")
    assert config.get("host") == "example.invalid"


def test_direct_uri_preserves_host_resolved_tunnel(direct_params):
    direct_params.update(connection_uri="redshift://warehouse.example.com:5439/dev",
                         host="127.0.0.1", port=52600, ssm_target="fixture")
    direct_params["extra"]["tls"] = "verify-ca"
    config = Config.parse(direct_params)
    assert (config.get("mode"), config.get("host"), config.get("port")) == ("direct", "127.0.0.1", 52600)


def test_uri_with_credentials_is_rejected_without_echo(direct_params):
    direct_params["connection_uri"] = "redshift://user:fixture-secret@warehouse.example.com:5439/dev"
    with pytest.raises(PluginError, match="Enter credentials separately") as error:
        Config.parse(direct_params)
    assert "fixture-secret" not in str(error.value)


def test_serverless_cannot_use_db_user(api_params):
    api_params['extra']['auth'] = 'db_user'
    with pytest.raises(PluginError, match="provisioned"):
        Config.parse(api_params)


def test_precision_and_nulls():
    assert [value(x) for x in [None, '', 'NULL', True, 2**60, decimal.Decimal('1.00000000000000001')]] == [None, '', 'NULL', True, str(2**60), '1.00000000000000001']
    assert value(b'\x00\xff') == 'base64:AP8='
    assert value(datetime.datetime(2025,1,1,tzinfo=datetime.timezone.utc)).endswith('+00:00')
    assert api_value({'longValue': 2**60}) == str(2**60)
    assert api_value({'isNull': True}) is None
    assert value('日本語') == '日本語'


def test_limits(api_config):
    api_config.values['max_rows'] = 2
    result = Result(columns=['n'])
    assert result.add([1], api_config)
    assert result.add([2], api_config)
    assert not result.add([3], api_config)
    assert result.page(2,1)['rows'] == [[2]]
    assert result.truncated
    api_config.values['max_bytes'] = 1
    assert not Result().add(['too large'], api_config)


def test_sql_split_respects_literals_and_comments():
    assert statement("select ';' /* ; */") == 'SELECT'
    with pytest.raises(PluginError, match="one SQL"):
        statement('select 1; delete from x')
