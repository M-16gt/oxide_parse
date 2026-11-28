#![no_main]

use libfuzzer_sys::fuzz_target;
use oxide_parse_core::markup::entities::{decode, decode_attr};
use oxide_parse_core::markup::tokenizer::{attrs, find_attr, Token, Tokenizer};

fuzz_target!(|data: &[u8]| {
    let Ok(src) = std::str::from_utf8(data) else {
        return;
    };

    let mut html_tok = Tokenizer::new(src);
    while let Some(tok) = html_tok.next_token() {
        match tok {
            Token::Start { attrs: raw, .. } => {
                for (k, v) in attrs(raw) {
                    let _ = k.len();
                    if let Some(val) = v {
                        let _ = decode_attr(val);
                    }
                }
                let _ = find_attr(raw, "href");
            }
            Token::End { name } => {
                let _ = name.len();
            }
            Token::Text { text, decode: d } => {
                if d {
                    let _ = decode(text);
                }
            }
        }
    }

    let mut xml_tok = Tokenizer::new_xml(src);
    while let Some(tok) = xml_tok.next_token() {
        if let Token::Text { text, decode: d } = tok {
            if d {
                let _ = decode(text);
            }
        }
    }
});
