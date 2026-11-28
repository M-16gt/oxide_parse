#![no_main]

use arbitrary::Arbitrary;
use libfuzzer_sys::fuzz_target;
use oxide_parse_core::dom::Dom;
use oxide_parse_core::lite::LiteDoc;
use oxide_parse_core::markup::css::Selector;
use oxide_parse_core::{compile, Expr, Value};
use serde_json::json;

#[derive(Arbitrary, Debug)]
struct CssCase<'a> {
    selector: &'a str,
    html: &'a str,
}

fuzz_target!(|input: CssCase<'_>| {
    let Ok(sel) = Selector::parse(input.selector) else {
        return;
    };

    let doc = LiteDoc::parse(input.html);
    let dom = doc.dom();
    let mut out = Vec::new();
    dom.select(&dom.root(), &sel, false, &mut out);

    let ir_str = json!({
        "object": {
            "count": {"pipe": [{"css": input.selector}, "count"]},
            "texts": {"pipe": [{"css": input.selector}, {"map": {"pipe": ["text"]}}]}
        }
    })
    .to_string();
    let Ok(ir) = Expr::from_json(&ir_str) else {
        return;
    };
    if let (Ok(lite), Ok(stream)) = (compile(&ir, "lite"), compile(&ir, "stream")) {
        let a = lite.extract(input.html, Value::Null).ok();
        let b = stream.extract(input.html, Value::Null).ok();
        assert_eq!(a, b);
    }
});
