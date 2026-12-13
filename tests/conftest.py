"""Offline fixtures: never inspect a user's AWS credential chain."""
import socket
import pytest
from redshift_plugin.config import Config


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Network access is forbidden in offline tests")
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.setenv("AWS_CONFIG_FILE", "/nonexistent/tabularis-offline-config")
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", "/nonexistent/tabularis-offline-credentials")


@pytest.fixture
def direct_params():
    return dict(driver="amazon-redshift", connection_id="test-connection", extra=dict(
        mode="direct", target="provisioned", host="example.invalid", database="dev",
        username="fixture", password="fixture-only", auth="database"))


@pytest.fixture
def api_params():
    return dict(driver="amazon-redshift", connection_id="api-connection", extra=dict(
        mode="data_api", target="serverless", workgroup="test-workgroup", database="dev",
        auth="iam", aws_identity="profile", profile="explicit-test-only", region="eu-west-1"))


@pytest.fixture
def api_config(api_params):
    return Config.parse(api_params)
