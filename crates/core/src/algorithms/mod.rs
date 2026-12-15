//! Only the algorithm name is persisted. Resolve it once per compiled operation.
use crate::Value;

mod weighted_stats;

#[derive(Debug)]
pub(crate) struct Algorithm {
    pub(crate) name: &'static str,
    run: fn(&Value) -> Value,
}

include!(concat!(env!("OUT_DIR"), "/algorithms.rs"));

impl Algorithm {
    pub(crate) fn resolve(name: &str) -> Result<&'static Self, String> {
        ALGORITHMS
            .iter()
            .find(|a| a.name == name)
            .ok_or_else(|| format!("unknown algorithm {name:?} in this build"))
    }

    pub(crate) fn evaluate(&self, input: &Value) -> Value {
        match input {
            Value::Null | Value::Pending(_) => Value::Null,
            _ => (self.run)(input),
        }
    }
}
