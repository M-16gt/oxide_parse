#![no_main]

use arbitrary::Arbitrary;
use libfuzzer_sys::fuzz_target;
use oxide_parse_core::dom::Dom;
use oxide_parse_core::lite::LiteDoc;
use oxide_parse_core::xpath;

#[derive(Arbitrary, Debug)]
struct XPathCase<'a> {
    expr: &'a str,
    html: &'a str,
}

fuzz_target!(|input: XPathCase<'_>| {
    let Ok(xp) = xpath::parse(input.expr) else {
        return;
    };

    let html_doc = LiteDoc::parse(input.html);
    let html_dom = html_doc.dom();
    let _ = xpath::evaluate(&html_dom, &html_dom.root(), &xp);

    let xml_doc = LiteDoc::parse_xml(input.html);
    let xml_dom = xml_doc.dom();
    let _ = xpath::evaluate(&xml_dom, &xml_dom.root(), &xp);
});
