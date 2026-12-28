# Changelog

## 0.1.3

- Add **Server sessions** in Direct SQL and Data API mode: list active and idle
  sessions, cancel a running query, terminate a session and see which session
  blocks another. Blocking chains need Tabularis 0.38.0 or later. Thanks to
  @aaravmaloo.
- Report a clear message when the database user lacks permission for an
  operation, or when the selected session no longer exists.
- Document the roles needed to see and stop other users' sessions, and that the
  Sessions view can be billed on Redshift Serverless.

## 0.1.2

- Package locked dependencies for standard CPython 3.11 through 3.15 in each
  platform archive. The driver uses an interpreter installed on the machine.
- Share identical package directories across Python versions to reduce archive size.
- Report incompatible interpreters through JSON-RPC so Tabularis can show an
  actionable message instead of reporting a closed process channel.

## 0.1.1

- Add **Clear schema cache** to the sidebar for the active saved Redshift
  connection. Refresh the explorer after clearing to reload metadata.
- Prevent discovery already in flight from restoring invalidated catalog snapshots.
- Move the per-connection cache retention setting under **Advanced**. The plugin
  default remains 30 minutes.
- Improve the installation guide, platform paths and connection-form previews.

## 0.1.0

- Add the JSON-RPC scaffold, development plan, CI and release packaging.
- Develop Direct SQL and AWS Redshift Data API adapters with connection-specific
  authentication and Keychain fields.
- Add catalog browsing, bounded query results, cancellation and configurable
  schema caching.
- Package the Python driver, locked dependencies and connection form for Tabularis.
  The archive runs with CPython 3.13.
  See the [verification matrix](docs/TEST-MATRIX.md) for release prerequisites.
