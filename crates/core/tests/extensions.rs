#![cfg(feature = "engine-json")]
use oxide_parse_core::{
    compile, compile_with_extensions, Expr, ExtensionFn, ExtensionRegistry, Value,
};
use std::sync::{
    atomic::{AtomicUsize, Ordering},
    Arc,
};

struct Difference;
impl ExtensionFn for Difference {
    fn call(&self, input: &Value, args: &[Value]) -> Result<Value, String> {
        match (input, args) {
            (Value::Int(a), [Value::Int(b)]) => Ok(Value::Int(a - b)),
            _ => Err("two integers required".into()),
        }
    }
}

struct Registry(AtomicUsize);
impl ExtensionRegistry for Registry {
    fn resolve(&self, name: &str) -> Option<Arc<dyn ExtensionFn>> {
        self.0.fetch_add(1, Ordering::Relaxed);
        if name == "shop:diff" {
            Some(Arc::new(Difference))
        } else {
            None
        }
    }
}

#[test]
fn resolve_at_compile_time_only() {
    let ir = Expr::from_json(r#"{"pipe":[{"key":"rows"},{"map":{"pipe":[{"call":{"fn":"shop:diff","args":[{"pipe":[]},{"pipe":["root",{"key":"base"}]}]}}]}}]}"#).unwrap();
    assert!(compile(&ir, "json").is_err());
    let registry = Arc::new(Registry(AtomicUsize::new(0)));
    let plan = compile_with_extensions(&ir, "json", None, false, Some(registry.clone())).unwrap();
    for _ in 0..3 {
        assert_eq!(
            plan.extract(r#"{"rows":[1,2,3],"base":1}"#, Value::Null)
                .unwrap()
                .to_json(),
            serde_json::json!([0, 1, 2])
        );
    }
    assert_eq!(registry.0.load(Ordering::Relaxed), 1);
}

#[test]
fn reject_mid_pipe_calls() {
    let ir = Expr::from_json(
        r#"{"pipe":[{"key":"a"},{"call":{"fn":"shop:diff","args":[{"pipe":[]},{"lit":1}]}}]}"#,
    )
    .unwrap();
    assert!(compile_with_extensions(
        &ir,
        "json",
        None,
        false,
        Some(Arc::new(Registry(AtomicUsize::new(0))))
    )
    .err()
    .unwrap()
    .to_string()
    .contains("must start"));
}

#[test]
fn package_is_data_and_extensions_are_provided_by_the_host() {
    let package = serde_json::json!({
        "oxide_ir": "1.0",
        "integrations": {"shop":{"git":"https://github.com/example/shop.git","rev":"v1.0"}},
        "schema": {"pipe":[{"call":{"fn":"shop:diff","args":[{"pipe":[]},{"lit":2}]}}]}
    });
    let ir = Expr::from_json(&package.to_string()).unwrap();
    assert_eq!(serde_json::to_value(&ir).unwrap(), package["schema"]);
    assert!(compile(&ir, "json").is_err());
    let registry = Arc::new(Registry(AtomicUsize::new(0)));
    let plan = compile_with_extensions(&ir, "json", None, false, Some(registry)).unwrap();
    assert_eq!(plan.extract("5", Value::Null).unwrap(), Value::Int(3));

    let mut invalid = package.clone();
    invalid["oxide_ir"] = serde_json::json!("2.0");
    assert!(Expr::from_json(&invalid.to_string()).is_err());
    invalid["defs"] = serde_json::json!({});
    assert!(Expr::from_json(&invalid.to_string()).is_err());
    let mut nested = package.clone();
    nested["schema"] = package;
    assert!(Expr::from_json(&nested.to_string()).is_err());
}

#[cfg(feature = "yaml")]
#[test]
fn yaml_package_matches_json_and_preserves_plain_ir() {
    let source = r#"oxide_ir: "1.0"
integrations:
  shop:
    git: https://github.com/example/shop.git
    rev: v1.0
schema:
  pipe:
    - call:
        fn: shop:diff
        args:
          - pipe: []
          - lit: 2
"#;
    let pinned = source.replace(
        "    rev: v1.0",
        &format!(
            "    rev: v1.0\n    sha256: {0}\n    wheels:\n      shop-1.0-cp39-abi3-win_amd64.whl: sha256:{0}",
            "a".repeat(64)
        ),
    );
    assert!(Expr::from_yaml(&pinned).is_ok());
    let index = pinned.replace(
        &format!("git: https://github.com/example/shop.git\n    rev: v1.0\n    sha256: {}", "a".repeat(64)),
        "pypi: shop==1.0",
    ).replace("cp39-abi3-win_amd64", "py3-none-any");
    assert!(Expr::from_yaml(&index).is_ok());
    for bad in ["shop>=1.0", "shop==2.0", "other==1.0", "shop==1.0\n    rev: v1.0"] {
        assert!(Expr::from_yaml(&index.replace("shop==1.0", bad)).is_err());
    }
    for bad in [
        ".whl",
        "-bad.whl",
        "shop-1.0-cp312-cp312-win_amd64.whl",
        "shop-1.0-cp39-abi3-linux_x86_64.whl",
        "shop-1.0-cp39-abi3-manylinux_2_28_x86_64.linux_x86_64.whl",
    ] {
        assert!(Expr::from_yaml(&pinned.replace("shop-1.0-cp39-abi3-win_amd64.whl", bad)).is_err());
    }
    assert!(Expr::from_yaml(&pinned.replace("win_amd64", "manylinux2014_x86_64.manylinux_2_17_x86_64")).is_ok());
    assert!(Expr::from_yaml(&pinned.replace("sha256:a", "md5:a")).is_err());
    let ir = Expr::from_yaml(source).unwrap();
    let expected =
        Expr::from_json(r#"{"pipe":[{"call":{"fn":"shop:diff","args":[{"pipe":[]},{"lit":2}]}}]}"#)
            .unwrap();
    assert_eq!(ir, expected);
    assert_eq!(
        Expr::from_yaml(&expected.try_to_yaml().unwrap()).unwrap(),
        expected
    );
    assert!(Expr::from_yaml(&source.replace("1.0", "2.0")).is_err());
    assert!(
        Expr::from_yaml(&source.replace("    rev: v1.0", "    rev: v1.0\n    sha256: broken"))
            .is_err()
    );
    let registry = Arc::new(Registry(AtomicUsize::new(0)));
    let plan = compile_with_extensions(&ir, "json", None, false, Some(registry)).unwrap();
    assert_eq!(plan.extract("5", Value::Null).unwrap(), Value::Int(3));
}
