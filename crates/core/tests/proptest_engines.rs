#![cfg(all(
    feature = "engine-scraper",
    feature = "engine-lite",
    feature = "engine-stream",
    feature = "engine-json"
))]

use oxide_parse_core::dom::{Dom, Walk};
use oxide_parse_core::lite::LiteDoc;
use oxide_parse_core::markdown::Renderer;
use oxide_parse_core::markup::arena::Doc;
use oxide_parse_core::markup::css::Selector;
use oxide_parse_core::markup::events::{has_dom_reparenting_quirk, Events};
use oxide_parse_core::markup::tokenizer::{attrs, Tokenizer};
use oxide_parse_core::{compile, xpath, Expr, Value};
use proptest::prelude::*;
use serde_json::json;

fn probe_ir() -> Expr {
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
}

fn arb_tag() -> impl Strategy<Value = &'static str> {
    prop_oneof![
        Just("div"),
        Just("p"),
        Just("span"),
        Just("ul"),
        Just("li"),
        Just("b"),
        Just("i"),
        Just("em"),
        Just("strong"),
        Just("code"),
        Just("strike"),
        Just("nobr"),
        Just("a"),
        Just("table"),
        Just("tbody"),
        Just("tr"),
        Just("td"),
        Just("th"),
        Just("select"),
        Just("optgroup"),
        Just("option"),
        Just("script"),
        Just("style"),
        Just("br"),
    ]
}

fn arb_fragment() -> impl Strategy<Value = String> {
    let text_piece = prop_oneof![
        Just("hello".to_string()),
        Just(" world ".to_string()),
        Just("a&amp;b".to_string()),
        Just("&#x27;x&#62;".to_string()),
        Just("12.34".to_string()),
        "[a-zA-Z0-9 .,:/_-]{0,12}",
    ];
    let attrs_piece = prop_oneof![
        Just("".to_string()),
        Just(" id=\"n1\"".to_string()),
        Just(" class=\"item active\"".to_string()),
        Just(" href=\"/p/1\"".to_string()),
        Just(" href=\"https://example.org/x?a=1&amp;b=2\" class=\"btn\"".to_string()),
        Just(" data-k=\"v\"".to_string()),
    ];
    let misnested = prop_oneof![
        Just("<b><i>1</b>2</i>".to_string()),
        Just("<a href='/x'><p>inside</a>after</p>".to_string()),
        Just("<b><button>foo</b>bar".to_string()),
        Just("<table>stray<tr><td>cell</td></tr><a href='/t'>oops</a></table>".to_string()),
        Just("<table><select><option>3</select></table>".to_string()),
        Just("<p>one<p>two<div>three</div>".to_string()),
        Just("<ul><li>a<li>b</ul>".to_string()),
        Just("<!-- comment --><br><span/>after".to_string()),
    ];
    let token_piece = prop_oneof![
        3 => (arb_tag(), attrs_piece).prop_map(|(t, a)| format!("<{t}{a}>")),
        2 => arb_tag().prop_map(|t| format!("</{t}>")),
        3 => text_piece,
        2 => misnested,
    ];
    prop::collection::vec(token_piece, 1..28).prop_map(|parts| parts.concat())
}

fn arb_streamable_ir() -> impl Strategy<Value = Expr> {
    let sel = prop_oneof![
        Just("div"),
        Just("p"),
        Just("span"),
        Just("li"),
        Just("a"),
        Just("b"),
        Just("i"),
        Just("td"),
        Just(".item"),
        Just("div > p"),
        Just("a[href^='/']"),
    ];
    let scalar = sel.prop_flat_map(|s| {
        prop_oneof![
            Just(json!({"pipe": [{"css": s}, "text", "strip"]})),
            Just(json!({"pipe": [{"css": s}, "own_texts"]})),
            Just(json!({"pipe": [{"css": s}, {"attr": "href"}]})),
            Just(json!({"pipe": [{"css": s}, {"has_attr": "class"}]})),
            Just(json!({"pipe": [{"css": s}, "exists"]})),
            Just(json!({"pipe": [{"css": s}, "count"]})),
        ]
    });
    let list_item = prop_oneof![
        Just("div"),
        Just("li"),
        Just("p"),
        Just("a"),
        Just("tr"),
    ]
    .prop_map(|s| {
        json!({
            "pipe": [
                {"css": s},
                {
                    "map": {
                        "object": {
                            "text": {"pipe": ["text"]},
                            "href": {"pipe": [{"attr": "href"}]},
                            "b_count": {"pipe": [{"css": "b"}, "count"]}
                        }
                    }
                }
            ]
        })
    });
    (scalar.clone(), scalar, list_item).prop_map(|(f1, f2, lst)| {
        let doc = json!({"object": {"f1": f1, "f2": f2, "items": lst}});
        Expr::from_json(&doc.to_string()).unwrap()
    })
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(96))]

    #[test]
    fn prop_lite_equals_stream_on_generated_html_and_schemas(
        html in arb_fragment(),
        ir in arb_streamable_ir(),
    ) {
        let lite = compile(&ir, "lite").unwrap();
        let stream = compile(&ir, "stream").unwrap();
        let lhs = lite.extract(&html, Value::Null).unwrap();
        let rhs = stream.extract(&html, Value::Null).unwrap();
        prop_assert_eq!(lhs, rhs);
    }

    #[test]
    fn prop_auto_equals_scraper_differential(
        html in arb_fragment(),
        ir in arb_streamable_ir(),
    ) {
        let auto = compile(&ir, "auto").unwrap();
        let scraper = compile(&ir, "scraper").unwrap();
        let lhs = auto.extract(&html, Value::Null).unwrap();
        let rhs = scraper.extract(&html, Value::Null).unwrap();
        prop_assert_eq!(lhs, rhs);
    }

    #[test]
    fn prop_lite_matches_scraper_without_dom_reparent_quirk(html in arb_fragment()) {
        if !has_dom_reparenting_quirk(&html) {
            let ir = probe_ir();
            let lite = compile(&ir, "lite").unwrap();
            let scraper = compile(&ir, "scraper").unwrap();
            let lhs = lite.extract(&html, Value::Null).unwrap();
            let rhs = scraper.extract(&html, Value::Null).unwrap();
            prop_assert_eq!(lhs, rhs);
        }
    }

    #[test]
    fn prop_parsers_and_markdown_never_panic(
        raw in ".*",
        sel in "[a-zA-Z0-9_.*#\\[\\]=^$*|~+>:,()'\" -]{0,40}",
        xp in "[a-zA-Z0-9_/@\\[\\]()='\" .|*+-]{0,40}",
        ops in prop::collection::vec((0u8..4, arb_tag(), ".*"), 0..24),
    ) {
        let mut htok = Tokenizer::new(&raw);
        while let Some(t) = htok.next_token() {
            if let oxide_parse_core::markup::tokenizer::Token::Start { attrs: a, .. } = t {
                for _ in attrs(a) {}
            }
        }
        let mut xtok = Tokenizer::new_xml(&raw);
        while xtok.next_token().is_some() {}
        for _ in Events::new(&raw) {}
        let _ = Doc::parse(&raw);
        let _ = Doc::parse_xml(&raw);

        if let Ok(parsed_sel) = Selector::parse(&sel) {
            let doc = LiteDoc::parse(&raw);
            let dom = doc.dom();
            let mut found = Vec::new();
            dom.select(&dom.root(), &parsed_sel, false, &mut found);
        }
        if let Ok(parsed_xp) = xpath::parse(&xp) {
            let doc = LiteDoc::parse(&raw);
            let dom = doc.dom();
            let _ = xpath::evaluate(&dom, &dom.root(), &parsed_xp);
        }
        if let Ok(ir) = Expr::from_json(&raw) {
            for backend in ["lite", "stream", "scraper", "auto", "json", "xml"] {
                if let Ok(plan) = compile(&ir, backend) {
                    let _ = plan.extract(&raw, Value::Null);
                }
            }
        }

        // Feed arbitrary unbalanced Walk sequences into markdown::Renderer.
        let mut md = Renderer::new();
        for (kind, tag, text) in ops {
            match kind {
                0 => md.feed(Walk::Open { name: tag, attr: &|_| None }),
                1 => md.feed(Walk::Close { name: tag }),
                _ => md.feed(Walk::Text(&text)),
            }
        }
        let _ = md.finish();
    }
}
