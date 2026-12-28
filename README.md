# <img src="assets/redshift.svg" width="32" alt=""> Amazon Redshift for Tabularis

[![GitHub release](https://img.shields.io/github/v/release/TabularisDB/tabularis-redshift-plugin?label=Release)](https://github.com/TabularisDB/tabularis-redshift-plugin/releases/latest)
[![CI](https://github.com/TabularisDB/tabularis-redshift-plugin/actions/workflows/ci.yml/badge.svg)](https://github.com/TabularisDB/tabularis-redshift-plugin/actions/workflows/ci.yml)
[![Tabularis 0.36.0+](https://img.shields.io/badge/Tabularis-0.36.0%2B-8C4FFF)](https://tabularis.dev/)
[![Python 3.11 through 3.15](https://img.shields.io/badge/Python-3.11--3.15-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Apache 2.0 license](https://img.shields.io/badge/License-Apache%202.0-blue)](LICENSE)

Browse Amazon Redshift and run queries in Tabularis. Choose **Direct SQL** or
**AWS Redshift Data API** per connection, for a provisioned cluster or a
Serverless workgroup. The driver uses Amazon's official Python connector and
Boto3, and its plugin ID is `amazon-redshift`.

[Installation](#installation) · [Screenshots](#screenshots) · [Connection setup](#connection-setup) ·
[AWS authentication](#aws-authentication-and-permissions) · [Supported operations](#supported-operations) ·
[Development](#development-and-verification)

## Features

- 🔌 **Two connection modes.** Connect to a Redshift endpoint over TLS or run SQL through the AWS Redshift Data API.
- 🗂️ **Catalog browser.** Browse visible databases, schemas, tables, views, typed columns and routine signatures. Set the catalog cache duration globally or per connection.
- 📊 **SQL editor and results grid.** Page through existing results, cancel active queries and export them using Tabularis. Numeric results preserve DECIMAL and large integer precision.
- 🔑 **AWS identity.** Use named profiles, including IAM Identity Center and AssumeRole profiles, or temporary AWS credentials on IAM paths. Store manually entered secrets in the Tabularis keychain.

## Installation

Install **Tabularis 0.36.0 or later** and standard **CPython 3.11 through 3.15**
matching the archive's architecture. The ZIP includes the AWS connector and
the dependencies for all five Python versions. The published v0.1.1 archive
requires CPython 3.13.

### From the Tabularium registry

If **Amazon Redshift** is listed in your catalog, open **Settings → Plugins** in
Tabularis, search for it and choose **Install**. Use the manual steps below if
the driver is unavailable in your catalog.

### Manual installation

1. Download the ZIP and matching `.sha256` file for your platform from the
   [GitHub release](https://github.com/TabularisDB/tabularis-redshift-plugin/releases/latest).
2. Verify the checksum, then close Tabularis and extract the contents directly
   into the platform's driver folder. For upgrades, move the old driver folder
   outside the plugins directory before extracting.
3. Reopen Tabularis. If it finds a different Python version, open the settings
   for the Amazon Redshift plugin and select the full path to a supported CPython.
4. Create an **Amazon Redshift** connection, choose a mode and run **Test Connection**.

| Platform | ZIP suffix | Driver folder |
| --- | --- | --- |
| macOS · Apple Silicon | `darwin-arm64.zip` | `~/Library/Application Support/tabularis/plugins/drivers/amazon-redshift/` |
| macOS · Intel | `darwin-x64.zip` | `~/Library/Application Support/tabularis/plugins/drivers/amazon-redshift/` |
| Linux · x64 | `linux-x64.zip` | `~/.local/share/tabularis/plugins/drivers/amazon-redshift/` |
| Linux · ARM64 | `linux-arm64.zip` | `~/.local/share/tabularis/plugins/drivers/amazon-redshift/` |
| Windows · x64 | `win-x64.zip` | `%APPDATA%\tabularis\plugins\drivers\amazon-redshift\` |

On Linux, if `XDG_DATA_HOME` is set, use `$XDG_DATA_HOME/tabularis/plugins/drivers/amazon-redshift/`.
On Windows, paste the folder path into File Explorer. Use **x64 Python** for
the Windows x64 archive, including on an ARM Windows VM running x64 software.

If Tabularis reports **Plugin process channel closed** with version 0.1.1,
check the Python executable selected in **Settings → Plugins → Amazon Redshift
→ Interpreter path**. On Windows, run `py -0p` in PowerShell to find the full
path to CPython 3.13 x64. On macOS, use `command -v python3.13` in Terminal to
find the executable for your Mac's architecture.

The driver folder must directly contain `.tabularium`, `plugin.py`, `redshift_plugin/`,
`_vendor/` and `ui/dist/index.js`. Keep the entire bundle together. The release
asset displayed as `.tabularium` is for the registry. The ZIP already contains the
manifest required for a manual installation.

<details>
<summary>Checksum commands</summary>

Run these examples from your download folder. Match the version and suffix to
the archive you downloaded.

On macOS, use `shasum`.

```sh
shasum -a 256 -c amazon-redshift-0.1.2-darwin-arm64.zip.sha256
```

On Linux, use `sha256sum`.

```sh
sha256sum -c amazon-redshift-0.1.2-linux-x64.zip.sha256
```

In Windows PowerShell, compare the computed hash with the checksum file.

```powershell
$archive = 'amazon-redshift-0.1.2-win-x64.zip'
$expected = (Get-Content "${archive}.sha256" -Raw).Trim().Split()[0]
(Get-FileHash $archive -Algorithm SHA256).Hash -eq $expected
```

A matching hash prints `True` in PowerShell.

</details>

## Screenshots

Connection-form previews rendered from the plugin UI with sample values. The
Tabularis dialog supplies the standard fields, including **Database** and, for
Direct SQL, **Endpoint** and **Port**.

| Direct SQL · database credentials | Data API · Serverless with a named AWS profile |
| --- | --- |
| ![Direct SQL mode with database password authentication and certificate and hostname verification](assets/screenshots/direct-sql.png) | ![Data API mode with an example region, Serverless workgroup, and named AWS profile](assets/screenshots/data-api.png) |

## Connection setup

**Test Connection** executes `SELECT 1` in the selected mode.

| Setting | Direct SQL | Data API |
| --- | --- | --- |
| Destination | Endpoint, port and database | AWS region, cluster identifier or workgroup, and database |
| Database identity | Database username and password, or IAM temporary credentials | IAM-derived identity, a temporary provisioned database user, or a Secrets Manager secret |
| AWS signing identity | Required for IAM authentication | Required |
| Transport | Redshift endpoint over TLS | AWS HTTPS endpoint |

### Direct SQL

Choose **Direct SQL**, then enter **Endpoint**, **Port** (usually `5439`) and
**Database**. For a provisioned cluster, you can import a URI such as
`redshift://warehouse.example.com:5439/dev` in **Connection String**. With an AWS
JDBC URL, remove the `jdbc:` prefix and JDBC parameters before importing. Tabularis
saves the imported endpoint, port and database as editable fields. Enter credentials
separately. For Serverless IAM, use the actual Serverless endpoint and provide the
workgroup, AWS account ID and region. Provisioned IAM also takes a database username.

For Tabularis TCP forwarding over SSH, AWS SSM or a suitable Kubernetes target,
use database credentials and set TLS to **Certificate only** explicitly.
Tabularis supplies a local address to the driver in this setup. Certificate-chain
verification stays active, while hostname verification is unavailable through
the forwarded address. Direct SQL over AWS SSM was exercised in QA. See the
[verification matrix](docs/TEST-MATRIX.md) for other forwarding checks.

### Data API

Choose **Data API** and enter **Database**. Under **AWS destination**, choose
the region and a **Provisioned cluster** or **Serverless workgroup**. For example,
use `eu-west-1`, workgroup `analytics-demo` and database `dev` for Serverless.
Leave the database endpoint blank and disable database tunnels.

Select the AWS signing identity and the database authentication method. If you
choose **Secrets Manager**, enter the secret ARN. A temporary database username
is available only for provisioned clusters. The form restores AWS destination
fields when edited. Tabularis 0.36.0's connection card displays standard fields
only.

### Catalog cache

Set **Schema cache retention (minutes)** under **Settings → Plugins → Amazon Redshift**.
The default is **30** and **0** disables caching. In the connection form, open
**Advanced** to override the plugin default. Leave the field empty to inherit it. Fresh catalog
entries can be reused after a restart once Redshift confirms the database and
user identity. A new SSM local port does not invalidate the cache.

To clear the cache for the active saved Redshift connection, select
**Clear schema cache** (the trash icon at the bottom of the sidebar). The
action clears the local catalog cache for that connection without contacting AWS
or Redshift. After the confirmation, refresh the explorer to fetch the latest
metadata. Other connections keep their cached catalogs.

## AWS authentication and permissions

A named IAM Identity Center profile supplies **AWS signing credentials**. Run
`aws sso login --profile redshift-test` when the login needs to be refreshed.
For a named AssumeRole profile, the AWS SDK handles credential refresh.
Manually entered temporary credentials need replacement when they expire.
Native database federation, trusted identity propagation and interactive MFA
prompts are outside the current scope.

Scope AWS permissions to your target and authentication method. Examples include:

- **Data API queries:** `redshift-data:ExecuteStatement`, `redshift-data:DescribeStatement`,
  `redshift-data:GetStatementResult` and `redshift-data:CancelStatement`.
- **Provisioned temporary identities:** `redshift:GetClusterCredentials` for a
  specific database user or `redshift:GetClusterCredentialsWithIAM` for IAM-derived
  Data API access.
- **Serverless temporary identities:** `redshift-serverless:GetCredentials`.
- **Secrets Manager:** access to the selected secret and its KMS key where required.
- **Direct IAM:** endpoint discovery may require `redshift:DescribeClusters` or
  `redshift-serverless:GetWorkgroup`. An AssumeRole profile needs the relevant STS
  permission and role trust.

The database identity also needs database, schema and object grants. Use a
restricted database identity to enforce read-only SQL access. For the complete
opt-in test recipes and permission context, see [live testing](docs/LIVE-TESTING.md).

## Supported operations

| Feature | Direct SQL | Data API |
| --- | --- | --- |
| Connection test and catalog discovery | Yes | Yes |
| SQL editor | SELECT, SHOW, EXPLAIN, CALL, supported DML and DDL | Single statements and transactional batches |
| Results and paging | Bounded retained results | Bounded retained results backed by Data API page tokens |
| Query cancellation | Redshift `CANCEL` via a separate connection | `CancelStatement` |
| Editor sessions | Retained connection with transaction state | Explicit transactions and a 60-second server keepalive |
| Explorer | Visible objects, Spectrum, definitions, routine details and keys | Same catalog operations |
| Autocomplete and AI/MCP | Standard Tabularis metadata | Standard Tabularis metadata |

- **Results.** Defaults retain up to **10,000 rows** and **8 MiB** per result.
  Truncation is explicit. DECIMAL and integers outside JavaScript’s safe range
  are stored as text. Binary values use `base64:…` and SUPER retains JSON text.
  SQL NULL remains distinct from empty text and the string `NULL` in the plugin
  and in JSON export. Tabularis CSV export can render SQL NULL and literal
  `NULL` the same way.
- **Paging and sessions.** Returning to page 1 reuses the saved execution in
  Tabularis 0.36.0. Open a new SQL tab to rerun identical SQL while its prior
  result is retained. Open a new tab after changing the connection identity,
  destination or mode, or when an existing Data API session expires.
- **Explorer.** Spectrum schemas registered in the connected database expose
  their visible tables and columns. Qualify Spectrum tables as `schema.table`
  in editor SQL. The plugin retrieves visible table and view definitions,
  procedure and compatible SQL function definitions, and routine parameters.
  Primary and foreign keys use Redshift's constraint metadata. Keys are
  informational in Redshift, and the Explorer cannot represent cross-database
  foreign keys. Uncached schema snapshots can make additional requests per
  local table to retrieve keys. Separate Glue catalog browsing, grid editing,
  guided DDL, routine management, dumps and Visual EXPLAIN remain outside scope.
- **Direct SQL limits.** SELECT uses a bounded cursor fetch. Redshift materializes
  cursor results on the leader node, so large server results still consume warehouse
  resources. `SHOW`, `EXPLAIN` and `CALL` display rows in the grid when Redshift
  returns a row set. The Direct SDK buffers those result sets before the plugin
  applies its retention caps. For procedures that return a refcursor, use
  `BEGIN`, `CALL`, `FETCH FORWARD n FROM cursor_name`, then `COMMIT` in the
  same editor tab, running each statement individually. Keep `n` within the row
  limit. A repeated identical fetch can reuse the retained page in Tabularis
  0.36.0. Use a distinct SQL comment for each intentional advance.
- **Data API editor.** Run `BEGIN`, the SQL statements, then `COMMIT` or
  `ROLLBACK` individually in the same SQL tab. Run All can use a native atomic
  batch of up to 40 statements. Tabularis 0.36.0 pages Run All from the batch
  snapshot it requested. With a normal page size, the snapshot contains up to
  1,000 rows per statement or the page size if larger, within the plugin's
  shared batch budget. A batch supplies its own transaction and rejects
  explicit transaction controls and `TRUNCATE`. Explicit editor transactions
  accept SELECT, supported DML, SHOW and EXPLAIN. Closing a tab with an open
  transaction attempts a rollback. A transaction boundary discards prior
  result pages from that session.
- **Parameters.** In Tabularis, try `SELECT CAST(:amount AS DECIMAL(18,2))` to
  open the editor's parameter dialog. Tabularis 0.36.0 resolves editor values
  before calling the driver. API consumers of the plugin RPC can also pass a
  `parameters` object mapping names to nonempty strings for native Data API
  binding. Use SQL `NULL` and `''` literals where those values are required.
- **Server sessions.** Inspect active and idle sessions via `sys_session_history`
  and `sys_query_history`, cancel running queries with `PG_CANCEL_BACKEND`,
  terminate sessions with `PG_TERMINATE_BACKEND`, and view lock-wait chains via
  `pg_locks`. Regular users see only their own rows in Redshift system views;
  `sys:monitor` grants visibility of all sessions, and `sys:operator` grants
  visibility of all sessions and allows cancelling or terminating other users'
  sessions (including superuser sessions). Cancelling an idle session causes its
  next statement to fail with SQLSTATE `57014`; subsequent statements succeed.
  On Redshift Serverless, opening or refreshing the Sessions view runs queries
  that can be billed.

See the [verification matrix](docs/TEST-MATRIX.md) for the tested combinations
and remaining checks.

## Development and verification

Use CPython 3.11 through 3.15, Node.js 22, npm and uv 0.13.15 or later.

```sh
uv python install 3.11 3.12 3.13 3.14 3.15
uv sync --locked --python 3.13
(cd ui && npm ci)
uv run --locked pytest -q
(cd ui && npm test && npm run typecheck)
uv run --locked --python 3.13 python scripts/build.py
uv run --locked python scripts/smoke_package.py dist/amazon-redshift-0.1.2-darwin-arm64.zip --manifest dist/default.tabularium
```

Match the smoke-test filename to the archive built for your platform. The
default tests use simulated adapters and Botocore Stubber. The
[opt-in live tests](docs/LIVE-TESTING.md) require an explicitly selected test
connection.

The packaging workflow builds all five platform archives, checks stdio startup
for each and uploads the ZIPs, checksums and standalone manifest as CI artifacts.
On GitHub Releases, attach the standalone manifest as `default.tabularium`
with the display label `.tabularium`. When creating the release with GitHub CLI,
pass `dist/default.tabularium#.tabularium` as the manifest asset.

See the [architecture decision](docs/ADR-001.md), [host integration notes](docs/HOST-INTEGRATION.md),
[development status](docs/STATUS.md) and [Tabularis publishing guide](https://tabularis.dev/wiki/plugin-development).

## References and license

- [Tabularis plugin protocol](https://tabularis.dev/wiki/plugin-protocol), [UI extensions](https://tabularis.dev/wiki/ui-extensions) and [connection metadata](https://github.com/TabularisDB/tabularis/blob/7e794bb7b73796694d426c1e57112a6c00c65d91/plugins/CONNECTION_METADATA.md).
- [AWS Python connector](https://github.com/aws/amazon-redshift-python-driver) and [connector options](https://docs.aws.amazon.com/redshift/latest/mgmt/python-configuration-options.html).
- [AWS Redshift Data API](https://docs.aws.amazon.com/redshift/latest/mgmt/data-api.html) and [Redshift cursors](https://docs.aws.amazon.com/redshift/latest/dg/declare.html).

The plugin is licensed under [Apache 2.0](LICENSE). The Redshift icon has
separate [AWS attribution](assets/NOTICE.md).
