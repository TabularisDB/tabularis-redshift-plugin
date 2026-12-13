# Host integration status and minimal proposal

Reference: Tabularis 0.36.0, commit `7e794bb7b73796694d426c1e57112a6c00c65d91`.
The installed desktop app is now 0.36.0, verified from its application bundle.
No other repository was modified and no
proposal was published. The following is a separate, reviewable host proposal.

## Verified supported form contract

`packages/web-ui/src/components/modals/NewConnectionModal.tsx`, around lines
795–903, reads static `connection_fields`, exposes `extra`, `setExtraField`,
`secretFields`, `setSecretField`, and `setCredentialFieldsHidden` to
`connection-modal.extra_fields`. Hiding credential fields clears username,
password and credential-profile selection; it does not dynamically hide endpoint
fields. Direct SQL uses Tabularis' standard Endpoint, Port and Database. The
optional URL import prefills those fields without requiring a stored URI.
The extra_fields extension supplies authentication and Data API destination
settings and stores plugin-owned credentials through the keychain callbacks.

Connection metadata discovery is not used to alter the form. It happens too late
and does not permit these overrides.

The React harness verifies conditional fields and JSON persistence/reopening of
ordinary settings, and the secret callback contract. It does NOT prove OS keychain
persistence or an actual desktop restart. Those acceptance checks remain open on
the required host version. The user upgraded the app to 0.36.0; the runtime gate
does not need bypassing. Native UI access now works. The form and Database field were inspected; a user-saved
QA connection reopened with the password represented as stored in Keychain.
Full lifecycle acceptance remains pending.

## Local catalog reset

Tabularis 0.36.0 passes the active connection ID and driver to
`sidebar.footer.actions`. The sandbox's `usePluginAccount` hook exposes the
plugin's saved connections and a `prepare` call that reaches its `extension`
handler without resolving a database connection. Redshift uses that bridge for
`redshift_clear_schema_cache`. The usual connection-scoped extension bridge
resolves tunnel settings before dispatching and can reopen an SSM session.

## 1. Execution identity: distinguish pagination from a new run

`src-tauri/src/plugins/driver.rs` `execute_query` and `execute_query_in_session`
send query, page, limit, schema, params and optional session_id. Neither carries
an execution identity or distinguishes a new run from returning to page 1.
`src-tauri/src/models.rs` `QueryResult` also drops unknown fields.

Concrete ambiguity:

1. Execute `SELECT ...`, page 1, session S.
2. Read page 2 of S.
3. Return to page 1 OR intentionally click Run again with identical SQL.

Both actions produce the same plugin request. The plugin returns page 1 of
an existing result without resubmitting SQL. Repeating an earlier command
without a result set still returns an error.

Proposed additive contract:

- Add `execution_id: Option<String>` to QueryResult and to execution requests.
- Add `new_execution: bool` to requests; true only on an explicit Run action.
- The editor retains the response ID with its result and forwards it for every
  pagination request, including page 1. New runs clear the old ID and set
  new_execution=true. Connection/session/result disposal clears the ID.
- Forward both fields through application commands, transport DTOs, Driver trait
  and plugin RPC. Existing drivers may ignore them.
- The plugin already implements this additive wire behavior. Expired or mismatched
  IDs fail without resubmitting SQL. Legacy pages use the latest retained
  result for that connection, session and query, including repeated page 1.
- Acceptance tests: two identical concurrent SQL texts in distinct editors;
  DML followed by pagination; back-navigation to page 1; new intentional run;
  changed credentials; eviction; unknown ID. No pagination test may increase
  the server execute call count.

Until this is integrated, use a new SQL tab when intentionally rerunning
identical SQL while its earlier result is retained.

## 2. Preserve arbitrary-query column types

QueryResult has columns/rows but no column type list. The plugin returns additive
`column_types` (AWS Data API type names; Direct driver OIDs), currently ignored by
Rust deserialization. Add an optional aligned column type field and preserve it
through editor/grid/export DTOs. Schema introspection types already use the standard
contract. Decimal and unsafe JavaScript integers remain strings in all cases.

## 3. Validate plugin fields before Save

The extra_fields slot has no supported validation callback. Save does not require
a successful Test Connection. Backend validation is authoritative on Test and use,
but cannot prevent saving an incomplete configuration. Add a scoped validation
state callback, e.g. `setValidationErrors(errors)`, reset on driver/form teardown,
and honor it before Test/Save. This is a proposed API, NOT used or invented by this
plugin. Current UI tests do not claim that invalid Save is blocked.

## 4. Separate editing controls from read-only guarantees

The current host `supportsReadOnlyQueries` treats `readonly=true` as an execution
guarantee, although the flag also hides mutations. This plugin leaves readonly and
read_only_queries false, implements no CRUD/DDL helper handlers, and disables
manage_tables/import/export. Do not set readonly=true merely to hide editing:
arbitrary editor SQL can write. A future host flag should independently disable
record editing and view mutation controls without changing MCP safety decisions.

## Desktop acceptance procedure (pending)

On Tabularis >=0.36.0 with the referenced keychain contract: install the local
archive, create Direct and Data API connections, verify only relevant fields are
visible, test each against an explicitly authorized test warehouse, save, reopen,
change mode, restart, and confirm secrets are only represented as stored values.
Inspect the saved connection JSON for secret *keys* only, never dump values.
Test incorrect passwords and expired SSO tokens. No production writes or implicit
AWS profile selection are allowed. The execution-identity proposal above must be
implemented before asserting full editor pagination acceptance.

## 5. PluginSelect popup coordinates

`packages/web-ui/src/utils/pluginSelectViewport.ts` spreads a DOMRect before
passing it to computeDropdownPosition. Browser DOMRect left/width accessors are
inherited and disappear in the spread. The current host tests use object literals,
which hide the defect. `patches/tabularis-select-domrect.patch` explicitly copies
these coordinates and adds a regression using inherited geometry. It is prepared,
not installed into the desktop app or submitted upstream. The plugin uses native
select controls with the same theme tokens meanwhile; popup rendering follows OS
styling and no longer depends on the broken host portal positioning.

## 6. Direct TCP and host-managed forwarding

The stock SSM and fixed SSH resolvers use standard host and port, then pass loopback
and the assigned local port to the driver. The plugin prefers these fields to
legacy extra settings. The official connector uses the socket host for TLS
hostname verification. Host-managed TCP forwarding with database credentials therefore
requires an explicit Certificate only selection. Neither mode disables TLS
certificate chain verification.

The Direct URL must include the actual database port. Tabularis retains its
parsed destination on the saved card and resolves host and port for TCP
forwarding before calling the driver. The backend preserves that resolved
address even though its connection URI still carries the remote address.

Kubernetes forwarding uses the resource and port from its own tab and also passes
a loopback endpoint to the plugin. The offline checks cover all three forwarded
parameter shapes. Live forwarding remains unverified.

## Form layout limits in Tabularis 0.36.0

The extra_fields slot does not control the standard form fields. Direct URL
import fills the host fields. Data API uses editable extra fields and the
standard database input. The host card currently reads host and port, so it
cannot show the Data API target and region from extra.

## Proposed host import callback and connection subtitle

This proposal is for review after trying the Direct form. It does not change
the Tabularis source or require it for Direct.

- An optional driver import RPC receives the URI on an explicit import action.
  It returns a validated draft patch for host, port, database and ordinary
  extra fields. Apply the patch atomically to the current connection form.
  Keep credentials in the existing keychain flow and isolate driver-owned
  fields when the user changes drivers. The form remains editable after
  import and Test/Save use the edited values. Existing drivers keep the
  current parser unless they opt in.
- Add an optional connection subtitle derived from non-secret form fields.
  Recompute it on save, including edits after import. A Data API connection
  can show `eu-west-1 · analytics · dev` with no TCP address. A separate
  descriptive field keeps DNS and tunnel routing based on actual host/port.
  Both cards and list rows should render it with a fallback to their current
  address display. Guard against rendering credentials from imported URLs.
