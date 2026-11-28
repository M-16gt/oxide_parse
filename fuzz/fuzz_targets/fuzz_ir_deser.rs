#![no_main]

use arbitrary::Arbitrary;
use libfuzzer_sys::fuzz_target;
use oxide_parse_core::{compile, Expr, Value};

#[derive(Arbitrary, Debug)]
struct IrCase<'a> {
    ir_text: &'a str,
    doc_text: &'a str,
}

fuzz_target!(|input: IrCase<'_>| {
    let ir = Expr::from_json(input.ir_text)
        .ok()
        .or_else(|| Expr::from_yaml(input.ir_text).ok());
    let Some(expr) = ir else {
        return;
    };

    for backend in ["lite", "stream", "scraper", "auto", "json", "xml"] {
        if let Ok(plan) = compile(&expr, backend) {
            let _ = plan.extract(input.doc_text, Value::Null);
        }
    }
});
