# Amazon Redshift for Tabularis

One plugin (`amazon-redshift`) with a per-connection choice between **Direct SQL
connection** and **AWS Redshift Data API**, using the official AWS Python connector
and boto3. Repository: `TabularisDB/tabularis-redshift-plugin`.

**Development preview.** Both backend adapters pass offline tests. The
[verification matrix](docs/TEST-MATRIX.md) records the remaining live and desktop
checks. Tabularis 0.36.0 reuses retained results when returning to page 1.
To intentionally rerun identical SQL while its previous result is retained,
open a new SQL tab. The [execution-identity proposal](docs/HOST-INTEGRATION.md)
would let the host distinguish paging from Run in the same tab.

Direct SQL can use Tabularis fixed TCP forwarding (SSH, AWS SSM, or a suitable
Kubernetes target) with database credentials and
explicit TLS **Certificate only**. TLS still verifies the certificate chain.
The hostname cannot be verified because Tabularis passes a loopback address to
the Python connector. Live database access through the updated forwarding routes is pending verification.

## Install the plugin bundle

Requires Tabularis **0.36.0 or later** and **CPython 3.13** matching the archive's
architecture. The tested host and its keychain contract are recorded in
[development status](docs/STATUS.md).

Build the local macOS Apple Silicon archive by following
[Development and verification](#development-and-verification). In `dist/`,
verify the archive with `shasum -a 256 -c amazon-redshift-0.1.0-darwin-arm64.zip.sha256`.
Extract its contents into:

```text
~/Library/Application Support/tabularis/plugins/drivers/amazon-redshift/
```

The directory must directly contain `.tabularium`, `plugin.py`, `redshift_plugin/`,
`_vendor/`, and `ui/dist/index.js`. The AWS SDK and connector are included.
Restart Tabularis or toggle the driver in Settings. If the application does not
find the right Python version, set the absolute path to Python 3.13 in the driver
settings. On Windows choose the x64 interpreter for the Windows x64 archive.
Linux uses `~/.local/share/tabularis/plugins/drivers/` and Windows uses
`%APPDATA%/tabularis/plugins/drivers/`. The same `plugin.py` entry applies on all
platforms. The bundle has no project signature or notarization.

## Connection configuration

Set **Schema cache retention (minutes)** in **Settings → Plugins → Amazon Redshift**.
The default is **30** and **0** disables caching. For a day, enter **1440**.
The duration has no configured upper limit. The plugin also keeps catalog
metadata in the OS cache directory so it can reuse fresh entries after an
app restart. SQL execution invalidates entries for that saved connection.
An authenticated identity probe verifies the Redshift namespace, database and
user before disk reuse. Local forwarding port changes preserve this identity.
The disk cache contains catalog metadata and opaque identifiers. Credentials
and query results are kept out of the disk cache.
The same field on the connection form overrides the plugin default for that
connection. Clear it to inherit the plugin setting.

Select **Direct SQL** under **Connection mode**, then enter Endpoint, Port and
Database or import them once using
**Connection String**. For example, paste
`redshift://warehouse.example.com:5439/dev`. Use the AWS JDBC address without
the `jdbc:` prefix or JDBC properties. Include the port for host-managed
forwarding. The imported URI itself is not needed on save. The editable
standard fields are saved, displayed on the connection card, and used by
SSH and SSM. Enter credentials separately in the keychain fields.

For Data API, select **Data API** under **Connection mode**, enter
Database, and fill in AWS region and cluster or workgroup under **AWS
destination**. Leave Endpoint blank and database tunnels disabled. The AWS
destination is stored in the plugin's extra fields and restored on edit.
Tabularis 0.36.0 does not render these custom destination fields on the card.

Older connections with a stored URI can still connect. To replace a stored
Direct URI with standard fields, re-import the address once and save.
The selected connection mode takes precedence over a legacy URI saved for
the other mode. Data API still requires its own region and destination.
**Test Connection** executes SELECT 1.

| Setting | Direct SQL | Data API |
|---|---|---|
| Destination | Actual endpoint, explicit port, database | Region, cluster identifier or Serverless workgroup, database |
| DB authentication | Database credentials or IAM temporary credentials | IAM-derived identity, provisioned DB user, or Secrets Manager |
| TLS | verify-full by default; optional verify-ca | AWS HTTPS certificate validation |
| AWS signing identity | Required for IAM | Always required |
| Profile | Explicit named profile, including SSO and profile AssumeRole | Same |
| Temporary AWS credentials | Key ID, secret and session token in host keychain | Same |
| Result limits | Default 10,000 rows and 8 MiB retained | Same |
| Deadline | Custom seconds setting, requests cancellation | Same; cancellation outcome can be uncertain |

Non-secret provisioned Direct IAM example (`params.extra`):

```json
{"mode":"direct","target":"provisioned","host":"test.example.redshift.amazonaws.com","port":"5439","database":"dev","auth":"iam","region":"eu-west-1","cluster":"test-cluster","username":"test_reader","aws_identity":"profile","profile":"redshift-test"}
```

For Direct Serverless IAM, use target `serverless`, workgroup, account_id, the
actual Serverless endpoint and region. Provisioned IAM requires a DB username;
Serverless derives the DB identity from IAM. For database credentials, choose
`auth=database` and enter the password through the UI keychain field.

Non-secret Data API Serverless example:

```json
{"mode":"data_api","target":"serverless","database":"dev","region":"eu-west-1","workgroup":"test-workgroup","auth":"iam","aws_identity":"profile","profile":"redshift-test"}
```

For provisioned Data API use target `provisioned` and cluster. `auth=db_user` also
requires username. `auth=secret` works with provisioned or Serverless and requires
secret_arn. The ARN is an identifier, not the secret value; no secret is fetched
into ordinary saved configuration by this plugin.

Changing mode, database, credentials, profile or region requires a new editor
session. An existing session rejects changed configuration rather than reusing a
connection. There is no automatic Direct/Data API fallback after an error.

## AWS authentication and permissions

A named IAM Identity Center/SSO profile supplies **AWS signing credentials**.
Run `aws sso login --profile redshift-test` outside the plugin when login expires.
This does not implement native database federation or trusted identity propagation.
Those paths are not offered. Named AssumeRole profiles use the official SDK's
refreshing provider chain. Interactive MFA prompts are rejected so they cannot
consume JSON-RPC stdin. Temporary credentials entered manually must be replaced
when they expire. No process-wide AWS profile or region variable is changed.

Permissions depend on the target and selected authentication; these are examples,
not universal policies:

- Data API execution: `redshift-data:ExecuteStatement`, `DescribeStatement`,
  `GetStatementResult`, `CancelStatement`, scoped according to service support and
  IAM ownership conditions.
- Provisioned temporary DB user: `redshift:GetClusterCredentials`; IAM-derived
  provisioned Data API identity: `redshift:GetClusterCredentialsWithIAM`.
- Serverless temporary DB identity: `redshift-serverless:GetCredentials`.
- Secrets Manager authentication: access to the chosen secret and, where needed,
  its KMS key. Do not give broad secret access just to make a connection test pass.
- Direct IAM may also need endpoint-discovery permissions such as
  `redshift:DescribeClusters` / `redshift-serverless:GetWorkgroup`, depending on the
  driver path. AssumeRole profiles require the appropriate STS permission and trust.
- The DB identity needs CONNECT/database access and schema/table grants. Catalog
  discovery exposes only objects visible to that identity. Cancelling another
  user's query requires additional privileges; this plugin targets its own session.

Use a database identity with restricted grants for actual read-only protection.
Neither disabling UI operations nor rolling back a transaction guarantees that
arbitrary SQL has no effects. `readonly` and `read_only_queries` are both false;
unsupported CRUD and DDL helper RPCs fail with Method not found.

## Functional scope

| Feature | Direct | Data API |
|---|---|---|
| Real connection probe | Official connector + SELECT 1 | Execute/poll SELECT 1 |
| Databases, schemas, tables, views, columns | SVV_REDSHIFT catalogs | Same SQL through Data API |
| SQL editor and standard grid | SELECT, DML, DDL, transactions | One SQL statement per request, autocommit |
| Paging | Retained bounded result; execution identity limitation above | Same; remote NextToken retrieval never resubmits SQL |
| Cancellation | Redshift CANCEL through a separate connection | CancelStatement |
| Editor session | Retained connection, actual transaction state | SessionId reuse; 60-second server keepalive |
| Explicit editor transactions | Supported by retained physical connection | Not exposed; transaction commands rejected |
| Batch RPC / guided DDL / row editing | Not implemented | Not implemented |
| Routine discovery | Visible catalog names and signatures | Visible catalog names and signatures |
| Routine definition / execution / management | Not exposed | Not exposed |
| Visual EXPLAIN / users / dump | Not exposed | Not exposed |
| Autocomplete / AI / MCP metadata | Standard host metadata RPCs | Same; no separate MCP server or AI calls |

Direct SELECT uses a server cursor with one-row FETCH operations: this bounds the
connector's eager buffering but increases network round trips. Redshift materializes
cursor results on the leader node, so large server results still consume warehouse
resources. Unsupported Direct statement types (including SHOW/EXPLAIN/CALL) are
rejected rather than buffered without a bound. Catalog queries use bounded SELECT.

Metadata uses SVV_REDSHIFT_DATABASES/SCHEMAS/TABLES/COLUMNS for local and datashare
objects. External Spectrum catalogs, materialized-view classification, view
source definitions and reliable PK/FK/identity annotations are not implemented.
Indexes/FKs return empty collections; this does not assert that informational DB
constraints do not exist. Metadata truncation returns an error instead of silently
claiming the schema is complete. Future SHOW-based discovery can extend coverage.

DECIMAL is text; integers outside JavaScript's safe range are text. NULL, empty
string and the literal "NULL" remain distinct. Dates/times use ISO representations,
VARBYTE is `base64:...`, SUPER retains its JSON text. Additive result type metadata
is retained by the plugin but stock host QueryResult drops it; catalog types remain
available. Export must preserve these strings to avoid rounding.

Up to eight requests/sessions/results are retained; results expire after five
minutes and sessions are reaped after idle expiry. Defaults cap each retained
result at 8 MiB/10,000 rows. Truncation is explicit. Data API also has AWS service
limits and a 24-hour result lifetime. Provisioned targets must use node types
supported by AWS Data API; Serverless uses workgroups. No attempt is made to bypass these quotas.
Data API session expiry requires opening a new session; SQL is never replayed to
recover session state. Session release has no immediate remote close operation.

## Development and verification

Use Python 3.13, Node.js 22, npm and uv to match the build workflow.

```sh
uv sync --locked
(cd ui && npm ci)
uv run pytest -q
(cd ui && npm test && npm run typecheck)
uv run python scripts/build.py
uv run python scripts/smoke_package.py dist/amazon-redshift-0.1.0-darwin-arm64.zip --manifest dist/default.tabularium
```

The default tests are offline, disable local AWS config paths, forbid sockets and
use fake adapters or botocore Stubber. They are not Redshift compatibility tests.
See [live testing](docs/LIVE-TESTING.md) for the opt-in nonmutating script and required
explicit test parameters. No live resources were provisioned or modified.

The CI matrix builds Linux x64/arm64, macOS x64/arm64 and Windows x64 archives
with platform-specific Python dependencies. The workflow uploads
build artifacts only. Each archive has a SHA-256 checksum, and the macOS ARM64 job
also uploads `dist/default.tabularium` for the standalone release asset. Pushes
of version tags run the build and require the tag to match the manifest version
(`v0.1.0` for this tree). Registry installation requires published release assets.

For the first release, attach the tested platform ZIPs, their checksums, and
`default.tabularium` to the GitHub Release for the matching tag. Submit this
repository to [Tabularium](https://registry.tabularis.dev/submit) using a GitHub
account with the required repository access. Once listed, verify installation on
a clean Tabularis profile with Python 3.13 and run Test Connection and a paged
query. See the [publishing guide](https://tabularis.dev/wiki/plugin-development).

See [test matrix](docs/TEST-MATRIX.md), [architecture](docs/ADR-001.md), [host dependencies](docs/HOST-INTEGRATION.md)
and [reproducible status](docs/STATUS.md). The retained Rust scaffold is not the
runtime; do not use its old Cargo commands to install this plugin.

## Official references

- [Tabularis plugin protocol](https://tabularis.dev/wiki/plugin-protocol),
  [UI extensions](https://tabularis.dev/wiki/ui-extensions),
  [connection metadata](https://github.com/TabularisDB/tabularis/blob/7e794bb7b73796694d426c1e57112a6c00c65d91/plugins/CONNECTION_METADATA.md).
- [AWS Python connector](https://github.com/aws/amazon-redshift-python-driver),
  [connector options](https://docs.aws.amazon.com/redshift/latest/mgmt/python-configuration-options.html).
- [Data API](https://docs.aws.amazon.com/redshift/latest/mgmt/data-api.html),
  [ExecuteStatement](https://docs.aws.amazon.com/redshift-data/latest/APIReference/API_ExecuteStatement.html),
  [Redshift cursors](https://docs.aws.amazon.com/redshift/latest/dg/declare.html).

Apache-2.0. Bundled third-party license notices are retained in each archive.
