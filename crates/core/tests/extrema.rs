//! Measure selector calls rather than assuming a time limit on the test machine.
use oxide_parse_core::{Dom, Expr, Plan, Value};
use std::cell::Cell;

#[derive(Default)]
struct Catalog {
    root_reads: Cell<usize>,
    scores: Cell<usize>,
    output_reads: Cell<usize>,
}

impl Dom for Catalog {
    type Node = usize;
    type Sel = String;
    const NAME: &'static str = "catalog";

    fn compile_css(src: &str) -> Result<String, String> {
        Ok(src.to_owned())
    }

    fn root(&self) -> usize {
        0
    }

    fn select(&self, node: &usize, selector: &String, _: bool, out: &mut Vec<usize>) {
        assert_eq!(*node, 0);
        match selector.as_str() {
            "target" => {
                self.root_reads.set(self.root_reads.get() + 1);
                out.push(42);
            }
            "item" => out.extend(1..=1000),
            _ => {}
        }
    }

    fn text(&self, node: &usize) -> String {
        node.to_string()
    }

    fn html(&self, node: &usize, _: bool) -> String {
        self.text(node)
    }

    fn attr(&self, node: &usize, name: &str) -> Option<String> {
        let reads = if name == "price" {
            &self.scores
        } else {
            &self.output_reads
        };
        reads.set(reads.get() + 1);
        Some(node.to_string())
    }

    fn to_value(&self, node: &usize) -> Value {
        Value::Int(*node as i64)
    }

    fn node_key(&self, node: &usize) -> usize {
        *node
    }
}

#[test]
fn only_score_each_item_and_only_read_the_winner_once() {
    let ir = Expr::from_json(
        r#"{"pipe":[{"css":"item"},{"min_by":{
        "unique":true,"key":{"pipe":["root",{"css":"target"},"one","text","int",
            {"sub":{"pipe":[{"attr":"price"},"int"]}},{"pow":{"lit":2}}]}
    }},{"attr":"id"}]}"#,
    )
    .unwrap();
    let plan = Plan::compile::<Catalog>(&ir).unwrap();
    for _ in 0..2 {
        let catalog = Catalog::default();
        let mut session = plan.start_dom(&catalog, Value::Null).unwrap();
        assert_eq!(session.take_result().unwrap(), Value::Str("42".into()));
        assert_eq!(catalog.root_reads.get(), 1);
        assert_eq!(catalog.scores.get(), 1000);
        assert_eq!(catalog.output_reads.get(), 1);
    }
}
