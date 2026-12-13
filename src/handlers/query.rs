//! Connection and query execution.
//!
//! Retired scaffold. Production execution lives in the bundled Python driver.

use serde_json::Value;

use crate::rpc::{error_response, not_implemented};

pub fn test_connection(id: Value, _params: &Value) -> Value {
    // The production driver is plugin.py; the retained scaffold must fail closed.
    error_response(
        id,
        -32000,
        "Retired Rust scaffold; run the packaged Python driver.",
    )
}

pub fn execute_query(id: Value, _params: &Value) -> Value {
    // TODO: run the SQL in params.query and return
    //   { columns: [string], rows: [[any]], total_count: number, execution_time_ms: number }
    not_implemented(id, "execute_query")
}

pub fn explain_query(id: Value, _params: &Value) -> Value {
    // TODO: return the same shape as execute_query but for EXPLAIN.
    not_implemented(id, "explain_query")
}
