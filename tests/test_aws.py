from unittest.mock import Mock
import os
import pytest
from redshift_plugin import aws
from redshift_plugin.config import PluginError


def test_explicit_profiles_and_regions_do_not_mutate_environment(api_config,monkeypatch):
    calls=[]
    def session(**kwargs):
        calls.append(kwargs)
        sdk=Mock()
        sdk._session.full_config={'profiles':{}}
        return sdk
    monkeypatch.setattr(aws.boto3,'Session',session)
    before=dict(os.environ)
    aws.session(api_config)
    api_config.values.update(profile='second-test-profile',region='us-east-1')
    aws.session(api_config)
    assert calls==[dict(profile_name='explicit-test-only',region_name='eu-west-1'),dict(profile_name='second-test-profile',region_name='us-east-1')]
    assert dict(os.environ)==before


def test_interactive_mfa_cannot_consume_rpc_stdin(api_config,monkeypatch):
    sdk=Mock()
    sdk._session.full_config={'profiles':{'explicit-test-only':{'mfa_serial':'fixture'}}}
    monkeypatch.setattr(aws.boto3,'Session',lambda **kwargs:sdk)
    with pytest.raises(PluginError,match='stdin'):
        aws.session(api_config)
    sdk.get_credentials.assert_not_called()
