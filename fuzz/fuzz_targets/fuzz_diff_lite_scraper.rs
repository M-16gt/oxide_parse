#![no_main]

use libfuzzer_sys::fuzz_target;
use oxide_parse_core::markup::events::has_dom_reparenting_quirk;
use oxide_parse_core::{compile, Expr, Value};
use serde_json::json;
use std::sync::OnceLock;

fn probe_ir() -> &'static Expr {
    static IR: OnceLock<Expr> = OnceLock::new();
    IR.get_or_init(|| {
        let raw = json!({
            "object": {
                "n_div": {"pipe": [{"css": "div"}, "count"]},
                "n_p": {"pipe": [{"css": "p"}, "count"]},
                "n_li": {"pipe": [{"css": "li"}, "count"]},
                "n_td": {"pipe": [{"css": "td"}, "count"]},
                "n_th": {"pipe": [{"css": "th"}, "count"]},
                "n_a": {"pipe": [{"css": "a"}, "count"]},
                "n_span": {"pipe": [{"css": "span"}, "count"]},
                "n_script": {"pipe": [{"css": "script"}, "count"]},
                "n_option": {"pipe": [{"css": "option"}, "count"]},
                "n_optgroup": {"pipe": [{"css": "optgroup"}, "count"]},
                "first_p": {"pipe": [{"css": "p"}, "text"]},
                "first_a_href": {"pipe": [{"css": "a"}, {"attr": "href"}]},
                "all_p": {"pipe": [{"css": "p"}, {"map": {"pipe": ["text"]}}]},
                "all_li": {"pipe": [{"css": "li"}, {"map": {"pipe": ["text"]}}]},
                "links": {
                    "pipe": [
                        {"css": "a"},
                        {"map": {"object": {"href": {"pipe": [{"attr": "href"}]}, "text": {"pipe": ["text"]}}}}
                    ]
                }
            }
        });
        Expr::from_json(&raw.to_string()).unwrap()
    })
}

fuzz_target!(|data: &[u8]| {
    let Ok(html) = std::str::from_utf8(data) else {
        return;
    };
    let ir = probe_ir();
    let lite = compile(ir, "lite").unwrap();
    let stream = compile(ir, "stream").unwrap();
    let scraper = compile(ir, "scraper").unwrap();
    let auto = compile(ir, "auto").unwrap();

    let v_lite = lite.extract(html, Value::Null).unwrap();
    let v_stream = stream.extract(html, Value::Null).unwrap();
    let Ok(v_scraper) = scraper.extract(html, Value::Null) else {
        return;
    };
    let Ok(v_auto) = auto.extract(html, Value::Null) else {
        return;
    };

    assert_eq!(v_lite, v_stream, "lite vs stream invariant broke");
    assert_eq!(v_auto, v_scraper, "auto vs scraper differential broke");
    if !has_dom_reparenting_quirk(html) {
        assert_eq!(v_lite, v_scraper, "undetected lite vs scraper divergence");
    }
});
