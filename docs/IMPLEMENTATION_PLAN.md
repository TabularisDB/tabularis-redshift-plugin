# Amazon Redshift driver implementation plan

This is the original scaffold plan. For the implementation now under review,
use the [README](../README.md), [development status](STATUS.md), and
[verification matrix](TEST-MATRIX.md).

Redshift speaks a PostgreSQL-derived wire protocol and dialect, but its catalog,
types, paging and authentication differ from PostgreSQL. Each step below must
be validated against a real Redshift cluster or Redshift Serverless workgroup,
not only against a local PostgreSQL server.

## 1. Prove authentication and connection context

Start with a draft PR implementing `test_connection`. Begin with database
user and password authentication over TLS on port 5439, then record how IAM
temporary credentials (`GetClusterCredentials` or Serverless
`GetCredentials`) could follow. Confirm which host credential fields store the
secret and which per-connection fields carry the endpoint, database and
optional workgroup or cluster identifier. Keep secrets out of logs, examples
and repository fixtures.

Unit-test connection-string and option parsing in CI. In the live smoke test,
query `current_user`, `current_database()` and `version()`. Switch between
two saved connections and verify the values each time. Cover wrong passwords,
TLS failures, paused clusters and insufficient grants with clear errors.

## 2. Browse visible metadata

Implement database, schema, table, column and view discovery through Redshift
system views (`SVV_ALL_SCHEMAS`, `SVV_ALL_TABLES`, `SVV_ALL_COLUMNS`,
`SVV_TABLE_INFO`), and note what `pg_catalog` returns differently. Seed a
fixture with a regular table, a late-binding view, a materialized view, an
external (Spectrum) schema if available, a reserved word and a quoted
mixed-case name. Verify exact names, types and schema qualification. Repeat
under a restricted user to check visibility. Enable each manifest capability
alongside its tested handler, and switch `sql_dialect` to `postgres` only after
the editor behavior has been checked against Redshift.

## 3. Run and cancel queries

Implement query execution with paging that works with Redshift's leader-node
model. Test large results for missing or repeated rows, including a page
boundary, and verify table browsing limits and offsets. Exercise statement
timeouts, `pg_cancel_backend` cancellation and dropped connections. Run a
query in both the editor and a notebook.

## 4. Preserve Redshift values

Add fixtures for NULL, `DECIMAL(38, x)`, `BIGINT`, `REAL`/`DOUBLE PRECISION`,
`BOOLEAN`, `CHAR`/`VARCHAR` with multibyte text, `VARBYTE`, `DATE`, `TIME`,
`TIMETZ`, `TIMESTAMP`, `TIMESTAMPTZ`, `INTERVAL`, `SUPER` (nested JSON) and
`GEOMETRY`. Compare rendered values with the seed SQL and document how
precision and time zones are represented in Tabularis. Keep grid edits, DDL and
Visual EXPLAIN disabled until each has its own tested implementation.

## 5. Qualify the first release

Commit seed and cleanup SQL plus an opt-in live-cluster test recipe. Record the
tested cluster or Serverless configuration, node type, auth method and minimum
grants. Verify installation from the packaged archives, then publish a
prerelease and submit the tested manifest to the registry. Update the
[driver plugin hub](https://github.com/TabularisDB/tabularis/issues/1145) and
bounty board with the release and any remaining limitations.
