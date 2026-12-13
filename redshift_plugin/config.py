"""Validate isolated connection settings without logging credential material."""

from dataclasses import dataclass, field
import hashlib
import json
import math
import re
from urllib.parse import parse_qsl, unquote, urlsplit


class PluginError(Exception):
    def __init__(self, message, code=-32000):
        super().__init__(message)
        self.code = code


def cache_retention_minutes(value):
    try:
        minutes = float(value)
        if not isinstance(value, bool) and math.isfinite(minutes) and minutes >= 0:
            return minutes
    except (TypeError, ValueError, OverflowError):
        pass
    raise PluginError("Schema cache retention must be a non-negative number of minutes", -32602)


def uri_settings(uri):
    """Parse a non-secret destination URI. Authentication remains in the Keychain."""
    try:
        url = urlsplit(uri)
        if (any(ord(char) < 32 for char in uri) or not url.hostname
                or url.username is not None or url.password is not None
                or url.fragment or not url.path.startswith("/")):
            raise ValueError()
        database = unquote(url.path[1:], errors="strict")
        if not database.strip() or "/" in database or any(ord(char) < 32 for char in database):
            raise ValueError()
        if url.scheme == "redshift" and url.port is not None and not url.query and ";" not in url.path:
            if not re.fullmatch(r"[a-zA-Z0-9._:-]+", url.hostname):
                raise ValueError()
            return dict(mode="direct", host=url.hostname, port=url.port, database=database)
        if url.scheme == "redshift-data" and url.port is None:
            pairs = parse_qsl(url.query, strict_parsing=True, errors="strict", max_num_fields=2)
            options = dict(pairs)
            if len(pairs) != 2 or set(options) != {"region", "target"}:
                raise ValueError()
            if not re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]+)+-[0-9]+", options["region"]):
                raise ValueError()
            key = {"provisioned": "cluster", "serverless": "workgroup"}.get(options["target"])
            if key and re.fullmatch(r"[a-z][a-z0-9-]*", url.hostname):
                return dict(mode="data_api", database=database, **options, **{key: url.hostname})
    except (ValueError, TypeError, UnicodeError, AttributeError):
        pass
    raise PluginError(
        "Use redshift://host:port/database or redshift-data://target/database?region=REGION"
        "&target=provisioned|serverless. Enter credentials separately.", -32602,
    )


@dataclass(repr=False)
class Config:
    values: dict = field(repr=False)
    connection_id: str
    fingerprint: str
    uses_ssm_forwarding: bool = False
    uses_tcp_forwarding: bool = False

    def get(self, name, default=None):
        return self.values.get(name, default)

    def ssm_catalog_fingerprint(self, identity):
        # The authenticated server identity replaces the local forwarding route.
        settings = {key: value for key, value in self.values.items() if key not in ("host", "port")}
        payload = json.dumps(("ssm", identity, settings), sort_keys=True).encode()
        return hashlib.sha256(payload).hexdigest()

    def persistent_catalog_scope(self, identity, scope):
        # Disk keys include the authenticated identity and only known public settings.
        fields = ("mode", "target", "auth", "database", "username", "tls", "region",
                  "cluster", "workgroup", "profile", "account_id", "aws_identity",
                  "max_rows", "max_bytes")
        if not self.uses_tcp_forwarding:
            fields += ("host", "port")
        settings = {key: self.values[key] for key in fields if key in self.values}
        payload = json.dumps((identity, settings, scope), sort_keys=True).encode()
        return hashlib.sha256(payload).hexdigest()

    @classmethod
    def parse(cls, params):
        if not isinstance(params, dict):
            raise PluginError("Connection params must be an object", -32602)
        extra = params.get("extra") or {}
        if not isinstance(extra, dict):
            raise PluginError("extra must be an object", -32602)
        values = {k: v for k, v in extra.items() if v not in (None, "")}
        if "schema_cache_minutes" in values:
            values["schema_cache_minutes"] = cache_retention_minutes(values["schema_cache_minutes"])
        uri = params.get("connection_uri")
        if uri:
            if not isinstance(uri, str):
                raise PluginError("Connection String must be text", -32602)
            mode = values.get("mode")
            uri_modes = {"redshift": "direct", "redshift-data": "data_api"}
            uri_mode = uri_modes.get(uri.partition(":")[0].lower())
            if mode in uri_modes.values() and uri_mode is not None and uri_mode != mode:
                # The host can restore a legacy Keychain URL after the form changes mode.
                uri = None
            else:
                imported = uri_settings(uri)
                values = {**imported, **values} if mode else {**values, **imported}
        if values.get("auth") == "direct_iam":
            if values.get("mode") == "data_api":
                raise PluginError("Select a Data API database authentication method.", -32602)
            values["auth"] = "iam"
        elif values.get("auth") == "data_api_iam":
            if values.get("mode") != "data_api":
                raise PluginError("Select a Direct SQL database authentication method.", -32602)
            values["auth"] = "iam"
        defaults = dict(mode="direct", target="provisioned", auth="iam" if values.get("mode") == "data_api" else "database",
                        aws_identity="profile", timeout=60,
                        max_rows=10000, max_bytes=8388608, tls="verify-full")
        for key, value in defaults.items():
            values.setdefault(key, value)
        for key in ("database", "username", "password"):
            if key not in extra and params.get(key) not in (None, "", []):
                values[key] = params[key]
        if values["mode"] == "direct":
            # Tabularis supplies a resolved tunnel's loopback address in the standard fields.
            if params.get("host"):
                values["host"] = params["host"].strip() if isinstance(params["host"], str) else params["host"]
                if not uri:
                    values.pop("port", None)
            if params.get("port") not in (None, ""):
                values["port"] = params["port"]
            values.setdefault("port", 5439)
        else:
            values.pop("host", None)
            values.pop("port", None)
        if isinstance(params.get("database"), str) and params["database"]:
            values["database"] = params["database"]
        for key, choices in {"mode": ("direct", "data_api"),
                             "target": ("provisioned", "serverless"),
                             "aws_identity": ("profile", "temporary"),
                             "tls": ("verify-full", "verify-ca")}.items():
            if values[key] not in choices:
                raise PluginError(f"Invalid {key}", -32602)
        limits = [("timeout", 1, 3600), ("max_rows", 1, 100000), ("max_bytes", 1024, 16777216)]
        if values["mode"] == "direct":
            limits.append(("port", 1, 65535))
        for key, low, high in limits:
            try:
                values[key] = int(values[key])
                if not low <= values[key] <= high:
                    raise ValueError()
            except (TypeError, ValueError):
                raise PluginError(f"{key} must be between {low} and {high}", -32602) from None
        required = ["database"]
        if values["mode"] == "direct":
            required += ["host"]
            allowed = ("database", "iam")
            if values["auth"] == "database":
                required += ["username", "password"]
        else:
            allowed = ("iam", "db_user", "secret")
            required += ["region", "cluster" if values["target"] == "provisioned" else "workgroup"]
            if values["auth"] == "secret":
                required += ["secret_arn"]
            if values["auth"] == "db_user":
                if values["target"] != "provisioned":
                    raise PluginError("DbUser authentication requires a provisioned cluster", -32602)
                required += ["username"]
        if values["auth"] not in allowed:
            raise PluginError("Authentication is incompatible with connection mode", -32602)
        if values["mode"] == "data_api" or values["auth"] == "iam":
            required += ["region"]
            required += (["profile"] if values["aws_identity"] == "profile" else
                         ["access_key_id", "secret_access_key", "session_token"])
            if values["mode"] == "direct":
                required += (["cluster", "username"] if values["target"] == "provisioned" else
                             ["workgroup", "account_id"])
        if params.get("read_only"):
            raise PluginError("Read-only query enforcement is not implemented. Use a DB role with restricted grants.")
        if (params.get("unix_socket_path") or params.get("socks5_proxy_host")
                or params.get("ssl_mode") == "disable"):
            raise PluginError("Use a TCP endpoint with TLS or a Tabularis TCP forwarding tunnel.")
        is_loopback = params.get("host") == "127.0.0.1"
        resolved_ssh = is_loopback and params.get("ssh_enabled")
        if params.get("ssm_enabled") or params.get("k8s_enabled") or (params.get("ssh_enabled") and not resolved_ssh):
            raise PluginError("Tabularis must resolve the tunnel before the plugin connects.")
        uses_ssm_forwarding = bool(is_loopback and params.get("ssm_target") and not resolved_ssh)
        forwarded = resolved_ssh or uses_ssm_forwarding or (is_loopback and params.get("k8s_resource_name"))
        if forwarded:
            if values["mode"] != "direct" or values["auth"] != "database":
                raise PluginError("Tabularis TCP forwarding requires Direct SQL with database credentials.")
            if params.get("port") in (None, ""):
                raise PluginError("Tabularis did not supply the local forwarding port.")
            if values["tls"] != "verify-ca":
                raise PluginError(
                    "The tunnel supplies a loopback address, so the Redshift connector cannot "
                    "verify the remote hostname. Choose TLS Certificate only explicitly to use forwarding."
                )
        for key in required:
            if not isinstance(values.get(key), str) or not values[key].strip():
                raise PluginError(f"Required connection field: {key}", -32602)
        digest = hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
        return cls(values, str(params.get("connection_id") or digest), digest,
                   uses_ssm_forwarding, bool(forwarded))
