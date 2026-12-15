//! Length of the longest strictly increasing subsequence of integer observations.
//! Build this directory with OXIDE_PARSE_ALGORITHMS_DIR, then call
//! T["samples"].xpath("rust:call('lis_length_v1')").
use crate::Value;

pub(super) fn run(input: &Value) -> Value {
    let Value::List(samples) = input else {
        return Value::Null;
    };
    // tails[k] is the smallest possible last value of a subsequence of length k+1.
    let mut tails = Vec::new();
    for sample in samples {
        let Value::Int(x) = sample else {
            return Value::Null;
        };
        let i = tails.partition_point(|tail| tail < x);
        if i == tails.len() {
            tails.push(*x);
        } else {
            tails[i] = *x;
        }
    }
    Value::Int(tails.len() as i64)
}

#[cfg(all(test, feature = "engine-json"))]
mod tests {
    use crate::{compile, Expr, Value};

    #[test]
    fn resolve_external_module_from_a_saved_plan() {
        let ir = r#"{"pipe":[{"key":"samples"},{"xpath":"rust:call('lis_length_v1')"}]}"#;
        let plan = compile(&Expr::from_json(ir).unwrap(), "json").unwrap();
        for (samples, expected) in [
            ("[3,1,2,2,5,4]", Value::Int(3)),
            ("[9,7,5]", Value::Int(1)),
            ("[]", Value::Int(0)),
            ("[1,null]", Value::Null),
            ("null", Value::Null),
        ] {
            let document = format!(r#"{{"samples":{samples}}}"#);
            assert_eq!(plan.extract(&document, Value::Null).unwrap(), expected);
        }
    }
}
