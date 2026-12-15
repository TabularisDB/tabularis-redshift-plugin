# Opt-in Redshift verification

The default suite uses simulated AWS clients and no real profiles. The command
below requires a designated test warehouse and explicit authorization to use
it. It runs only read operations and synthetic SELECTs.

```sh
uv run python scripts/live_test.py \
  --config /path/to/authorized-test.json \
  --schema public --table authorized_test_table \
  --confirm-test-resource
```

The script verifies SELECT 1, discovery of databases, schemas, tables, views
and routines, and three pages of a synthetic result. The result checks exact
DECIMAL and BIGINT, NULL versus empty text and literal NULL, and Boolean.
A second SELECT checks VARBYTE bytes, the TIMESTAMPTZ instant and precision,
nested SUPER, and native GEOMETRY against the server's hexadecimal EWKB output.
Use a known test table with `--table` for typed column discovery. Without that
argument the script reports that column discovery was skipped. It prints
counts and outcomes without printing catalog names or result values.

This script runs outside Tabularis. For a Direct connection that depends on
Tabularis-managed SSH or SSM, use the desktop checks below.

Example non-secret Data API configuration:

```json
{"driver":"amazon-redshift","extra":{"mode":"data_api","target":"serverless","database":"dev","region":"eu-west-1","workgroup":"REPLACE_TEST_WORKGROUP","auth":"iam","aws_identity":"profile","profile":"REPLACE_EXPLICIT_TEST_PROFILE"}}
```

For Data API provisioned, use `target=provisioned` and `cluster` in place of
`workgroup`. For Secrets Manager set `auth=secret` and `secret_arn`.

Example Direct password configuration for a reachable test endpoint:

```json
{"driver":"amazon-redshift","host":"test-warehouse.example.com","port":5439,"database":"dev","extra":{"mode":"direct","target":"provisioned","auth":"database","username":"REPLACE_TEST_DB_USER","tls":"verify-full"}}
```

Run the same command with `--prompt-password` for this configuration.

For Direct IAM, set mode=direct, endpoint in host, port=5439, auth=iam, database,
region and the explicit profile. Provisioned additionally needs cluster and username;
Serverless needs workgroup and account_id. Direct database authentication can use
`--prompt-password`; the password is requested without echo and is never read from
the JSON file or printed. Do not commit any credential-bearing file.

Record mode, target and database for each case. Record endpoint and port for
Direct, and the region, cluster or workgroup and explicit profile for AWS
authentication. Include DB username or Secret ARN when the chosen method
requires it.

Still to verify on both provisioned and Serverless: valid/invalid authentication,
SSO expiration and refresh, profile AssumeRole refresh, cross-account isolation,
catalog visibility, representative DECIMAL/SUPER/VARBYTE/time values, multi-page
results, long-query cancellation (including CANCEL session ID on Serverless),
expired Data API sessions and quotas. Mutating transactions/batches need a separate
explicitly authorized disposable schema; this script never runs them.

## Desktop checks

1. In Tabularis save a new Direct test connection and a new Data API test
   connection. Test each before saving. For Direct, change Endpoint after an
   optional URL import and confirm the edited value survives reopening.
2. Restart Tabularis. Confirm the mode, destination and cache setting remain
   selected, and secret fields report that their values are in Keychain.
3. For Direct via SSM, run Test SSM and Test Connection separately. Record the
   tunnel result and SQL result. For fixed SSH, repeat using Test SSH.
4. Open the schema and compare the visible tables, views, columns and routine
   names with a known test account. Change the cache duration for one
   connection and verify it is still set when reopening the editor.
5. Export a small query result to CSV and JSON from the host grid. Check the
   decimal and bigint digits, Unicode and the representations of NULL and
   empty strings. Record any format that loses the distinction.
6. On the authorized test target, cancel an approved long-running SELECT.
   Record the editor outcome and, when observable, the terminal server
   state. Do not retry a query with an uncertain outcome to obtain evidence.

## Authentication acceptance

1. For Direct with a database password, use the authorized QA connection and
   run **Test SSM** first when applicable, then **Test Connection**. Verify that
   a valid test user connects and that a deliberately invalid password is
   rejected on a separate test connection. Use a disposable user for the
   invalid-password case and retain the working connection's credentials.
2. For Data API, configure the AWS region, database, target and explicit AWS
   profile. Select a database authentication method supported by that target.
   Run **Test Connection**, then run `SELECT current_user, current_database()`
   to confirm the effective database identity.
3. For an IAM Identity Center profile, run `aws sso login --profile PROFILE` and
   `aws sts get-caller-identity --profile PROFILE` locally. Test once with a
   valid session and again when the designated session has expired. If login
   is required, refresh that profile and repeat **Test Connection**.
4. For AssumeRole, confirm the expected role using the same STS command.
   Repeat **Test Connection** after the role credentials expire while the
   source profile is still valid. For the negative Data API case, use a test
   profile with a deliberately missing permission or an expired test session.

## SSM cache after a tunnel restart

1. Set **Schema cache retention (minutes)** to 30 or more on the saved Direct
   test connection. Set the TLS mode required for this tunnel as described in
   the [README](../README.md). Open the connection and expand a known schema,
   table and column list. Record the local SSM port.
2. Disconnect, end only that test forwarding session if it is still running,
   then reopen the same saved connection without restarting Tabularis. Confirm
   the new local port differs. Repeat the same explorer actions before the
   cache interval expires. Keep the saved database and DB identity unchanged
   and avoid running editor SQL on the connection between the two checks.
3. Look at Query History from an independent Redshift session or the AWS
   console. The identity SELECT against `current_namespace` may appear for
   each metadata request. The corresponding `SVV_*` reads for
   previously visited objects should appear on the first opening only.
4. Set the connection's cache retention to 0 and repeat the explorer actions
   after reconnecting. The catalog queries should run again. On a second
   authorized test target, verify that changing the destination of the same
   saved connection displays that target's own catalog.

## Extended Explorer and editor acceptance

1. On a designated warehouse, expand a registered Spectrum schema and a local
   schema. Compare an external table and its column types with
   `SHOW EXTERNAL TABLE schema_name.table_name`. Open a visible view definition
   and two overloads of an existing routine. Compare the parameters and
   definition for each signature.
2. Compare the column primary-key flags and foreign-key column order for an
   existing composite key with `SHOW CONSTRAINTS` under the same DB identity.
3. In Direct, run `SHOW search_path` and `EXPLAIN SELECT 1` individually and
   check the grids. On an authorized test schema, call a known read-only
   fixture procedure that returns an OUT value. For a refcursor fixture, run
   BEGIN, CALL, a bounded FETCH and ROLLBACK individually in the same tab.
4. In Data API, run `SELECT CAST(:amount AS DECIMAL(18,2))` and enter `12.34`
   in the editor prompt. Run a read-only two-SELECT script with Run All, check
   both result tabs, then change page in one result. Confirm Redshift Query
   History records one execution per original statement.
5. In one Data API tab, run BEGIN, SELECT and ROLLBACK individually. Repeat with
   COMMIT. Check the transaction indicator, then verify a second tab remains
   independent. Only use an authorized disposable schema for a batch that
   writes data. A failure in its second statement should roll back the first.

## Recording a result

Record a row per mode, target class and authentication case. Include the
Tabularis and plugin versions, platform, date, expected result and observed
result. For an invalid login use a designated test user or profile. For SSO
and AssumeRole, record the expired and refreshed cases using the named test
profile. For registry and platform checks, record the version and the install
source. Omit credentials, tokens and any sensitive query text.
