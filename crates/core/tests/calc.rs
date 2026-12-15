#![cfg(feature = "engine-json")]
use oxide_parse_core::{compile, Expr, Value};
use serde_json::json;

#[test]
fn lexical_slots_are_local_to_one_evaluation() {
    let ir = Expr::from_json(
        r#"{"pipe":[{"let":{"bindings":{
        "z":{"pipe":[{"key":"target"}]},
        "a":{"pipe":[{"calc":"$z * 2"}]}
    },"body":{"pipe":[{"key":"rows"},{"min_by":{"key":{"pipe":[{"calc":"abs(. - $a)"}]}}}]}}}]}"#,
    )
    .unwrap();
    let plan = compile(&ir, "json").unwrap();
    for n in [1, 3, 1] {
        let doc = json!({"target":n,"rows":[2,6]});
        assert_eq!(
            plan.extract(&doc.to_string(), Value::Null).unwrap(),
            Value::Int(n * 2)
        );
    }
}

#[test]
fn errors_and_unselected_branches() {
    for formula in ["if(1, 7, 1 / 0)", "let x = 3; if(x <= 2, sqrt(-1), x + 4)"] {
        let ir = Expr::from_json(&json!({"pipe":[{"calc":formula}]}).to_string()).unwrap();
        assert_eq!(
            compile(&ir, "json")
                .unwrap()
                .extract("{}", Value::Null)
                .unwrap(),
            Value::Float(7.0)
        );
    }
    for formula in [
        "$unknown + 1",
        "let a=1; let a=2; a",
        "let x = ; 0",
        "if(1,2)",
        "foo(1)",
    ] {
        let ir = Expr::from_json(&json!({"pipe":[{"calc":formula}]}).to_string()).unwrap();
        assert!(compile(&ir, "json").is_err(), "{formula}");
    }
}
