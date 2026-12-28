# Redshift verification matrix

Use this matrix to record evidence for connection authentication, discovery,
query execution, exports and installation before release.

Legend: **offline passed** uses simulated adapters/SDK responses only; **live
MCP passed** uses the designated Redshift QA warehouse through Tabularis 0.36.0
and Direct SQL over SSM; **pending** needs a real test warehouse or compatible
desktop host; **unsupported** is outside the implemented capability set.

## Connection and authentication combinations

| Transport / target | DB identity | AWS identity | Offline evidence | Live evidence |
|---|---|---|---|---|
| Direct / provisioned | Username/password | None | Validation, fail-closed probe, driver options | Passed on 2026-12-28 on a temporary warehouse: login, session listing, cancellation, termination and lock waits. Invalid or expired credentials pending |
| Direct / Serverless | Username/password | None | Shared configuration/driver path | Passed on 2026-12-28 on a temporary warehouse: login, session listing, cancellation, termination and lock waits. Invalid or expired credentials pending |
| Direct / provisioned | Temporary DB username | Explicit named profile | IAM options, cache disabled, isolated credentials | Pending |
| Direct / Serverless | IAM-derived | Explicit named profile | Configuration requirements and shared IAM path | Pending |
| Data API / provisioned | IAM-derived | Explicit named profile | Target/auth construction | Live STS and SELECT 1 passed on the QA warehouse |
| Data API / provisioned | Temporary DB username | Explicit named profile | DbUser request construction | User confirmed QA desktop access and pagination with the saved DbUser configuration; JSON and CSV samples verified |
| Data API / provisioned | Secrets Manager | Explicit named profile | SecretArn request construction | Pending |
| Data API / Serverless | IAM-derived | Explicit named profile | Botocore request/response model, pagination | Pending |
| Data API / Serverless | Secrets Manager | Explicit named profile | Shared SecretArn path | Passed on 2026-12-28 on a temporary warehouse: login, session listing, cancellation, termination and lock waits. Invalid or expired credentials pending |
| Both / compatible target | IAM | Temporary key/secret/session token | Required fields, keychain callback separation | Pending expiration/replacement |
| Both / compatible target | IAM | SSO profile | SDK provider delegation and redacted login errors | Pending login/refresh/expiry |
| Both / compatible target | IAM | AssumeRole profile | SDK provider delegation | Pending cross-account/refresh |
| Both | Native IdP federation / trusted identity propagation | Any | Unsupported | Not offered |

For each supported live row test a valid login, a deliberately invalid/expired
test credential, two simultaneous identities/regions, and reconnect after a
configuration change. Do not select profiles by scanning the machine. Interactive
MFA profiles are rejected before they can read protocol stdin.

## Behavior matrix

| Area | Acceptance case | Current evidence / remaining work |
|---|---|---|
| Form | Switch Direct/Data API; no Data API endpoint requirement | React tests passed; compact desktop form inspected; native popup recheck pending |
| Persistence | Save, reopen, edit, restart; mode/target/profile retained | React serialization passed; full desktop check pending |
| Persistence | Direct URI import then edit Endpoint | Host parser verified offline; final desktop save/reopen pending |
| Cache | Per-connection override, disabled cache, expiry and SQL invalidation | Offline tests passed; desktop refresh check pending |
| Cache | SSM restarts on a new port; same namespace reuses results and changed identity reloads | Offline tests passed; confirm with Redshift Query History |
| Cache | App restart restores fresh catalog snapshots | Live Direct/SSM reused the same snapshot in two fresh plugin processes using the desktop metadata request. Direct/SSM and Data API passed offline TTL and invalidation tests |
| Cache | Clear the active saved connection, then refresh | Offline tests cover connection isolation, a fresh read, and invalidation while identity or catalog discovery is in flight |
| Secrets | Password/token absent from saved ordinary extra and errors | UI callback and error-redaction tests passed; actual keychain audit pending |
| Validation | Reject missing relevant fields and incompatible auth/target | Backend offline tests passed; host Save validation proposal pending |
| Discovery | Databases, schemas, tables, views, typed columns | Live Direct passed through MCP and the plugin RPC probe |
| Discovery | Bounded Direct catalog fetch batches | Live QA SSM table listing took 1.6 s with an empty cache versus 12.9 s before the change. A verified disk hit took 1 ms after the connection check. Offline tests cover bounded batches and the SQL editor fetch size |
| Discovery | Routines with overload signatures | Live Direct catalog listing passed; offline fixture covers overloaded signatures |
| Discovery | Object visibility under restricted grants | QA Direct and Data API reached the same namespace and database with different DB users. The Data API user had USAGE on public, while both SHOW TABLES and the system catalog returned no visible relations and the catalog returned no routines |
| Discovery | Registered Spectrum tables and columns, table/view DDL, routine parameters and definitions, PK/FK | Offline fixtures on both transports. Live checks pending on a fixture with external objects, overloaded routines and composite keys. Separate Glue catalogs and identity annotations are outside scope |
| Query | One statement, literals/comments containing semicolons | Offline tests passed |
| Query | SELECT, DML, DDL; accurate affected rows | Live MCP passed for SELECT; mutations and affected rows pending |
| Query | Direct SHOW, EXPLAIN, CALL and bounded refcursor FETCH | Offline adapter tests passed. On 2026-12-15, SHOW and EXPLAIN passed in the desktop editor on a provisioned QA warehouse. EXPLAIN also passed through Tabularis MCP. Live CALL and refcursor FETCH checks are pending |
| Query | Data API native binds and atomic batch, per-statement result pages | SDK Stubber and mock checks passed for submission, errors and paging without execution replay. Editor parameter dialog and Run All still need acceptance |
| Sessions | Direct BEGIN/ROLLBACK and transaction-state reporting | Offline tests passed; live transaction checks pending authorized test schema |
| Sessions | Data API reuse, server expiry and explicit editor transactions | Live QA previously verified SQL in a selected schema and expired-session rejection. Offline tests cover BEGIN/COMMIT, rollback on release and uncertain COMMIT recovery. Desktop transaction checks pending |
| Server sessions | List, cancel, terminate and lock waits; missing PID and insufficient privileges | Offline tests passed. On 2026-12-28 all checks passed through the plugin RPC on a provisioned cluster and Serverless, in Direct and Data API mode, as superuser, normal user, `sys:monitor` and `sys:operator`. Desktop Sessions view pending |
| Paging | Multiple pages without replaying SQL | Three result pages passed on both live QA paths; user confirmed paging in the Data API desktop grid; Data API NextToken covered by Botocore Stubber |
| Paging | Back to page 1 versus intentional Run | Live Direct RPC passed 1 → 2 → 3 → 1 with the same execution ID; QA desktop grid confirmed by the user; use a new tab for an intentional rerun on Tabularis 0.36.0 |
| Types | Decimal, unsafe JS integer, NULL/empty/"NULL", Unicode, TIMESTAMPTZ, VARBYTE, nested SUPER, GEOMETRY | Live Direct passed; live Data API verified numeric precision, NULL and empty values, and all four extended types |
| Limits | Row/byte caps, explicit truncation, metadata truncation errors | Offline tests passed; large real result resource behavior pending |
| Protocol | Initialize/shutdown, cancellation notifications, unknown ID, concurrency, EOF | Unit tests and extracted binary smoke passed |
| Cancellation | Remote CANCEL / CancelStatement, timeout and uncertain result | Desktop Stop confirmed on both provisioned QA connections. Data API recorded cancellation on the SELECT. Direct recorded a successful DECLARE followed by a FETCH with a server cancellation error. Serverless cancellation pending |
| Retry | AWS throttling retries retain the original ClientToken | SDK HTTP-response retry test passed without network |
| Isolation | Separate modes/profiles/regions; no environment mutation; expiry/release | Offline tests passed |
| Export | Grid CSV/JSON preserves decimal strings, bigint, NULL and base64 | Direct and Data API desktop samples preserve digits, bytes and Unicode. JSON distinguishes null, empty text and literal "NULL". CSV distinguishes empty text while emitting the same text for SQL NULL and literal "NULL" |
| Export | Arbitrary-query column type metadata survives host/export | Host QueryResult proposal pending |
| Export | SQL dump/table export/import | Unsupported; corresponding capabilities disabled |
| Packaging | Archive includes script, manifest, locked dependencies, UI and licenses | macOS arm64 archive and extracted stdio smoke passed with CPython 3.13 |
| Packaging | Windows and macOS desktop load `plugin.py` | Contributor confirmed the Windows x64 script preview. Direct SQL and Data API QA probes passed through Tabularis on macOS arm64 |
| Packaging | Linux and macOS Intel desktop installation | Platform matrix prepared; desktop verification pending |
| Release | Standalone manifest, checksum, release tag matching and registry installation | Local assets and version check prepared; registry installation pending |
| Docs | Commands, examples without secrets, supported auth/limits, live status | Files supplied; installation examples still need desktop acceptance |

## Required live evidence record

Record the host/plugin versions, mode, target class, region, non-secret test
resource identifier, selected profile name, operation, expected outcome, actual
outcome and date. Never attach credentials, complete ConnectionParams, full AWS
config files or query text containing secrets. Use unique execution IDs and query
history for uncertain mutations; do not retry merely to get a green test.

The opt-in smoke script and non-secret input requirements are in
[LIVE-TESTING.md](LIVE-TESTING.md). It covers catalog reads, a three-page synthetic
type probe and an extended type probe. Follow the
desktop checklist for exports and tunnels. Write and cancellation scenarios
remain separate acceptance checks.

SSM: live MCP passed for SQL and the authenticated cache identity query on the
designated QA configuration. Live cache reuse across a port change and the
desktop editor path are pending.

## Run order

1. Build or install the Apple Silicon archive and verify its checksum. Run the
   desktop checks in [LIVE-TESTING.md](LIVE-TESTING.md) for Direct and Data API.
2. Run the read-only CLI recipe on each authorized provisioned and Serverless
   target listed in the authentication matrix. Record the successful and
   deliberately rejected authentication cases separately.
3. Use the same test resources for the desktop grid/export, cancellation and
   SSM cache checks. Record any host limitation next to the affected row.
4. Run the CI package matrix and test the
   extracted archive on each. An archive that passes the stdio smoke still
   needs an install check in Tabularis.
5. After release authorization, use the same validated version for the tag,
   archives and standalone manifest. Install from the registry on a clean
   Tabularis profile and run Test Connection and a paged SELECT. Record the
   host version, platform and installed plugin version.
