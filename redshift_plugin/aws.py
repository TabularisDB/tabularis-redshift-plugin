"""Use explicit SDK sessions; never mutate the process AWS environment."""

import boto3
from botocore.config import Config as SDKConfig
from .config import PluginError


def session(config):
    if config.get("aws_identity") == "profile":
        # Named profiles support SSO, credential_process and refreshing AssumeRole.
        sdk = boto3.Session(profile_name=config.get("profile"), region_name=config.get("region"))
        # Reject interactive MFA before the provider can read the JSON-RPC stdin stream.
        profiles = sdk._session.full_config.get("profiles", {})
        profile = config.get("profile")
        visited = set()
        while profile and profile not in visited:
            visited.add(profile)
            settings = profiles.get(profile, {})
            if settings.get("mfa_serial"):
                raise PluginError("Interactive MFA profiles cannot read plugin stdin. Use an explicitly prepared temporary credential profile or credential_process.")
            profile = settings.get("source_profile")
        return sdk
    return boto3.Session(aws_access_key_id=config.get("access_key_id"),
                         aws_secret_access_key=config.get("secret_access_key"),
                         aws_session_token=config.get("session_token"),
                         region_name=config.get("region"))


def data_client(config):
    return session(config).client("redshift-data", config=SDKConfig(
        connect_timeout=5, read_timeout=10,
        retries={"mode": "standard", "total_max_attempts": 4}))
