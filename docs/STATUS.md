# Development status — 2026-12-13

This is a resumable development preview, not acceptance of the full requested release.

## Completed implementation

- Aligned the local development tree with the scaffold on
  `TabularisDB/tabularis-redshift-plugin`. The external plugin ID remains
  `amazon-redshift`.
- Single Python runtime, official AWS Direct and Data API adapters; lockfiles.
- Per-connection mode, destination, credentials, TLS, limits and deadline validation.
- JSON-RPC concurrency, cancellation notifications, session release and idle cleanup.
- Bounded results, conservative uncertain-outcome handling, standard metadata RPCs.
- Mode-specific React form using actual host extra/keychain APIs, no fake endpoints.
- Registry-schema validation and script archive build/smoke scripts; no publishing job.
- Architecture, permissions, live opt-in instructions and separate host proposals.

## Verification

- Python offline suite covers SDK throttling/idempotency, transaction rollback,
  metadata shapes, cache persistence, session expiry and reuse of page 1.
- Retained Rust scaffold: 9 unit tests passed, including initialize and shutdown.
  Clippy with warnings denied and the formatting check passed.
- React form suite: 4 tests passed; typecheck and production IIFE build passed.
- Official registry schema fetched and checked; it rejects the scaffold's `$schema`
  instance property, which was removed. Date type category corrected to `date`.
- macOS arm64 archive build and extracted-script smoke passed. The archive is
  `dist/amazon-redshift-0.1.0-darwin-arm64.zip`. Smoke testing extracts it outside
  the build directory, disables interpreter site-packages, uses an empty HOME,
  then checks initialize, failed validation, optional methods and shutdown.
  EOF cleanup is covered in the Python tests.
  The standalone `dist/default.tabularium` matches the archive manifest and the
  build enforces the version on tag events. No registry installation was run.
- Tabularis 0.36.0 started the script preview through CPython 3.13 on macOS
  arm64. The Direct SQL and Data API QA queries passed through Tabularis MCP.
  The contributor confirmed that the Windows x64 script preview works.
- Final review found the runtime gate parses a plain semver despite the registry's
  range description: min_runtime_version is `0.36.0`, without a comparison prefix.
- Live Direct SQL succeeded on the designated QA warehouse through the saved
  SSM connection and the Tabularis 0.36.0 MCP interface. The updated macOS arm64
  plugin passed SELECT 1, database, table and typed-column discovery, and the
  cache identity query. It preserved DECIMAL, BIGINT, NULL, Boolean, Unicode, TIMESTAMPTZ,
  nested SUPER and GEOMETRY. The official SDK reproduced a Unicode decoding
  error for native VARBYTE in a separate diagnostic. The fixed build passes
  the native probe with non-UTF-8 bytes, ASCII bytes, empty bytes and NULL.
  The test read catalog metadata and synthetic rows only.
- An opt-in RPC probe using the same authorized Direct/SSM connection passed
  live schema, view and routine discovery, pagination over three pages from
  one SQL execution, and release of the SQL session and retained pages.
  Desktop grid and export behavior remain open.
- The user upgraded `/Applications/tabularis.app` to 0.36.0; CFBundleShortVersionString
  was verified. Host contract was checked against 0.36.0 source commit
  `7e794bb7b73796694d426c1e57112a6c00c65d91`. Native UI access now works. The compact themed form and visible Database field
  were inspected. The user saved and reopened a QA connection; the password was
  represented as stored in Keychain. Full desktop lifecycle acceptance remains open.
- Build workflows do not create tags, release assets, or registry submissions.

## Open acceptance items and exact next steps

1. Review the execution identity proposal in `HOST-INTEGRATION.md` if same-tab
   reruns of identical SQL are needed. Tabularis 0.36.0 can return to page 1
   while its result is retained. An intentional rerun can use a new SQL tab.
2. Verify form Test/Save/reopen/edit/restart and actual keychain behavior on the
   referenced host version. Current React tests simulate persistence, not desktop
   integration. Add host form validation before Save as proposed.
3. Designate an authorized nonproduction Redshift target and named profile; run
   `scripts/live_test.py`. Then execute the mode/target/auth matrix in
   `LIVE-TESTING.md`, especially Serverless cancellation and session reuse expiry.
4. Preserve arbitrary-query type metadata in the host QueryResult/grid/export.
5. Execute the script archive CI matrix and check installation on Linux and
   Intel macOS. No trusted signature or notarization is claimed.

## Known implementation scope limits

Routine discovery lists visible stored procedures and functions through
SVV_REDSHIFT_FUNCTIONS with overload signatures in Direct and Data API.
Definition and parameter detail, edit, drop and execution remain outside the
implementation. Both paths were exercised with offline fixtures.

Direct supports bounded SELECT via cursors, command DML/DDL and explicit sessions;
SHOW/EXPLAIN/CALL and user-managed SQL cursors are not exposed. Data API has no
explicit editor transaction or batch mapping. Catalog discovery is local/datashare,
not comprehensive external catalog discovery. View definitions and constraint
annotations are deferred. UI mutations can still appear in some host contexts
because readonly cannot safely be used as a cosmetic flag; their handlers fail.

Idle resources expire after five minutes (reaper runs every ten seconds). Shutdown
requests cancellation and joins workers; unreachable services can delay shutdown
until configured socket/SDK timeouts. There is no additional plugin runtime process;
an explicitly selected credential_process profile can launch its configured SDK helper.

## Reproduce locally

```sh
uv sync --locked
(cd ui && npm ci)
uv run pytest -q
(cd ui && npm test && npm run typecheck)
uv run python scripts/build.py
uv run python scripts/smoke_package.py dist/amazon-redshift-0.1.0-darwin-arm64.zip
```

## Desktop corrections and SSM diagnosis

- Credential hiding is guarded by the host state flag to avoid continually clearing
  credentials and invalidating Test/Save action snapshots.
- The form uses compact theme-token styling and native select controls. Native
  popups avoid the host PluginSelect DOMRect positioning defect. The separate
  host fix and regression test are in `patches/tabularis-select-domrect.patch`.
- AWS CLI v2 and Session Manager were already installed. An approved local symlink
  from `/opt/homebrew/bin/aws` to the existing `~/.local/bin/aws` makes the CLI
  discoverable with the host's augmented desktop PATH. CLI startup was verified
  with that PATH without AWS credentials or API requests.
- Direct uses the host's standard Endpoint and Port fields and consumes the
  resolved local SSM route with database credentials and explicit Certificate
  only TLS. Live SQL over this route passed through the host's MCP interface.
- The updated select controls require a form reload; visual popup acceptance of
  this workaround remains pending. Do not restart while a user draft is unsaved.

## Plugin icon

The manifest declares the Redshift service icon and purple accent. The original
SVG and attribution are shipped in assets/. Host 0.36.0 requires a remote icon URL
for this asset size; offline display may fall back to its generic icon.

## Standard endpoint persistence

Direct saves the endpoint using the standard host fields. Existing connections
created with the earlier form retain their endpoint in extra.host and may need a
one-time edit to populate the standard Endpoint field. Data API ignores the
static TCP fields. The proposed endpoint patch was removed.

Direct accepts fixed SSH, SSM and Kubernetes TCP forwarding with explicit
Certificate only TLS and database credentials. Set the endpoint in the
standard field before testing a migrated connection that only has an old
extra.host value.

## Schema refresh

Tabularis 0.36.0 discards explorer data on disconnect. On reconnect with a
saved schema selection, it requests the schema list and the tables, views
and routines of the preferred schema. It requests other schemas' objects
when opened and columns on demand. The built-in MySQL driver queries
information_schema at each object-list request. Tabularis has separate
in-memory caches for autocomplete columns and requested editor snapshots.
The plugin keeps successful catalog responses for 30 minutes by default.
Verified responses can be stored in a bounded SQLite cache in the user's
OS cache directory and reused after restarting the app. Before disk reuse,
it authenticates and verifies the warehouse namespace, database and user.
Session-bound reads bypass this cache. Newly executed SQL invalidates catalog
entries for that connection. The host refresh RPC does not distinguish an
explicit refresh, so external catalog changes may take up to the configured
interval to become visible.
Set Schema cache retention (minutes) in plugin settings to any non-negative
number. The optional value on a saved connection takes precedence, including
zero to disable caching. An empty field inherits the plugin default of 30
minutes. Batch column requests still use a single catalog query on a cache miss.
On macOS the disk cache is at
`~/Library/Caches/tabularis/amazon-redshift/catalog-v1.sqlite3`.
For SSM, the plugin authenticates and reads a single row containing the
Redshift namespace, database, effective user and numeric user ID before
looking up cached metadata. For 15 seconds after opening a saved connection,
cache hits can reuse that verification for the same local route. Cache misses
verify identity on the socket that fetches the catalog. Direct catalog queries
fetch bounded batches of up to 32 rows.
The catalog key uses verified values with the saved
connection ID and configuration fingerprint excluding the local TCP route.
The same Redshift identity can reuse catalog results after a port change.
The SQL session and result keys still use the full route. Offline SSM fixtures
cover reuse, a different namespace on the same port, credential changes and
an unreachable target. The identity query passed on the live SSM route.
A live reconnect on a different local port and reuse of the cached catalog
remain to be checked.

## Direct connection import preview

Direct uses editable standard fields. The optional redshift:// import fills
them in the host, without saving a URI for newly imported connections. Data API
uses the common Database field and its own editable settings. The core import
callback and separate connection subtitle are proposals in HOST-INTEGRATION.md.
