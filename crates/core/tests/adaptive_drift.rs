//! Relocation after a selector stops matching must consider the whole scoped document.
#![cfg(all(feature = "engine-scraper", feature = "engine-lite"))]

use oxide_parse_core::{compile, Engine, Expr, Value};
use serde_json::json;

fn title_plan(engine: &str, mode: &str, threshold: f64) -> Box<dyn Engine> {
    let ir = json!({"pipe": [
        {"adaptive": {"css": "article > h2", "key": "title", "mode": mode, "threshold": threshold}},
        "first", "text"
    ]});
    let expr = Expr::from_json(&ir.to_string()).unwrap();
    compile(&expr, engine).unwrap()
}

#[test]
fn changed_tag_and_container_beat_unrelated_old_tag_after_store_reload() {
    let old = "<main><article><h2 data-field=title>Laptop</h2></article></main>";
    let new = "<main><section><h3 data-field=title>Laptop</h3></section></main><aside><h2>Other</h2></aside>";
    for engine in ["lite", "scraper"] {
        let original = title_plan(engine, "missing", 0.5);
        assert_eq!(original.extract(old, Value::Null).unwrap().to_json(), "Laptop");
        let state = original.adaptive_store().export_json();
        let reloaded = title_plan(engine, "missing", 0.5);
        reloaded.adaptive_store().import_json(&state).unwrap();
        assert_eq!(reloaded.extract(new, Value::Null).unwrap().to_json(), "Laptop", "{engine}");
        let healed = reloaded.adaptive_store().export_json();
        let store: serde_json::Value = serde_json::from_str(&healed).unwrap();
        assert_eq!(store["title"]["tag"], "h2");
        assert_eq!(store["title#healed"]["tag"], "h3");
    }
}

#[test]
fn late_text_match_is_not_discarded_by_a_structural_tie() {
    let old = "<article><h2>Laptop</h2></article>";
    let mut new = "<section><h2>Other</h2></section>".repeat(80);
    new.push_str("<section><h2>Laptop</h2></section>");
    for engine in ["lite", "scraper"] {
        for mode in ["missing", "verify", "strict"] {
            let plan = title_plan(engine, mode, 0.75);
            assert_eq!(plan.extract(old, Value::Null).unwrap().to_json(), "Laptop");
            assert_eq!(plan.extract(&new, Value::Null).unwrap().to_json(), "Laptop", "{engine} {mode}");
        }
    }
}

#[test]
fn strict_relocation_catches_a_late_competitor_and_preserves_the_store() {
    let old = "<article><h2>Laptop</h2></article>";
    let mut new = "<section><h2>Notebook</h2></section>".repeat(80);
    new.push_str("<section><h2>Desktop</h2></section>");
    for engine in ["lite", "scraper"] {
        let plan = title_plan(engine, "strict", 0.5);
        assert_eq!(plan.extract(old, Value::Null).unwrap().to_json(), "Laptop");
        let before = plan.adaptive_store().export_json();
        let result = plan.extract_detailed(&new, Value::Null).unwrap();
        assert_eq!(result.value.to_json(), json!(null), "{engine}");
        assert_eq!(result.misses.len(), 1, "{engine}");
        assert_eq!(plan.adaptive_store().export_json(), before, "{engine}");
    }
}

#[test]
fn empty_attributes_and_the_old_position_do_not_make_a_button_a_title() {
    let old = "<article><h2>Laptop</h2></article>";
    let new = "<article><button>Login</button></article><aside><section><b></b><h2>Notebook</h2><i></i></section></aside>";
    for engine in ["lite", "scraper"] {
        let plan = title_plan(engine, "missing", 0.5);
        assert_eq!(plan.extract(old, Value::Null).unwrap().to_json(), "Laptop");
        assert_eq!(plan.extract(new, Value::Null).unwrap().to_json(), "Notebook", "{engine}");
    }
}

#[test]
fn stable_attribute_can_identify_a_new_tag_even_when_the_value_changes() {
    let old = "<article><h2 data-field=title>Laptop</h2></article>";
    let new = "<article><h3 data-field=title>Notebook</h3></article><aside><h2>Sidebar</h2></aside>";
    for engine in ["lite", "scraper"] {
        let plan = title_plan(engine, "missing", 0.5);
        assert_eq!(plan.extract(old, Value::Null).unwrap().to_json(), "Laptop");
        assert_eq!(plan.extract(new, Value::Null).unwrap().to_json(), "Notebook", "{engine}");
    }
}

#[test]
fn stored_fingerprints_preserve_unicode_character_limits_and_normalized_spacing() {
    let attr = "🎧".repeat(121);
    let value = "Я".repeat(200);
    let html = format!("<article><h2 data-field='{attr}'>  A\t\n {value}  </h2></article>");
    for engine in ["lite", "scraper"] {
        let plan = title_plan(engine, "missing", 0.5);
        plan.extract(&html, Value::Null).unwrap();
        let stored: serde_json::Value = serde_json::from_str(&plan.adaptive_store().export_json()).unwrap();
        assert_eq!(stored["title"]["attrs"][0][1], "🎧".repeat(120), "{engine}");
        assert_eq!(stored["title"]["text"], format!("A {}", "Я".repeat(198)), "{engine}");
    }
}
