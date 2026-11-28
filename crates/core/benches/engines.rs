//! Compare engines on the same schema. Run: cargo bench -p oxide_parse-core --features full --bench engines
use criterion::{black_box, criterion_group, criterion_main, BenchmarkId, Criterion, Throughput};
use oxide_parse_core::{compile, Engine, Expr, Value};

fn page(n: usize) -> String {
    let mut s = String::from("<html><body><h1>Catalog</h1><div id=list>");
    for i in 0..n {
        s.push_str(&format!(
            "<div class=\"product\" data-id=\"{i}\"><h2 class=\"name\">Product {i}</h2><span class=\"price\">${}.99</span><a class=\"link\" href=\"/p/{i}\">more</a><p class=\"desc\">Some description text for product {i}</p></div>",
            i % 500
        ));
        // noise the schema does not care about: this is where "no DOM" pays off
        s.push_str("<div class=\"banner\"><span>ad</span><span>ad</span><span>ad</span><ul><li>a</li><li>b</li><li>c</li></ul></div>");
    }
    s.push_str("</div></body></html>");
    s
}

const CAPTURE_SCHEMA: &str = r#"{"object":{
  "title":{"pipe":[{"css":"h1"},"text"]},
  "items":{"pipe":[{"css":".product"},{"map":{"object":{
    "id":{"pipe":[{"attr":"data-id"},"int"]},
    "name":{"pipe":[{"css":".name"},"text"]},
    "price":{"pipe":[{"css":".price"},"text","float"]},
    "url":{"pipe":[{"css":".link"},{"attr":"href"}]},
    "desc":{"pipe":[{"css":".desc"},"text"]}
  }}}]}}}"#;

fn bench(c: &mut Criterion) {
    let ir = Expr::from_json(CAPTURE_SCHEMA).unwrap();
    let plans: Vec<(&str, Box<dyn Engine>)> =
        ["scraper", "lite", "stream"].iter().map(|n| (*n, compile(&ir, n).unwrap())).collect();
    let mut g = c.benchmark_group("full_synthetic");
    for n in [100usize, 1000, 5000] {
        let src = page(n);
        g.throughput(Throughput::Bytes(src.len() as u64));
        for (name, plan) in &plans {
            g.bench_with_input(BenchmarkId::new(*name, n), &src, |b, s| b.iter(|| black_box(plan.extract(s, Value::Null).unwrap())));
        }
    }
    g.finish();
}

const CORPUS: [(&str, &str); 2] = [
    ("ownership", include_str!("corpus/rust-book-ownership.html")),
    ("iterators", include_str!("corpus/rust-book-iterators.html")),
];

fn real_pages(c: &mut Criterion) {
    let ir = Expr::from_json(r#"{"object":{"links":{"pipe":[{"css":"main a[href]"},{"map":{"pipe":[{"attr":"href"}]}}]}}}"#).unwrap();
    let plans: Vec<_> = ["lite", "scraper", "stream"].into_iter()
        .map(|name| (name, compile(&ir, name).unwrap())).collect();
    let mut group = c.benchmark_group("full_saved_html");
    for (page, source) in CORPUS {
        let expected = plans[1].1.extract(source, Value::Null).unwrap().to_json();
        assert!(expected["links"].as_array().is_some_and(|links| links.len() > 1));
        group.throughput(Throughput::Bytes(source.len() as u64));
        for (name, plan) in &plans {
            assert_eq!(plan.extract(source, Value::Null).unwrap().to_json(), expected);
            group.bench_function(BenchmarkId::new(*name, page), |b| {
                b.iter(|| black_box(plan.extract(black_box(source), Value::Null).unwrap()))
            });
        }
    }
    group.finish();

    let ir = Expr::from_json(r#"{"object":{"title":{"pipe":[{"css":"title"},"text"]}}}"#).unwrap();
    let stream = compile(&ir, "stream").unwrap();
    let dom = compile(&ir, "scraper").unwrap();
    let mut group = c.benchmark_group("early_exit_without_full_parse");
    for (page, source) in CORPUS {
        let expected = dom.extract(source, Value::Null).unwrap().to_json();
        assert!(expected["title"].as_str().is_some_and(|title| !title.is_empty()));
        assert_eq!(stream.extract(source, Value::Null).unwrap().to_json(), expected);
        group.bench_function(page, |b| {
            b.iter(|| black_box(stream.extract(black_box(source), Value::Null).unwrap()))
        });
    }
    group.finish();
}

criterion_group!(benches, bench, real_pages);
criterion_main!(benches);
