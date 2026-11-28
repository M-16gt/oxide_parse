#![no_main]

use libfuzzer_sys::fuzz_target;
use oxide_parse_core::dom::Dom;
use oxide_parse_core::lite::LiteDoc;
use oxide_parse_core::markdown::Renderer;
use oxide_parse_core::markup::arena::{Doc, NIL};
use oxide_parse_core::markup::events::Events;

fuzz_target!(|data: &[u8]| {
    let Ok(src) = std::str::from_utf8(data) else {
        return;
    };

    for _ in Events::new(src) {}

    let doc = Doc::parse(src);
    let mut cur = 0u32;
    while cur != NIL {
        cur = doc.next_preorder(cur, 0);
    }

    let xml = Doc::parse_xml(src);
    let mut xcur = 0u32;
    while xcur != NIL {
        xcur = xml.next_preorder(xcur, 0);
    }

    let lite = LiteDoc::parse(src);
    let dom = lite.dom();
    let mut md = Renderer::new();
    dom.walk(&dom.root(), &mut |ev| md.feed(ev));
    let _ = md.finish();
});
