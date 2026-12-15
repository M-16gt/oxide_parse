//! IR -> compiled plan. Selectors and regexes are compiled once (and de-duplicated),
//! then a small peephole optimiser rewrites pipelines.
use crate::adaptive::{self, Store};
use crate::algorithms::Algorithm;
use crate::dom::Dom;
use crate::error::{fmt_path, Error, Result};
use crate::ir::{Expr, OnError, Op};
use crate::value::Value;
use crate::xpath::{self, XPathExpr};
use regex::Regex;
use std::collections::HashMap;
use std::sync::Arc;
use std::fmt::Write;

#[derive(Debug, Clone)]
pub(crate) enum CExpr {
    Pipe(Vec<COp>),
    Object(Vec<(String, CExpr)>),
    List(Vec<CExpr>),
    Lit(Value),
}

/// One step of a fused `parse_json()[...][...]` chain.
#[derive(Debug, Clone)]
pub(crate) enum JsonSeg {
    Key(String),
    At(usize),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum FetchOnError {
    Raise,
    Null,
    Stop,
}

impl FetchOnError {
    #[inline]
    pub(crate) fn as_str(self) -> &'static str {
        match self {
            FetchOnError::Raise => "raise",
            FetchOnError::Null => "null",
            FetchOnError::Stop => "stop",
        }
    }
}

#[derive(Debug, Clone, Copy)]
pub(crate) enum Arithmetic {
    Add,
    Sub,
    Mul,
    Div,
    Pow,
    Rsub,
    Rdiv,
    Rpow,
}

impl Arithmetic {
    pub(crate) fn name(self) -> &'static str {
        match self {
            Self::Add => "add",
            Self::Sub => "sub",
            Self::Mul => "mul",
            Self::Div => "div",
            Self::Pow => "pow",
            Self::Rsub => "rsub",
            Self::Rdiv => "rdiv",
            Self::Rpow => "rpow",
        }
    }
}

#[derive(Debug, Clone)]
pub(crate) enum COp {
    Select(usize),
    XPath(usize),
    Formula(Box<xpath::Formula>),
    External { name: String, func: Arc<dyn crate::ExtensionFn>, args: Vec<CExpr> },
    Call { program: Box<xpath::Program>, args: Vec<CExpr>, id: usize },
    Let { bindings: Vec<CExpr>, body: CExpr },
    Var(usize),
    Algorithm(&'static Algorithm),
    // Optional (slot, prefix length) for lazy reuse between sibling expressions.
    SelectFirst(usize, Option<(usize, usize)>),
    SelectExists(usize),
    /// `multi`: a `map` follows, so a relocation after a redesign must find the whole list of records
    Adaptive {
        sel: usize,
        all: usize,
        key: String,
        threshold: f64,
        multi: bool,
        mode: crate::ir::AdaptiveMode,
        role: Option<String>,
        sample_rate: u32,
    },
    Repeated {
        all: usize,
        min_items: usize,
        similarity: f64,
    },
    Parent,
    Children,
    /// Optional document-local slot and length of the context-independent prefix.
    Root(Option<(usize, usize)>),
    Key(String),
    At(usize),
    Slice { start: Option<i64>, stop: Option<i64> },
    First,
    Last,
    One,
    Len,
    Neg,
    Abs,
    Arithmetic(Arithmetic, CExpr),
    Extreme { key: CExpr, max: bool, unique: bool },
    Attr(String),
    HasAttr(String),
    Text,
    TextOpts { sep: String, strip: bool, without: Option<usize>, br: Option<String>, deep: bool },
    OwnTexts,
    Comments { deep: bool },
    Doctype,
    Table { mode: u8, strip: bool, header_sep: String },
    Markdown { without: Option<usize> },
    Distill { keep: usize, max_text: usize, max_chars: usize },
    Html,
    InnerHtml,
    Meta(String),
    Index,
    Count,
    Exists,
    Map(CExpr),
    /// `map` with an error policy
    MapSafe(CExpr, OnError),
    ResolveUrl { base: Option<CExpr>, schemes: Option<Vec<String>> },
    JsJson(Option<String>),
    Sections { header: usize, items: Option<usize> },
    /// only exists between compilation steps: `group_by | map` is fused into `GroupMap`
    GroupBy { header: usize, items: Option<usize> },
    GroupMap { header: usize, items: Option<usize>, body: CExpr, mode: crate::ir::OnError },
    JsonLd { sel: usize, schema_type: Option<String>, resolve_refs: bool },
    Microdata { sel: usize, schema_type: Option<String> },
    NextFlight { sel: Option<usize>, key: Option<String> },
    MainContent,
    /// `mode`: 0 = auto, 1 = first, 2 = list
    MetaTags { sel: usize, prefixes: Vec<String>, mode: u8 },
    FlatMap(CExpr),
    Filter(CExpr),
    Unique { by: Option<CExpr>, keep_last: bool },
    Default(CExpr),
    Required,
    NonEmpty,
    /// evaluate an expression against the context (internal: used to move ops behind `follow` into its schema)
    Run(CExpr),
    Coalesce(Vec<CExpr>),
    Strip,
    Lower,
    Upper,
    Replace(String, String),
    Split(String),
    Join(String),
    Regex(Regex, usize),
    RegexAll(Regex, usize),
    Int,
    Float,
    Bool,
    ParseSrcset { pick: Option<String>, min_width: Option<usize>, min_density: Option<f64> },
    Price { decimal: Option<String>, currency: Option<String> },
    ParseJson,
    /// `parse_json` followed by `key` / `at` steps: navigates the parsed document by reference and converts only
    /// the selected leaf (the parsed text is cached per run, see `Eval::json_doc`)
    JsonPath(Vec<JsonSeg>),
    /// Parse an HTML string fragment with a standalone compiled plan (`format="auto"`).
    ParseHtml {
        eng: usize,
        fragment: Option<String>,
    },
    /// Parse an HTTP `Link` header string (RFC 8288).
    LinkHeader(Option<String>),
    /// Inspect element visibility (`static` CSS/HTML rules or precomputed `meta["visibility"]`).
    Visibility {
        mode: String,
        style_sel: usize,
        link_sel: usize,
        script_sel: usize,
    },
    /// Keep only visible nodes under `mode` (`"static"` or `"browser"`).
    Visible {
        mode: String,
        include_unknown: bool,
        style_sel: usize,
        link_sel: usize,
        script_sel: usize,
    },
    /// Read resolved static CSS property `name` (or full `{prop: value}` map when `None`).
    Style {
        name: Option<String>,
        style_sel: usize,
    },
    /// Parse a static JS call handler string (`openBook('BK-42')`).
    JsCall {
        name: Option<String>,
        arg: Option<usize>,
        strict: bool,
    },
    /// Extract a static JS string literal (`var = '...'` or bare `'...'`).
    JsString {
        var: Option<String>,
        max_bytes: usize,
    },
    /// Decode Base64 / Base64URL text.
    Base64Decode {
        encoding: String,
        urlsafe: bool,
        strict_padding: bool,
        max_bytes: usize,
        null_on_error: bool,
    },
    /// Decompose a `data:` URI into MIME/size/text/image metadata.
    ParseDataUri {
        encoding: Option<String>,
        verify_format: bool,
        max_bytes: usize,
    },
    /// Percent-decode `"url"` or `"form"` query text.
    UrlDecode {
        form_mode: bool,
        encoding: String,
        max_bytes: usize,
    },
    /// Decode even-length hex string.
    HexDecode {
        encoding: String,
        max_bytes: usize,
    },
    /// Decode unverified JWS/JWT header & payload.
    DecodeJwtUnverified {
        max_bytes: usize,
    },
    Eq(CExpr),
    Ne(CExpr),
    Contains(CExpr),
    StartsWith(CExpr),
    EndsWith(CExpr),
    Not,
    And(CExpr),
    Or(CExpr),
    If(CExpr, CExpr, CExpr),
    Follow {
        request: CExpr,
        meta: CExpr,
        sub: usize,
        /// operations that followed `follow(...)` in the pipeline: they moved into the sub-schema, but when no
        /// request is made (`request` is null) they still have to run, on `null` (`.default("-")`, `.required()`)
        on_null: Vec<COp>,
        on_error: FetchOnError,
    },
    FollowForeign {
        request: CExpr,
        meta: CExpr,
        foreign: usize,
        on_null: Vec<COp>,
        on_error: FetchOnError,
    },
    Paginate {
        pager: usize,
    },
}

pub(crate) struct ForeignSpec {
    pub(crate) engine: Arc<dyn crate::engine::Engine>,
    pub(crate) post: Vec<COp>,
}

#[derive(Debug, Clone)]
pub(crate) struct PaginateSpec {
    pub(crate) items: CExpr,
    pub(crate) next: CExpr,
    pub(crate) meta: CExpr,
    pub(crate) max_pages: Option<usize>,
    pub(crate) max_items: Option<usize>,
    pub(crate) unique_by: Option<CExpr>,
    pub(crate) keep_last: bool,
    pub(crate) post: Vec<COp>,
    pub(crate) on_error: FetchOnError,
}

/// A compiled, immutable, thread-safe extraction plan. `S` is the backend's selector type.
pub struct Plan<S> {
    pub(crate) sels: Vec<S>,
    pub(crate) sel_src: Vec<String>,
    pub(crate) xpaths: Vec<XPathExpr>,
    pub(crate) root: CExpr,
    pub(crate) subs: Vec<CExpr>,
    pub(crate) html_subs: Vec<Arc<dyn crate::engine::Engine>>,
    pub(crate) foreign_specs: Vec<ForeignSpec>,
    pub(crate) pagers: Vec<PaginateSpec>,
    pub(crate) notes: Vec<String>,
    pub(crate) ir: Expr,
    pub(crate) backend: &'static str,
    pub(crate) store: Arc<dyn Store>,
    pub(crate) samples: Arc<adaptive::SampleTracker>,
}

impl Plan<()> {
    /// A plan with no program; used to run value-only operations (see the stream engine).
    pub(crate) fn empty() -> Plan<()> {
        Plan {
            sels: Vec::new(),
            sel_src: Vec::new(),
            xpaths: Vec::new(),
            root: CExpr::Lit(Value::Null),
            subs: Vec::new(),
            html_subs: Vec::new(),
            foreign_specs: Vec::new(),
            pagers: Vec::new(),
            notes: Vec::new(),
            ir: Expr::Lit(serde_json::Value::Null),
            backend: "none",
            store: adaptive::default_store(),
            samples: Arc::new(adaptive::SampleTracker::default()),
        }
    }
}

impl<S> Plan<S> {
    /// Compile `ir` for backend `D`. Fails on bad selectors/regexes or unsupported features.
    pub fn compile<D: Dom<Sel = S>>(ir: &Expr) -> Result<Self> {
        Self::compile_with::<D>(ir, None)
    }

    /// Like [`Plan::compile`] with a custom fingerprint store for `adaptive` selectors
    /// (default: an in-memory store owned by the plan).
    pub fn compile_with<D: Dom<Sel = S>>(ir: &Expr, store: Option<Arc<dyn Store>>) -> Result<Self> {
        Self::compile_with_backend::<D>(ir, store, D::NAME)
    }

    pub(crate) fn compile_with_backend<D: Dom<Sel = S>>(
        ir: &Expr,
        store: Option<Arc<dyn Store>>,
        backend_name: &'static str,
    ) -> Result<Self> {
        Self::compile_with_opts::<D>(ir, store, backend_name, None, None)
    }

    pub(crate) fn compile_with_opts<D: Dom<Sel = S>>(
        ir: &Expr,
        store: Option<Arc<dyn Store>>,
        backend_name: &'static str,
        sub_html_backend: Option<&'static str>,
        registry: crate::extensions::Registry,
    ) -> Result<Self> {
        let mut c = Compiler::<D> {
            sels: Vec::new(),
            sel_src: Vec::new(),
            xpaths: Vec::new(),
            seen: HashMap::new(),
            shared_slots: 0,
            root_slots: 0,
            scope: Vec::new(),
            defs: indexmap::IndexMap::new(),
            calls: 0,
            registry,
            subs: Vec::new(),
            html_subs: Vec::new(),
            foreign_specs: Vec::new(),
            pagers: Vec::new(),
            notes: Vec::new(),
            path: Vec::new(),
            backend_name,
            sub_html_backend,
        };
        let root = c.expr(ir)?;
        Ok(Plan {
            sels: c.sels,
            sel_src: c.sel_src,
            xpaths: c.xpaths,
            root,
            subs: c.subs,
            html_subs: c.html_subs,
            foreign_specs: c.foreign_specs,
            pagers: c.pagers,
            notes: c.notes,
            ir: ir.clone(),
            backend: backend_name,
            store: store.unwrap_or_else(adaptive::default_store),
            samples: Arc::new(adaptive::SampleTracker::default()),
        })
    }

    pub fn ir(&self) -> &Expr {
        &self.ir
    }

    pub fn backend(&self) -> &'static str {
        self.backend
    }

    /// Human-readable description of the compiled plan.
    pub fn explain(&self) -> String {
        let mut out = String::new();
        let _ = writeln!(out, "Plan (backend: {})", self.backend);
        let _ = writeln!(out, "selectors: {} unique", self.sel_src.len());
        for (i, s) in self.sel_src.iter().enumerate() {
            let _ = writeln!(out, "  #{i} css {s:?}");
        }
        if !self.xpaths.is_empty() {
            let _ = writeln!(out, "xpath expressions: {}", self.xpaths.len());
            for (i, x) in self.xpaths.iter().enumerate() {
                let _ = writeln!(out, "  x{i} {:?}", x.source());
            }
        }
        let _ = writeln!(out, "follow sub-plans: {}", self.subs.len());
        if !self.foreign_specs.is_empty() {
            let _ = writeln!(out, "foreign follow sub-plans: {}", self.foreign_specs.len());
        }
        if !self.pagers.is_empty() {
            let _ = writeln!(out, "paginate plans: {}", self.pagers.len());
        }
        let _ = writeln!(out, "optimisations applied: {}", self.notes.len());
        for n in &self.notes {
            let _ = writeln!(out, "  - {n}");
        }
        let _ = writeln!(out, "root:");
        self.fmt_expr(&self.root, 1, &mut out);
        for (i, s) in self.subs.iter().enumerate() {
            let _ = writeln!(out, "sub-plan {i}:");
            self.fmt_expr(s, 1, &mut out);
        }
        for (i, p) in self.pagers.iter().enumerate() {
            let _ = writeln!(out, "pager {i} (max_pages={:?}, max_items={:?}):", p.max_pages, p.max_items);
            let _ = writeln!(out, "  items:");
            self.fmt_expr(&p.items, 2, &mut out);
            let _ = writeln!(out, "  next:");
            self.fmt_expr(&p.next, 2, &mut out);
        }
        out
    }

    fn sel_label(&self, name: &str, i: usize) -> String {
        format!("{name}[css {:?} #{i}]", self.sel_src[i])
    }

    fn label(&self, op: &COp) -> String {
        match op {
            COp::Select(i) => self.sel_label("select", *i),
            COp::Adaptive { sel, key, mode, .. } => format!("adaptive[css {:?} key={key:?} mode={mode:?}]", self.sel_src[*sel]),
            COp::Repeated { min_items, similarity, .. } => format!("repeated(min_items={min_items}, similarity={similarity})"),
            COp::XPath(i) => format!("xpath[{:?}]", self.xpaths[*i].source()),
            COp::Let { bindings, .. } => format!("let({} bindings)", bindings.len()),
            COp::Var(slot) => format!("var(slot={slot})"),
            COp::External { name, .. } => format!("extension({name})"),
            COp::Call { program, .. } => format!("call({})", program.name),
            COp::Formula(formula) if formula.calc => format!("calc({:?})", formula.source),
            COp::Formula(formula) => format!("xpath[{:?}]", formula.source),
            COp::Algorithm(algorithm) => format!("rust:call('{}')", algorithm.name),
            COp::SelectFirst(i, _) => self.sel_label("select_first", *i),
            COp::SelectExists(i) => self.sel_label("select_exists", *i),
            COp::Parent => "parent".into(),
            COp::Children => "children".into(),
            COp::Root(_) => "root".into(),
            COp::Key(k) => format!("key({k:?})"),
            COp::At(i) => format!("at({i})"),
            COp::Slice { start, stop } => format!("slice({start:?}, {stop:?})"),
            COp::First => "first".into(),
            COp::Last => "last".into(),
            COp::One => "one".into(),
            COp::Len => "len".into(),
            COp::Neg => "neg".into(),
            COp::Abs => "abs".into(),
            COp::Arithmetic(op, _) => op.name().into(),
            COp::Extreme { max, unique, .. } => {
                format!("{}(unique={unique})", if *max { "max_by" } else { "min_by" })
            }
            COp::Attr(a) => format!("attr({a:?})"),
            COp::HasAttr(a) => format!("has_attr({a:?})"),
            COp::TextOpts { sep, strip, without, br, deep } => {
                format!("text(sep={sep:?}, strip={strip}, without={without:?}, br={br:?}, deep={deep})")
            }
            COp::OwnTexts => "own_texts".into(),
            COp::Comments { deep } => format!("comments(deep={deep})"),
            COp::Doctype => "doctype".into(),
            COp::Table { mode, strip, .. } => format!("table(mode={mode}, strip={strip})"),
            COp::NonEmpty => "non_empty".into(),
            COp::Run(_) => "run".into(),
            COp::ParseJson => "parse_json".into(),
            COp::JsonPath(segs) => format!("json_path({} steps)", segs.len()),
            COp::ParseHtml { eng, fragment } => {
                format!("parse_html(backend={}, fragment={fragment:?})", self.html_subs[*eng].backend())
            }
            COp::LinkHeader(rel) => format!("link_header({rel:?})"),
            COp::Visibility { mode, .. } => format!("visibility(mode={mode:?})"),
            COp::Visible { mode, include_unknown, .. } => {
                format!("visible(mode={mode:?}, include_unknown={include_unknown})")
            }
            COp::Style { name, .. } => format!("style(name={name:?})"),
            COp::JsCall { name, arg, strict } => {
                format!("js_call(name={name:?}, arg={arg:?}, strict={strict})")
            }
            COp::JsString { var, .. } => format!("js_string(var={var:?})"),
            COp::Base64Decode { encoding, urlsafe, null_on_error, .. } => {
                format!("base64_decode(encoding={encoding:?}, urlsafe={urlsafe}, null_on_error={null_on_error})")
            }
            COp::ParseDataUri { encoding, verify_format, .. } => {
                format!("parse_data_uri(encoding={encoding:?}, verify_format={verify_format})")
            }
            COp::UrlDecode { form_mode, encoding, .. } => {
                format!("url_decode(form={form_mode}, encoding={encoding:?})")
            }
            COp::HexDecode { encoding, .. } => format!("hex_decode(encoding={encoding:?})"),
            COp::DecodeJwtUnverified { max_bytes } => format!("decode_jwt_unverified(max_bytes={max_bytes})"),
            COp::Text => "text".into(),
            COp::Markdown { without } => format!("markdown(without={without:?})"),
            COp::Distill { keep, max_text, max_chars } => format!("distill({keep}, {max_text}, {max_chars})"),
            COp::Html => "html".into(),
            COp::InnerHtml => "inner_html".into(),
            COp::Meta(k) => format!("meta({k:?})"),
            COp::Index => "index".into(),
            COp::Count => "count".into(),
            COp::Exists => "exists".into(),
            COp::Map(_) => "map".into(),
            COp::MapSafe(_, mode) => format!("map(on_error={mode:?})"),
            COp::ResolveUrl { .. } => "resolve_url".into(),
            COp::JsJson(v) => format!("js_json({v:?})"),
            COp::Sections { header, .. } => format!("sections(header=#{header})"),
            COp::GroupBy { header, .. } => format!("group_by(header=#{header}) (needs map)"),
            COp::GroupMap { header, mode, .. } => format!("group_by(header=#{header}).map(on_error={mode:?})"),
            COp::JsonLd { schema_type, resolve_refs, .. } => format!("json_ld({schema_type:?}, resolve_refs={resolve_refs})"),
            COp::Microdata { schema_type, .. } => format!("microdata({schema_type:?})"),
            COp::NextFlight { key, .. } => format!("next_flight({key:?})"),
            COp::MainContent => "main_content".into(),
            COp::MetaTags { prefixes, mode, .. } => format!("meta_tags({prefixes:?}, mode={mode})"),
            COp::FlatMap(_) => "flat_map".into(),
            COp::Filter(_) => "filter".into(),
            COp::Unique { keep_last, .. } => format!("unique(keep={})", if *keep_last { "last" } else { "first" }),
            COp::Default(_) => "default".into(),
            COp::Required => "required".into(),
            COp::Coalesce(_) => "coalesce".into(),
            COp::Strip => "strip".into(),
            COp::Lower => "lower".into(),
            COp::Upper => "upper".into(),
            COp::Replace(a, b) => format!("replace({a:?} -> {b:?})"),
            COp::Split(s) => format!("split({s:?})"),
            COp::Join(s) => format!("join({s:?})"),
            COp::Regex(r, g) => format!("regex({:?}, group={g})", r.as_str()),
            COp::RegexAll(r, g) => format!("regex_all({:?}, group={g})", r.as_str()),
            COp::Int => "int".into(),
            COp::Float => "float".into(),
            COp::Bool => "bool".into(),
            COp::ParseSrcset { pick, .. } => format!("parse_srcset(pick={pick:?})"),
            COp::Price { decimal, currency } => format!("price(decimal={decimal:?}, currency={currency:?})"),
            COp::Eq(_) => "eq".into(),
            COp::Ne(_) => "ne".into(),
            COp::Contains(_) => "contains".into(),
            COp::StartsWith(_) => "starts_with".into(),
            COp::EndsWith(_) => "ends_with".into(),
            COp::Not => "not".into(),
            COp::And(_) => "and".into(),
            COp::Or(_) => "or".into(),
            COp::If(..) => "if".into(),
            COp::Follow { sub, .. } => format!("follow -> sub-plan {sub}"),
            COp::FollowForeign { foreign, .. } => format!("follow(format=foreign) -> sub-plan {foreign}"),
            COp::Paginate { pager } => format!("paginate -> pager {pager}"),
        }
    }

    fn nested<'a>(op: &'a COp) -> Vec<(&'static str, &'a CExpr)> {
        match op {
            COp::Map(e) | COp::FlatMap(e) => vec![("body", e)],
            COp::Call { args, .. } | COp::External { args, .. } => args.iter().map(|e| ("arg", e)).collect(),
            COp::Let { bindings, body } => bindings.iter().map(|e| ("binding", e))
                .chain(std::iter::once(("body", body))).collect(),
            COp::Arithmetic(_, rhs) => vec![("rhs", rhs)],
            COp::Extreme { key, .. } => vec![("key", key)],
            COp::Filter(e) => vec![("predicate", e)],
            COp::Unique { by: Some(e), .. } => vec![("by", e)],
            COp::Default(e) => vec![("fallback", e)],
            COp::Run(e) => vec![("schema", e)],
            COp::MapSafe(e, _) => vec![("body", e)],
            COp::GroupMap { body, .. } => vec![("body", body)],
            COp::ResolveUrl { base: Some(e), .. } => vec![("base", e)],
            COp::Eq(e) | COp::Ne(e) | COp::Contains(e) | COp::StartsWith(e) | COp::EndsWith(e) => vec![("rhs", e)],
            COp::And(e) | COp::Or(e) => vec![("rhs", e)],
            COp::If(c, t, o) => vec![("cond", c), ("then", t), ("otherwise", o)],
            COp::Coalesce(es) => es.iter().map(|e| ("alt", e)).collect(),
            COp::Follow { request, meta, .. } | COp::FollowForeign { request, meta, .. } => {
                vec![("request", request), ("meta", meta)]
            }
            _ => vec![],
        }
    }

    fn fmt_expr(&self, e: &CExpr, ind: usize, out: &mut String) {
        let pad = "  ".repeat(ind);
        match e {
            CExpr::Lit(v) => {
                let _ = writeln!(out, "{pad}lit {v:?}");
            }
            CExpr::Object(fs) => {
                let _ = writeln!(out, "{pad}object");
                for (k, x) in fs {
                    let _ = writeln!(out, "{pad}  {k}:");
                    self.fmt_expr(x, ind + 2, out);
                }
            }
            CExpr::List(xs) => {
                let _ = writeln!(out, "{pad}list");
                for x in xs {
                    self.fmt_expr(x, ind + 1, out);
                }
            }
            CExpr::Pipe(ops) => {
                let line = ops.iter().map(|o| self.label(o)).collect::<Vec<_>>().join(" | ");
                let _ = writeln!(out, "{pad}{}", if line.is_empty() { "(identity)".to_string() } else { line });
                for o in ops {
                    for (name, sub) in Self::nested(o) {
                        let _ = writeln!(out, "{pad}  {name}:");
                        self.fmt_expr(sub, ind + 2, out);
                    }
                }
            }
        }
    }
}

struct Compiler<D: Dom> {
    sels: Vec<D::Sel>,
    sel_src: Vec<String>,
    xpaths: Vec<XPathExpr>,
    seen: HashMap<String, usize>,
    shared_slots: usize,
    root_slots: usize,
    scope: Vec<String>,
    defs: indexmap::IndexMap<String, crate::ir::FunctionDef>,
    calls: usize,
    registry: crate::extensions::Registry,
    subs: Vec<CExpr>,
    html_subs: Vec<Arc<dyn crate::engine::Engine>>,
    foreign_specs: Vec<ForeignSpec>,
    pagers: Vec<PaginateSpec>,
    notes: Vec<String>,
    path: Vec<String>,
    backend_name: &'static str,
    sub_html_backend: Option<&'static str>,
}

fn has_subqueries_or_adaptive(e: &Expr) -> bool {
    match e {
        Expr::Program { schema, .. } => has_subqueries_or_adaptive(schema),
        Expr::Lit(_) => false,
        Expr::List(es) => es.iter().any(has_subqueries_or_adaptive),
        Expr::Object(m) => m.values().any(has_subqueries_or_adaptive),
        Expr::Pipe(ops) => ops.iter().any(|op| match op {
            Op::Follow { .. } | Op::Paginate { .. } | Op::Adaptive { .. } | Op::Repeated { .. } => true,
            Op::Map(b)
            | Op::FlatMap(b)
            | Op::Filter(b)
            | Op::MinBy { key: b, .. }
            | Op::MaxBy { key: b, .. }
            | Op::Add(b)
            | Op::Sub(b)
            | Op::Mul(b)
            | Op::Div(b)
            | Op::Pow(b)
            | Op::Rsub(b)
            | Op::Rdiv(b)
            | Op::Rpow(b)
            | Op::Unique { by: Some(b), .. }
            | Op::Default(b)
            | Op::Eq(b)
            | Op::Ne(b)
            | Op::Contains(b)
            | Op::StartsWith(b)
            | Op::EndsWith(b)
            | Op::And(b)
            | Op::Or(b) => has_subqueries_or_adaptive(b),
            Op::Call { args, .. } => args.iter().any(has_subqueries_or_adaptive),
            Op::Let { bindings, body } => bindings.values().any(has_subqueries_or_adaptive)
                || has_subqueries_or_adaptive(body),
            Op::ParseHtml(spec) => has_subqueries_or_adaptive(spec.schema()),
            Op::MapOpts { body, .. } => has_subqueries_or_adaptive(body),
            Op::ResolveUrl { base: Some(b), .. } => has_subqueries_or_adaptive(b),
            Op::Coalesce(es) => es.iter().any(has_subqueries_or_adaptive),
            Op::If { cond, then, otherwise } => {
                has_subqueries_or_adaptive(cond)
                    || has_subqueries_or_adaptive(then)
                    || has_subqueries_or_adaptive(otherwise)
            }
            _ => false,
        }),
    }
}

impl<D: Dom> Compiler<D> {
    fn err(&self, msg: impl Into<String>) -> Error {
        Error::Compile { path: fmt_path(&self.path), msg: msg.into() }
    }

    fn selector(&mut self, src: &str) -> Result<usize> {
        if let Some(&i) = self.seen.get(src) {
            return Ok(i);
        }
        if !D::SCOPE && src.to_ascii_lowercase().contains(":scope") {
            return Err(self.err(format!(
                "selector {src:?}: `:scope` is not supported by the `{}` engine (use the `lite` engine)",
                D::NAME
            )));
        }
        let s = D::compile_css(src).map_err(|m| self.err(format!("selector {src:?}: {m}")))?;
        self.sels.push(s);
        self.sel_src.push(src.to_string());
        let i = self.sels.len() - 1;
        self.seen.insert(src.to_string(), i);
        Ok(i)
    }

    fn xpath(&mut self, src: &str) -> Result<usize> {
        if !D::XPATH {
            return Err(self.err(format!("XPath is not supported by the `{}` engine (use scraper or lite)", D::NAME)));
        }
        let xp = xpath::parse(src).map_err(|m| self.err(format!("xpath {src:?}: {m}")))?;
        self.xpaths.push(xp);
        Ok(self.xpaths.len() - 1)
    }

    fn regex(&self, pattern: &str) -> Result<Regex> {
        Regex::new(pattern).map_err(|e| self.err(format!("invalid regex {pattern:?}: {e}")))
    }

    fn nested(&mut self, label: &str, e: &Expr) -> Result<CExpr> {
        self.path.push(label.to_string());
        let r = self.expr(e);
        self.path.pop();
        r
    }

    /// Mark only identical, pure prefixes. Tails (including errors and IO) stay lazy.
    fn share_reads<'a>(&mut self, fields: impl ExactSizeIterator<Item = &'a mut CExpr>) {
        if fields.len() < 2 {
            return;
        }
        let mut groups = indexmap::IndexMap::<usize, Vec<&mut [COp]>>::new();
        for field in fields {
            if let CExpr::Pipe(ops) = field {
                if let Some(COp::SelectFirst(sel, _)) = ops.first() {
                    groups.entry(*sel).or_default().push(ops);
                }
            }
        }
        for group in groups.values_mut().filter(|g| g.len() > 1) {
            let mut len = 1;
            // Text and attributes are independent of the field path. Only
            // continue through scalar transforms with identical arguments.
            while let Some(op) = group[0].get(len) {
                if !group[1..].iter().all(|ops| match (op, ops.get(len)) {
                    (COp::Text, Some(COp::Text)) => len == 1,
                    (COp::Attr(a), Some(COp::Attr(b))) => len == 1 && a == b,
                    (COp::Strip, Some(COp::Strip))
                    | (COp::Lower, Some(COp::Lower))
                    | (COp::Upper, Some(COp::Upper)) => len > 1,
                    (COp::Replace(a, b), Some(COp::Replace(x, y))) => len > 1 && a == x && b == y,
                    (COp::Regex(a, g), Some(COp::Regex(b, h))) => len > 1 && g == h && a.as_str() == b.as_str(),
                    _ => false,
                }) {
                    break;
                }
                len += 1;
            }
            for ops in group {
                if let COp::SelectFirst(_, slot) = &mut ops[0] {
                    *slot = Some((self.shared_slots, len));
                }
            }
            self.shared_slots += 1;
        }
    }

    fn child_engine(&self, input: &Expr, target: &str) -> Result<Box<dyn crate::engine::Engine>> {
        if self.defs.is_empty() {
            return crate::engine::compile_with_extensions(input, target, None, false, self.registry.clone());
        }
        let child = Expr::Program { defs: self.defs.clone(), schema: Box::new(input.clone()) };
        crate::engine::compile_with_extensions(&child, target, None, false, self.registry.clone())
    }

    fn expr(&mut self, e: &Expr) -> Result<CExpr> {
        Ok(match e {
            Expr::Program { defs, schema } => {
                if !self.defs.is_empty() || defs.is_empty() || defs.len() > 64 {
                    return Err(self.err("expected 1..64 non-nested function definitions"));
                }
                self.defs = defs.clone();
                let result = self.expr(schema);
                self.defs.clear();
                return result;
            }
            Expr::Lit(j) => CExpr::Lit(Value::from_json(j.clone())),
            Expr::List(es) => {
                let mut out = Vec::with_capacity(es.len());
                for (i, x) in es.iter().enumerate() {
                    self.path.push(format!("[{i}]"));
                    out.push(self.expr(x)?);
                    self.path.pop();
                }
                self.share_reads(out.iter_mut());
                CExpr::List(out)
            }
            Expr::Object(m) => {
                let mut out = Vec::with_capacity(m.len());
                for (k, x) in m {
                    self.path.push(k.clone());
                    out.push((k.clone(), self.expr(x)?));
                    self.path.pop();
                }
                self.share_reads(out.iter_mut().map(|(_, e)| e));
                CExpr::Object(out)
            }
            Expr::Pipe(ops) => {
                let mut out = Vec::with_capacity(ops.len());
                for (idx, op) in ops.iter().enumerate() {
                    if idx > 0 && matches!(op, Op::Call { .. }) {
                        return Err(self.err(format!("step {idx}: call must start a pipeline")));
                    }
                    // Follow and pagination resume in a new Eval after this frame is gone.
                    if !self.scope.is_empty() && matches!(op, Op::Follow { .. } | Op::Paginate { .. }) {
                        return Err(self.err("let cannot span follow or paginate; bind inside the child schema"));
                    }
                    let mut cop = self.op(op)?;
                    if let (Op::Adaptive { list: None, .. }, COp::Adaptive { multi, .. }) = (op, &mut cop) {
                        *multi = ops[idx + 1..].iter().any(|next_op| match next_op {
                            Op::Map(_)
                            | Op::MapOpts { .. }
                            | Op::FlatMap(_)
                            | Op::Filter(_)
                            | Op::Unique { .. }
                            | Op::Slice { .. }
                            | Op::MinBy { .. }
                            | Op::MaxBy { .. }
                            | Op::Len
                            | Op::Count
                            | Op::Last
                            | Op::One => true,
                            Op::At(k) => *k > 0,
                            _ => false,
                        });
                    }
                    out.push(cop);
                }
                let out = self.peephole(out);
                let mut out = self.fuse_follow_tail(out);
                // Cache only proven pure reads. A following arithmetic operand, index,
                // fallback or callback may depend on the current item.
                if matches!(out.first(), Some(COp::Root(_))) {
                    let len = 1 + out.iter().skip(1).take_while(|op| matches!(op,
                        COp::Select(_) | COp::SelectFirst(..) | COp::SelectExists(_) | COp::XPath(_)
                        | COp::One | COp::First | COp::Last | COp::At(_) | COp::Key(_)
                        | COp::Style { .. } | COp::Text | COp::TextOpts { .. } | COp::Attr(_)
                        | COp::HasAttr(_) | COp::Len | COp::Count | COp::Exists | COp::Strip
                        | COp::Int | COp::Float | COp::Abs | COp::Neg | COp::Regex(..)
                    )).count();
                    if len > 1 {
                        out[0] = COp::Root(Some((self.root_slots, len)));
                        self.root_slots += 1;
                    }
                }
                CExpr::Pipe(out)
            }
        })
    }

    fn op(&mut self, op: &Op) -> Result<COp> {
        let is_call = |s: &str, name: &str| {
            s.trim_start().strip_prefix(name).is_some_and(|rest| rest.trim_start().starts_with('('))
        };
        Ok(match op {
            Op::Css(s) => COp::Select(self.selector(s)?),
            Op::Var(name) => {
                let slot = self.scope.iter().rposition(|n| n == name)
                    .ok_or_else(|| self.err(format!("unbound variable {name:?}")))?;
                COp::Var(slot)
            }
            Op::Let { bindings, body } => {
                let base = self.scope.len();
                if bindings.is_empty() || base + bindings.len() > 64 {
                    return Err(self.err("let requires bindings and allows at most 64 active variables"));
                }
                let mut values = Vec::with_capacity(bindings.len());
                for (name, expr) in bindings {
                    if name.is_empty() || !name.chars().enumerate().all(|(i, c)| {
                        c == '_' || c.is_ascii_alphabetic() || (i != 0 && c.is_ascii_digit())
                    }) {
                        return Err(self.err(format!("invalid binding name {name:?}")));
                    }
                    values.push(self.nested(&format!("let.bindings.{name}"), expr)?);
                    self.scope.push(name.clone());
                }
                let body = self.nested("let.body", body)?;
                self.scope.truncate(base);
                COp::Let { bindings: values, body }
            }
            Op::Call { name, args } => {
                let args = args.iter().enumerate().map(|(i, a)| self.nested(&format!("call.args[{i}]"), a))
                    .collect::<Result<Vec<_>>>()?;
                if name.contains(':') {
                    if !crate::extensions::qualified(name) || !(1..=32).contains(&args.len()) {
                        return Err(self.err(format!("invalid extension name or argument count: {name}")));
                    }
                    let func = self.registry.as_ref().and_then(|r| r.resolve(name))
                        .ok_or_else(|| self.err(format!("unregistered extension {name}")))?;
                    return Ok(COp::External { name: name.clone(), func, args });
                }
                // Only proven document reads and literals may outlive a record.
                // In particular, index, lexical variables and callbacks are not invariant.
                let fixed = args.iter().map(|a| match a {
                    CExpr::Lit(_) => true,
                    CExpr::Pipe(ops) => matches!(ops.first(), Some(COp::Root(Some((_, n)))) if *n == ops.len()),
                    _ => false,
                }).collect::<Vec<_>>();
                let program = xpath::Program::compile(&self.defs, name, &fixed)
                    .map_err(|e| self.err(format!("call {name}: {e}")))?;
                if program.hoisted() > 0 {
                    self.notes.push(format!("hoisted {} invariant instructions in {name}", program.hoisted()));
                }
                let id = self.calls;
                self.calls += 1;
                COp::Call { program: Box::new(program), args, id }
            }
            Op::Calc(src) => {
                let formula = xpath::Formula::compile(src, &self.scope, true)
                    .map_err(|message| self.err(format!("calc: {message}")))?;
                COp::Formula(Box::new(formula))
            }
            Op::Xpath(s) if is_call(s, "rust:call") => {
                let algorithm = xpath::algorithm_name(s)
                    .and_then(|name| Algorithm::resolve(&name))
                    .map_err(|message| self.err(format!("rust:call: {message}")))?;
                COp::Algorithm(algorithm)
            }
            Op::Xpath(s) if is_call(s, "math:eval") => {
                let formula = xpath::Formula::compile(s, &self.scope, false).map_err(|message| self.err(format!("math:eval: {message}")))?;
                COp::Formula(Box::new(formula))
            }
            Op::Xpath(s) => COp::XPath(self.xpath(s)?),
            Op::Adaptive { css, key, threshold, list, mode, role, sample_rate } => {
                if !D::XPATH {
                    return Err(self.err(format!(
                        "adaptive matching needs an engine with node introspection (scraper or lite), not `{}`",
                        D::NAME
                    )));
                }
                COp::Adaptive {
                    sel: self.selector(css)?,
                    all: self.selector("*")?,
                    key: key.clone(),
                    threshold: threshold.unwrap_or(0.5),
                    multi: list.unwrap_or(false),
                    mode: mode.unwrap_or_default(),
                    role: role.clone(),
                    sample_rate: sample_rate.unwrap_or(10).max(1),
                }
            }
            Op::Repeated { min_items, similarity } => {
                if !D::XPATH {
                    return Err(self.err(format!(
                        "repeated discovery needs an engine with node introspection (scraper or lite), not `{}`",
                        D::NAME
                    )));
                }
                let mi = min_items.unwrap_or(3);
                if mi < 2 {
                    return Err(self.err("repeated: min_items must be >= 2"));
                }
                let sim = similarity.unwrap_or(0.85);
                if !(0.0..=1.0).contains(&sim) {
                    return Err(self.err("repeated: similarity must be between 0.0 and 1.0"));
                }
                COp::Repeated {
                    all: self.selector("*")?,
                    min_items: mi,
                    similarity: sim,
                }
            }
            Op::Parent => COp::Parent,
            Op::Children => COp::Children,
            Op::Root => COp::Root(None),
            Op::Key(k) => COp::Key(k.clone()),
            Op::At(i) => COp::At(*i),
            Op::Slice { start, stop } => COp::Slice { start: *start, stop: *stop },
            Op::First => COp::First,
            Op::Last => COp::Last,
            Op::One => COp::One,
            Op::Len => COp::Len,
            Op::Neg => COp::Neg,
            Op::Abs => COp::Abs,
            Op::Add(e) => COp::Arithmetic(Arithmetic::Add, self.nested("add", e)?),
            Op::Sub(e) => COp::Arithmetic(Arithmetic::Sub, self.nested("sub", e)?),
            Op::Mul(e) => COp::Arithmetic(Arithmetic::Mul, self.nested("mul", e)?),
            Op::Div(e) => COp::Arithmetic(Arithmetic::Div, self.nested("div", e)?),
            Op::Pow(e) => COp::Arithmetic(Arithmetic::Pow, self.nested("pow", e)?),
            Op::Rsub(e) => COp::Arithmetic(Arithmetic::Rsub, self.nested("rsub", e)?),
            Op::Rdiv(e) => COp::Arithmetic(Arithmetic::Rdiv, self.nested("rdiv", e)?),
            Op::Rpow(e) => COp::Arithmetic(Arithmetic::Rpow, self.nested("rpow", e)?),
            Op::MinBy { key, unique } | Op::MaxBy { key, unique } => {
                let max = matches!(op, Op::MaxBy { .. });
                COp::Extreme {
                    key: self.nested(if max { "max_by.key" } else { "min_by.key" }, key)?,
                    max,
                    unique: *unique,
                }
            }
            Op::Attr(a) => COp::Attr(a.clone()),
            Op::HasAttr(a) => COp::HasAttr(a.clone()),
            Op::TextOpts { sep, strip, without, br, deep } => {
                let without = match without {
                    Some(sel) => Some(self.selector(sel)?),
                    None => None,
                };
                COp::TextOpts { sep: sep.clone(), strip: *strip, without, br: br.clone(), deep: deep.unwrap_or(true) }
            }
            Op::OwnTexts => COp::OwnTexts,
            Op::Comments { deep } => COp::Comments { deep: deep.unwrap_or(true) },
            Op::Doctype => COp::Doctype,
            Op::Table { mode, strip, header_sep } => COp::Table {
                mode: match mode.as_deref() {
                    None | Some("records") => 0,
                    Some("grid") => 1,
                    Some("split") => 2,
                    Some(other) => {
                        return Err(self.err(format!("table: mode must be \"records\", \"grid\", or \"split\", got {other:?}")))
                    }
                },
                strip: strip.unwrap_or(true),
                header_sep: header_sep.clone().unwrap_or_else(|| " / ".to_string()),
            },
            Op::Distill { keep, max_text, max_chars } => COp::Distill {
                keep: keep.unwrap_or(2),
                max_text: max_text.unwrap_or(80),
                max_chars: max_chars.unwrap_or(20_000),
            },
            Op::Markdown { without } => {
                let without = match without {
                    Some(sel) => Some(self.selector(sel)?),
                    None => None,
                };
                COp::Markdown { without }
            }
            Op::NonEmpty => COp::NonEmpty,
            Op::ParseJson => COp::ParseJson,
            Op::ParseHtml(spec) => {
                let sub = spec.schema();
                if has_subqueries_or_adaptive(sub) {
                    return Err(self.err("parse_html: sub-schema cannot contain follow, paginate, or adaptive"));
                }
                let fragment = spec.fragment().map(str::trim).filter(|s| !s.is_empty()).map(str::to_string);
                let target = match self.sub_html_backend {
                    Some(b) => b,
                    None if fragment.is_some() => "html",
                    None => "auto",
                };
                let eng = self.child_engine(sub, target)
                    .map_err(|e| self.err(format!("parse_html: {e}")))?;
                self.html_subs.push(Arc::from(eng));
                COp::ParseHtml {
                    eng: self.html_subs.len() - 1,
                    fragment,
                }
            }
            Op::LinkHeader { rel } => COp::LinkHeader(rel.clone()),
            Op::Visibility { mode } => {
                if !D::XPATH {
                    return Err(self.err(format!("visibility requires a DOM engine, not `{}`", D::NAME)));
                }
                let m = mode.as_deref().unwrap_or("static").to_ascii_lowercase();
                if m != "static" && m != "browser" {
                    return Err(self.err(format!("visibility: unknown mode {m:?} (use 'static' or 'browser')")));
                }
                COp::Visibility {
                    mode: m,
                    style_sel: self.selector("style")?,
                    link_sel: self.selector("link")?,
                    script_sel: self.selector("script")?,
                }
            }
            Op::Visible { mode, include_unknown } => {
                if !D::XPATH {
                    return Err(self.err(format!("visible requires a DOM engine, not `{}`", D::NAME)));
                }
                let m = mode.as_deref().unwrap_or("static").to_ascii_lowercase();
                if m != "static" && m != "browser" {
                    return Err(self.err(format!("visible: unknown mode {m:?} (use 'static' or 'browser')")));
                }
                COp::Visible {
                    mode: m,
                    include_unknown: include_unknown.unwrap_or(false),
                    style_sel: self.selector("style")?,
                    link_sel: self.selector("link")?,
                    script_sel: self.selector("script")?,
                }
            }
            Op::Style { name } => {
                if !D::XPATH {
                    return Err(self.err(format!("style requires a DOM engine, not `{}`", D::NAME)));
                }
                if let Some(n) = name {
                    if n.trim().is_empty() {
                        return Err(self.err("style: property name must not be empty"));
                    }
                }
                COp::Style {
                    name: name.clone(),
                    style_sel: self.selector("style")?,
                }
            }
            Op::JsCall { name, arg, strict } => COp::JsCall {
                name: name.clone(),
                arg: *arg,
                strict: strict.unwrap_or(false),
            },
            Op::JsString { var, max_bytes } => COp::JsString {
                var: var.clone(),
                max_bytes: crate::transforms::clamp_max_bytes(*max_bytes).map_err(|m| self.err(m))?,
            },
            Op::Base64Decode { encoding, urlsafe, padding, max_bytes, on_error } => {
                let u = urlsafe.unwrap_or(false);
                let strict_padding = match padding.as_deref() {
                    None => !u,
                    Some("strict") => true,
                    Some("optional") => false,
                    Some(other) => return Err(self.err(format!("base64_decode: invalid padding {other:?}"))),
                };
                let null_on_error = match on_error.as_deref() {
                    None | Some("raise") => false,
                    Some("null") => true,
                    Some(other) => return Err(self.err(format!("base64_decode: invalid on_error {other:?}"))),
                };
                COp::Base64Decode {
                    encoding: encoding.clone().unwrap_or_else(|| "utf-8".to_string()),
                    urlsafe: u,
                    strict_padding,
                    max_bytes: crate::transforms::clamp_max_bytes(*max_bytes).map_err(|m| self.err(m))?,
                    null_on_error,
                }
            }
            Op::ParseDataUri { encoding, verify_format, max_bytes } => COp::ParseDataUri {
                encoding: encoding.clone(),
                verify_format: verify_format.unwrap_or(false),
                max_bytes: crate::transforms::clamp_max_bytes(*max_bytes).map_err(|m| self.err(m))?,
            },
            Op::UrlDecode { mode, encoding, max_bytes } => {
                let form_mode = match mode.as_deref().unwrap_or("url") {
                    "url" => false,
                    "form" => true,
                    other => return Err(self.err(format!("url_decode: unknown mode {other:?} (use 'url' or 'form')"))),
                };
                COp::UrlDecode {
                    form_mode,
                    encoding: encoding.clone().unwrap_or_else(|| "utf-8".to_string()),
                    max_bytes: crate::transforms::clamp_max_bytes(*max_bytes).map_err(|m| self.err(m))?,
                }
            }
            Op::HexDecode { encoding, max_bytes } => COp::HexDecode {
                encoding: encoding.clone().unwrap_or_else(|| "utf-8".to_string()),
                max_bytes: crate::transforms::clamp_max_bytes(*max_bytes).map_err(|m| self.err(m))?,
            },
            Op::DecodeJwtUnverified { max_bytes } => COp::DecodeJwtUnverified {
                max_bytes: crate::transforms::clamp_max_bytes(*max_bytes).map_err(|m| self.err(m))?,
            },
            Op::Text => COp::Text,
            Op::Html => COp::Html,
            Op::InnerHtml => COp::InnerHtml,
            Op::Meta(k) => COp::Meta(k.clone()),
            Op::Index => COp::Index,
            Op::Count => COp::Count,
            Op::Exists => COp::Exists,
            Op::Map(e) => COp::Map(self.nested("map", e)?),
            Op::FlatMap(e) => COp::FlatMap(self.nested("flat_map", e)?),
            Op::MapOpts { body, on_error } => COp::MapSafe(self.nested("map", body)?, *on_error),
            Op::ResolveUrl { base, schemes } => COp::ResolveUrl {
                base: match base {
                    Some(b) => Some(self.nested("url.base", b)?),
                    None => None,
                },
                schemes: schemes.clone(),
            },
            Op::JsJson { var } => COp::JsJson(var.clone()),
            Op::Sections { header, items } => {
                let header = self.selector(header)?;
                let items = match items {
                    Some(s) => Some(self.selector(s)?),
                    None => None,
                };
                COp::Sections { header, items }
            }
            Op::GroupBy { header, items } => {
                let header = self.selector(header)?;
                let items = match items {
                    Some(s) => Some(self.selector(s)?),
                    None => None,
                };
                COp::GroupBy { header, items }
            }
            Op::JsonLd { schema_type, resolve_refs } => {
                COp::JsonLd { sel: self.selector("script[type]")?, schema_type: schema_type.clone(), resolve_refs: resolve_refs.unwrap_or(false) }
            }
            Op::Microdata { schema_type } => {
                if !D::XPATH {
                    return Err(self.err(format!("microdata needs a DOM engine, not `{}`", D::NAME)));
                }
                COp::Microdata { sel: self.selector("[itemscope]")?, schema_type: schema_type.clone() }
            }
            Op::NextFlight { key } => {
                let sel = if D::XPATH { Some(self.selector("script")?) } else { None };
                COp::NextFlight { sel, key: key.clone() }
            }
            Op::MainContent => {
                if !D::XPATH {
                    return Err(self.err(format!("main_content needs a DOM engine, not `{}`", D::NAME)));
                }
                COp::MainContent
            }
            Op::MetaTags { prefixes, values } => COp::MetaTags {
                sel: self.selector("meta[content]")?,
                prefixes: prefixes.iter().map(|p| p.to_ascii_lowercase()).collect(),
                mode: match values.as_deref() {
                    None | Some("auto") => 0,
                    Some("first") => 1,
                    Some("list") => 2,
                    Some(other) => return Err(self.err(format!("meta_tags: values must be \"auto\", \"first\" or \"list\", got {other:?}"))),
                },
            },
            Op::Filter(e) => COp::Filter(self.nested("filter", e)?),
            Op::Unique { by, keep } => {
                let keep_last = match keep.as_deref() {
                    None | Some("first") => false,
                    Some("last") => true,
                    Some(other) => {
                        return Err(self.err(format!("unique: keep must be \"first\" or \"last\", got {other:?}")))
                    }
                };
                let by = match by {
                    Some(e) => Some(self.nested("unique.by", e)?),
                    None => None,
                };
                COp::Unique { by, keep_last }
            }
            Op::Default(e) => COp::Default(self.nested("default", e)?),
            Op::Required => COp::Required,
            Op::Coalesce(es) => {
                let mut v = Vec::with_capacity(es.len());
                for (i, e) in es.iter().enumerate() {
                    v.push(self.nested(&format!("coalesce[{i}]"), e)?);
                }
                self.share_reads(v.iter_mut());
                COp::Coalesce(v)
            }
            Op::Strip => COp::Strip,
            Op::Lower => COp::Lower,
            Op::Upper => COp::Upper,
            Op::Replace { from, to } => COp::Replace(from.clone(), to.clone()),
            Op::Split(s) => COp::Split(s.clone()),
            Op::Join(s) => COp::Join(s.clone()),
            Op::Regex { pattern, group } => COp::Regex(self.regex(pattern)?, *group),
            Op::RegexAll { pattern, group } => COp::RegexAll(self.regex(pattern)?, *group),
            Op::Int => COp::Int,
            Op::Float => COp::Float,
            Op::Bool => COp::Bool,
            Op::ParseSrcset { pick, min_width, min_density } => {
                if let Some(p) = pick.as_deref() {
                    if p != "max" && p != "min" {
                        return Err(self.err(format!("parse_srcset: pick must be \"max\" or \"min\", got {p:?}")));
                    }
                }
                COp::ParseSrcset { pick: pick.clone(), min_width: *min_width, min_density: *min_density }
            }
            Op::Price { decimal, currency } => {
                if let Some(d) = decimal.as_deref() {
                    if d != "." && d != "," {
                        return Err(self.err(format!("price: decimal must be \".\" or \",\", got {d:?}")));
                    }
                }
                COp::Price { decimal: decimal.clone(), currency: currency.clone() }
            }
            Op::Eq(e) => COp::Eq(self.nested("eq", e)?),
            Op::Ne(e) => COp::Ne(self.nested("ne", e)?),
            Op::Contains(e) => COp::Contains(self.nested("contains", e)?),
            Op::StartsWith(e) => COp::StartsWith(self.nested("starts_with", e)?),
            Op::EndsWith(e) => COp::EndsWith(self.nested("ends_with", e)?),
            Op::Not => COp::Not,
            Op::And(e) => COp::And(self.nested("and", e)?),
            Op::Or(e) => COp::Or(self.nested("or", e)?),
            Op::If { cond, then, otherwise } => {
                COp::If(self.nested("if.cond", cond)?, self.nested("if.then", then)?, self.nested("if.otherwise", otherwise)?)
            }
            Op::Follow { request, meta, schema, format, on_error } => {
                if let Some(fmt) = format.as_deref() {
                    if fmt != "html" && fmt != "json" && fmt != "xml" {
                        return Err(self.err(format!("follow: format must be \"html\", \"json\", or \"xml\", got {fmt:?}")));
                    }
                }
                let fetch_on_error = match on_error.as_deref() {
                    None | Some("raise") => FetchOnError::Raise,
                    Some("null") => FetchOnError::Null,
                    Some(other) => {
                        return Err(self.err(format!("follow: on_error must be \"raise\" or \"null\", got {other:?}")))
                    }
                };
                let request = self.nested("follow.request", request)?;
                let meta = match meta {
                    Some(m) => self.nested("follow.meta", m)?,
                    None => CExpr::Lit(Value::Null),
                };
                let switches = match (self.backend_name, format.as_deref()) {
                    (name, Some("html")) if name == "json" || name == "xml" => Some("auto"),
                    (name, Some("json")) if name != "json" => Some("json"),
                    (name, Some("xml")) if name != "xml" => Some("xml"),
                    _ => None,
                };
                if let Some(target) = switches {
                    let eng = self.child_engine(schema, target)
                        .map_err(|e| self.err(format!("follow(format={target}): {e}")))?;
                    self.foreign_specs.push(ForeignSpec {
                        engine: Arc::from(eng),
                        post: Vec::new(),
                    });
                    COp::FollowForeign {
                        request,
                        meta,
                        foreign: self.foreign_specs.len() - 1,
                        on_null: Vec::new(),
                        on_error: fetch_on_error,
                    }
                } else {
                    let schema = self.nested("follow.schema", schema)?;
                    self.subs.push(schema);
                    COp::Follow {
                        request,
                        meta,
                        sub: self.subs.len() - 1,
                        on_null: Vec::new(),
                        on_error: fetch_on_error,
                    }
                }
            }
            Op::Paginate { items, next, meta, max_pages, max_items, unique_by, keep, on_error } => {
                if *max_pages == Some(0) {
                    return Err(self.err("paginate: `max_pages` must be >= 1"));
                }
                if *max_items == Some(0) {
                    return Err(self.err("paginate: `max_items` must be >= 1"));
                }
                let keep_last = match keep.as_deref() {
                    None | Some("first") => false,
                    Some("last") => true,
                    Some(other) => {
                        return Err(self.err(format!("paginate: keep must be \"first\" or \"last\", got {other:?}")))
                    }
                };
                let fetch_on_error = match on_error.as_deref() {
                    None | Some("raise") => FetchOnError::Raise,
                    Some("stop") => FetchOnError::Stop,
                    Some("null") => FetchOnError::Null,
                    Some(other) => {
                        return Err(self.err(format!(
                            "paginate: on_error must be \"raise\", \"stop\", or \"null\", got {other:?}"
                        )))
                    }
                };
                let items = self.nested("paginate.items", items)?;
                let next = self.nested("paginate.next", next)?;
                let meta = match meta {
                    Some(m) => self.nested("paginate.meta", m)?,
                    None => CExpr::Lit(Value::Null),
                };
                let unique_by = match unique_by {
                    Some(u) => Some(self.nested("paginate.unique_by", u)?),
                    None => None,
                };
                self.pagers.push(PaginateSpec {
                    items,
                    next,
                    meta,
                    max_pages: *max_pages,
                    max_items: *max_items,
                    unique_by,
                    keep_last,
                    post: Vec::new(),
                    on_error: fetch_on_error,
                });
                COp::Paginate { pager: self.pagers.len() - 1 }
            }
        })
    }

    /// `follow(...).strip().lower()` / `paginate(...).count()`: the operations behind `follow` or `paginate` apply to
    /// the final result once fetching finishes, so they are moved into the sub-schema or `PaginateSpec::post`.
    fn fuse_follow_tail(&mut self, mut ops: Vec<COp>) -> Vec<COp> {
        // right to left: in `follow(A).follow(B).strip()` the `strip` moves into B's sub-schema first, then
        // the (already fused) second follow moves into A's, where it is evaluated against the page A fetched
        let mut upto = ops.len();
        while let Some(k) = ops[..upto].iter().rposition(|o| {
            matches!(o, COp::Follow { .. } | COp::FollowForeign { .. } | COp::Paginate { .. })
        }) {
            upto = k;
            if k + 1 == ops.len() {
                continue;
            }
            let tail: Vec<COp> = ops.split_off(k + 1);
            match ops.last_mut() {
                Some(COp::Paginate { pager }) => {
                    let pager = *pager;
                    self.pagers[pager].post.extend(tail);
                    self.notes.push("paginate|ops -> ops moved into paginate post-ops".into());
                }
                Some(COp::FollowForeign { foreign, on_null, .. }) => {
                    let foreign = *foreign;
                    let mut nulls: Vec<COp> = Vec::new();
                    for o in &tail {
                        match o {
                            COp::Follow { on_null: inner, .. }
                            | COp::FollowForeign { on_null: inner, .. } => nulls.extend(inner.iter().cloned()),
                            other => nulls.push(other.clone()),
                        }
                    }
                    *on_null = nulls;
                    self.foreign_specs[foreign].post.extend(tail);
                    self.notes.push("follow(foreign)|ops -> ops moved into foreign post-ops".into());
                }
                Some(COp::Follow { sub, on_null, .. }) => {
                    let sub = *sub;
                    // when no request is made the chain stops: later follows are skipped, but what follows
                    // *them* (their own `on_null`) still applies to null
                    let mut nulls: Vec<COp> = Vec::new();
                    for o in &tail {
                        match o {
                            COp::Follow { on_null: inner, .. }
                            | COp::FollowForeign { on_null: inner, .. } => nulls.extend(inner.iter().cloned()),
                            other => nulls.push(other.clone()),
                        }
                    }
                    *on_null = nulls;
                    let pag_target = match &self.subs[sub] {
                        CExpr::Pipe(inner_ops) => match inner_ops.last() {
                            Some(COp::Paginate { pager }) => Some(*pager),
                            _ => None,
                        },
                        _ => None,
                    };
                    if let Some(pager) = pag_target {
                        self.pagers[pager].post.extend(tail);
                        self.notes.push("follow(paginate)|ops -> ops moved into paginate post-ops".into());
                    } else {
                        let inner = std::mem::replace(&mut self.subs[sub], CExpr::Lit(Value::Null));
                        let mut pipe = vec![COp::Run(inner)];
                        pipe.extend(tail);
                        self.subs[sub] = CExpr::Pipe(pipe);
                        self.notes.push("follow|ops -> ops moved into the sub-schema".into());
                    }
                }
                _ => {}
            }
        }
        ops
    }

    /// Local rewrites. `select|first` stops at the first match instead of collecting everything.
    fn peephole(&mut self, ops: Vec<COp>) -> Vec<COp> {
        let mut out: Vec<COp> = Vec::with_capacity(ops.len());
        for op in ops {
            // `group_by(...) | map(body)` is one operation
            if let Some(last) = out.last_mut() {
                if let COp::GroupBy { header, items } = *last {
                    let (body, mode) = match op {
                        COp::Map(body) => (body, OnError::Raise),
                        COp::MapSafe(body, mode) => (body, mode),
                        other => {
                            out.push(other);
                            continue;
                        }
                    };
                    *last = COp::GroupMap { header, items, body, mode };
                    continue;
                }
            }
            // `adaptive | map`: a relocation has to bring back the whole list of records, not a single element
            if matches!(op, COp::Map(_) | COp::MapSafe(..)) {
                if let Some(COp::Adaptive { multi, .. }) = out.last_mut() {
                    *multi = true;
                }
            }
            // `css(..) | text | parse_json/js_json`: both read the text of a node themselves, and on the node they can
            // be served from the per-run cache without copying the text (`Eval::json_source`)
            if matches!(op, COp::ParseJson | COp::JsJson(_))
                && out.len() >= 2
                && matches!(out[out.len() - 1], COp::Text)
                && matches!(out[out.len() - 2], COp::SelectFirst(..))
            {
                out.pop();
                self.notes.push("select_first|text|parse_json -> select_first|parse_json (the node is parsed directly)".into());
            }
            // `parse_json()["a"]["b"][0]` -> one `json_path`: no deep copy of the parsed document per step
            let seg = match &op {
                COp::Key(k) => Some(JsonSeg::Key(k.clone())),
                COp::At(i) => Some(JsonSeg::At(*i)),
                _ => None,
            };
            if let Some(seg) = seg {
                if matches!(out.last(), Some(COp::ParseJson)) {
                    out.pop();
                    out.push(COp::JsonPath(vec![seg]));
                    self.notes.push("parse_json|key/at -> json_path (navigate by reference)".into());
                    continue;
                }
                if let Some(COp::JsonPath(segs)) = out.last_mut() {
                    segs.push(seg);
                    continue;
                }
            }
            // `text`, `attr`, `has_attr`, `html`, ... only ever look at the FIRST node, so a selector in front of
            // them can stop at the first match instead of collecting (and discarding) every matching node.
            // NOTE: `SelectFirst | First` is NOT redundant: `first` on a node means "first child".
            let action = match (out.last(), &op) {
                (Some(COp::Select(i)), COp::First | COp::At(0)) => Some((0u8, *i)),
                (Some(COp::Select(i) | COp::SelectFirst(i, _)), COp::Exists) => Some((1u8, *i)),
                (Some(COp::Strip), COp::Strip) => Some((2u8, 0)),
                (
                    Some(COp::Select(i)),
                    COp::Text
                    | COp::TextOpts { .. }
                    | COp::OwnTexts
                    | COp::Comments { .. }
                    | COp::Table { .. }
                    | COp::MainContent
                    | COp::Markdown { .. }
                    | COp::Distill { .. }
                    | COp::Attr(_)
                    | COp::HasAttr(_)
                    | COp::Html
                    | COp::InnerHtml
                    | COp::Style { .. },
                ) => Some((3u8, *i)),
                _ => None,
            };
            match action {
                Some((0, i)) => {
                    out.pop();
                    out.push(COp::SelectFirst(i, None));
                    self.notes.push("select|first -> select_first (early exit)".into());
                }
                Some((1, i)) => {
                    out.pop();
                    out.push(COp::SelectExists(i));
                    self.notes.push("select|exists -> select_exists (early exit, no allocation)".into());
                }
                Some((2, _)) => self.notes.push("strip|strip -> strip".into()),
                Some((_, i)) => {
                    out.pop();
                    out.push(COp::SelectFirst(i, None));
                    out.push(op);
                    self.notes.push("select|text/attr/html -> select_first|... (early exit)".into());
                }
                None => out.push(op),
            }
        }
        out
    }
}
