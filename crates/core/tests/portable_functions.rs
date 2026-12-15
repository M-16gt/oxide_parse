#![cfg(feature = "engine-json")]
use oxide_parse_core::{compile, Expr, Value};
use serde_json::json;

#[test]
fn inline_tuple_and_cache_document_values() {
    let source = json!({
        "defs": {
            "pair": {"params":["x"], "body":[], "result":["tuple", "x", ["*", "x", "x"]]},
            "score": {"params":["p", "t"], "body":[[["a","b"],["@pair","t"]]], "result":["+", ["-", "p", "a"], "b"]}
        },
        "schema":{"pipe":[{"key":"xs"}, {"map":{"pipe":[{"call":{"fn":"score","args":[{"pipe":[]},{"pipe":["root",{"key":"base"}]}]}}]}}]}
    });
    let ir = Expr::from_json(&source.to_string()).unwrap();
    assert_eq!(serde_json::to_value(&ir).unwrap(), source);
    let engine = compile(&ir, "json").unwrap();
    assert!(engine.explain().contains("hoisted"));
    for base in [2, 3] {
        let doc = json!({"base":base,"xs":[2,3]});
        let result = engine
            .extract(&doc.to_string(), Value::Null)
            .unwrap()
            .to_json();
        let k = f64::from(base * base - base);
        assert_eq!(result, json!([2. + k, 3. + k]));
    }
}
