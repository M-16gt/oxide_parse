//! `stream` engine (Frostwork-style): **no DOM**. The schema is analysed at compile time; if every field is a
//! "capture" (first match text/attr, exists, count, or a list of records built from such captures) the document
//! is processed in one forward pass over the shared tokenizer, with all selectors matched against the
//! stack of open elements. Memory is O(depth + result), not O(document).
//!
//! Whatever cannot be streamed (xpath, parent/root, filter, nested objects, follow, ...) is reported by
//! [`StreamPlan::compile`] with a reason; the `auto` engine then falls back to a DOM engine.
//!
//! Semantics are identical to the DOM engines for streamable schemas (same tokenizer, same tree rules),
//! which the test-suite checks by running both and comparing.
use crate::dom::Dom;
use crate::engine::Engine;
use crate::engines::lite;
use crate::error::{Error, ErrorInfo, Result};
use crate::exec::{JsonCache, Session};
use crate::ir::{Expr, OnError};
use crate::markup::css::{ElemView, Selector};
use crate::markup::events::{Event, Events};
use crate::markup::tag::TagId;
use crate::markup::{entities, tokenizer};
use crate::plan::{CExpr, COp, Plan};
use crate::value::Value;
use indexmap::IndexMap;
use std::borrow::Cow;
use std::collections::HashMap;
use std::hash::{Hash, Hasher};

// ---------------------------------------------------------------------------------------------
// the streamable subset: analysis
// ---------------------------------------------------------------------------------------------

#[derive(Debug, Clone, Copy)]
enum Source {
    /// the item element itself (only inside records)
    Own,
    /// descendants matching selector `#i`
    Sel(usize),
}

/// Options for collecting text from an element.
#[derive(Debug, Clone)]
struct TextSpec {
    sep: String,
    strip: bool,
    br: Option<String>,
    deep: bool,
    /// selector of the subtrees to leave out (`text(without=".ad, script")`): the collector skips their text
    without: Option<usize>,
}

fn text_spec(
    sep: &str,
    strip: bool,
    without: &Option<usize>,
    br: &Option<String>,
    deep: bool,
    sels: &[Selector],
) -> std::result::Result<TextSpec, String> {
    if let Some(w) = without {
        check_sel(sels, *w)?;
    }
    Ok(TextSpec { sep: sep.to_string(), strip, br: br.clone(), deep, without: *without })
}

#[derive(Debug, Clone)]
enum Take {
    TextOpts(TextSpec),
    OwnTexts,
    Comments(bool),
    Text,
    Attr(String),
    HasAttr(String),
    Exists,
    Count,
}

#[derive(Debug, Clone)]
struct Cap {
    src: Source,
    take: Take,
}

#[derive(Debug, Clone)]
enum FieldKind {
    Lit(Value),
    Index,
    Doctype,
    /// a pipeline that starts from `meta` (or a literal) and needs no document at all
    Pure,
    Cap(Cap),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum FastTail {
    None,
    Strip,
    Int,
    StripInt,
    Float,
    StripFloat,
    Lower,
    Upper,
    Bool,
    Generic,
}

fn classify_tail(ops: &[COp]) -> FastTail {
    match ops {
        [] => FastTail::None,
        [COp::Strip] => FastTail::Strip,
        [COp::Int] => FastTail::Int,
        [COp::Strip, COp::Int] => FastTail::StripInt,
        [COp::Float] => FastTail::Float,
        [COp::Strip, COp::Float] => FastTail::StripFloat,
        [COp::Lower] => FastTail::Lower,
        [COp::Upper] => FastTail::Upper,
        [COp::Bool] => FastTail::Bool,
        _ => FastTail::Generic,
    }
}

#[derive(Debug, Clone)]
struct Field {
    name: String,
    kind: FieldKind,
    /// value-only operations applied after the capture (`strip`, `float`, `default`, ...)
    tail: Vec<COp>,
    fast_tail: FastTail,
}

enum ListBody {
    Record(Vec<Field>),
    Single(Field),
}

enum Top {
    Field(Field),
    /// `T.meta_tags(...)` over the whole document (+ a value-only tail such as `["og:title"]`). Read from the `<head>`:
    /// the document is not read past the opening `<body>`.
    Meta { name: String, prefixes: Vec<String>, mode: u8, tail: Vec<COp> },
    /// Document-level `T.comments(...)` across the whole document.
    DocComments { name: String, deep: bool, tail: Vec<COp> },
    /// `mode`: what a failing record does (`map(..., on_error=...)`), same semantics as in the DOM engines
    List {
        name: String,
        item: usize,
        body: ListBody,
        tail: Vec<COp>,
        mode: OnError,
        has_sel_fields: bool,
        sel_fields: Vec<(usize, usize)>,
        own_fields: Vec<usize>,
        init_rem_fields: usize,
    },
}

struct Program {
    tops: Vec<Top>,
    /// distinct selector indices that must be evaluated on every element
    #[allow(dead_code)]
    used: Vec<usize>,
    /// every top-level field is a single capture that finishes by itself (no list, no `count`):
    /// the document does not have to be read to the end once they are all done
    stoppable: bool,
    /// some top is `meta_tags`: its `<meta>`s live in the head, so an early exit waits for `<body>`
    has_meta: bool,
    /// some field calls `url()` without an explicit base: `<base href>` matters, so the head must be read first
    needs_base: bool,
    /// some selector uses `:first-of-type` or `:nth-of-type`: track sibling type counts
    needs_type_index: bool,
    /// some selector uses `:disabled` / `:enabled`: track `<legend>` siblings
    needs_legend: bool,
    /// some field/top extracts HTML comments
    needs_comments: bool,
    /// some field reads `T.doctype()`
    needs_doctype: bool,
    /// number of captures that must finish before an early exit is possible
    singles: usize,
    top_tag_mask: u64,
    top_any_tag: bool,
    top_all_require_attrs: bool,
    list_tag_mask: u64,
    list_any_tag: bool,
    list_all_require_attrs: bool,
    open_rec_tag_mask: u64,
    open_rec_any_tag: bool,
    open_rec_all_require_attrs: bool,
    has_collector_open_hooks: bool,
}

/// Operations that treat a *node* exactly like its text. After `select_first` the capture may stream the text and
/// run these on it. (`count`, `first`, `exists`, `not`, `key`, ... mean something else on a node: not allowed.)
fn text_like_op(op: &COp) -> bool {
    matches!(
        op,
        COp::Strip
            | COp::Lower
            | COp::Upper
            | COp::Replace(..)
            | COp::Split(_)
            | COp::Regex(..)
            | COp::RegexAll(..)
            | COp::Int
            | COp::Float
            | COp::Bool
            | COp::ParseSrcset { .. }
            | COp::Price { .. }
            | COp::ParseJson
            | COp::JsonPath(_)
            | COp::JsJson(_)
            | COp::NextFlight { .. }
            | COp::ParseHtml { .. }
            | COp::LinkHeader(_)
            | COp::JsCall { .. }
            | COp::JsString { .. }
            | COp::Base64Decode { .. }
            | COp::ParseDataUri { .. }
            | COp::UrlDecode { .. }
            | COp::HexDecode { .. }
            | COp::DecodeJwtUnverified { .. }
            | COp::Eq(_)
            | COp::Ne(_)
            | COp::Contains(_)
            | COp::StartsWith(_)
            | COp::EndsWith(_)
            | COp::Default(_)
    )
}

fn is_value_expr(e: &CExpr) -> bool {
    match e {
        CExpr::Lit(_) => true,
        CExpr::List(es) => es.iter().all(is_value_expr),
        CExpr::Object(fs) => fs.iter().all(|(_, v)| is_value_expr(v)),
        CExpr::Pipe(ops) => ops.iter().all(is_value_op),
    }
}

/// Operations that need no document node: they can run on a captured value (with `NoDom`),
/// including `map` / `filter` / `if` / ... whose nested expressions are value-only too.
fn is_value_op(op: &COp) -> bool {
    match op {
        COp::Call { args, .. } | COp::External { args, .. } => args.iter().all(is_value_expr),
        COp::Let { bindings, body } => bindings.iter().all(is_value_expr) && is_value_expr(body),
        COp::Var(_)
        | COp::Formula(_)
        | COp::Algorithm(_)
        | COp::Strip
        | COp::Lower
        | COp::Upper
        | COp::Replace(..)
        | COp::Split(_)
        | COp::Join(_)
        | COp::Regex(..)
        | COp::RegexAll(..)
        | COp::Int
        | COp::Float
        | COp::Bool
        | COp::ParseSrcset { .. }
        | COp::Price { .. }
        | COp::Required
        | COp::Not
        | COp::Count
        | COp::First
        | COp::Last
        | COp::One
        | COp::Len
        | COp::Neg
        | COp::Abs
        | COp::At(_)
        | COp::Slice { .. }
        | COp::Key(_)
        | COp::NonEmpty
        | COp::ParseJson
        | COp::JsonPath(_)
        | COp::Index
        | COp::Meta(_)
        | COp::JsJson(_)
        | COp::NextFlight { .. }
        | COp::ParseHtml { .. }
        | COp::LinkHeader(_)
        | COp::JsCall { .. }
        | COp::JsString { .. }
        | COp::Base64Decode { .. }
        | COp::ParseDataUri { .. }
        | COp::UrlDecode { .. }
        | COp::HexDecode { .. }
        | COp::DecodeJwtUnverified { .. }
        | COp::ResolveUrl { base: None, .. }
        | COp::Exists => true,
        COp::ResolveUrl { base: Some(e), .. } => is_value_expr(e),
        COp::Map(e)
        | COp::FlatMap(e)
        | COp::Filter(e)
        | COp::Extreme { key: e, .. }
        | COp::Arithmetic(_, e)
        | COp::Unique { by: Some(e), .. }
        | COp::Default(e)
        | COp::Eq(e)
        | COp::Ne(e)
        | COp::Contains(e)
        | COp::StartsWith(e)
        | COp::EndsWith(e)
        | COp::And(e)
        | COp::Or(e) => is_value_expr(e),
        COp::If(c, t, o) => is_value_expr(c) && is_value_expr(t) && is_value_expr(o),
        COp::Coalesce(es) => es.iter().all(is_value_expr),
        COp::Unique { by: None, .. } => true,
        _ => false,
    }
}

fn check_sel(sels: &[Selector], i: usize) -> std::result::Result<(), String> {
    match sels[i].stream_unsupported() {
        Some(why) => Err(format!("selector {:?} uses {why}", sels[i].source())),
        None => Ok(()),
    }
}

fn check_tail(name: &str, rest: &[COp]) -> std::result::Result<(), String> {
    // run_tail has the captured value, but no enclosing DOM node. Nested
    // collection operations and let bindings establish their own contexts.
    if crate::exec::ops_use_ctx(rest) {
        Err(format!("field `{name}`: expression after capture reads the outer DOM context"))
    } else if rest.iter().all(is_value_op) {
        Ok(())
    } else {
        Err(format!("field `{name}`: an operation after the capture needs the DOM"))
    }
}

fn analyze_field(name: &str, e: &CExpr, in_item: bool, sels: &[Selector]) -> std::result::Result<Field, String> {
    let ops = match e {
        CExpr::Lit(v) => {
            return Ok(Field {
                name: name.to_string(),
                kind: FieldKind::Lit(v.clone()),
                tail: Vec::new(),
                fast_tail: FastTail::None,
            });
        }
        CExpr::Pipe(ops) => ops,
        _ => return Err(format!("field `{name}`: nested objects/lists need the DOM")),
    };
    // A call over one capture and literal parameters needs no DOM.
    // Replace the first operand with the value bound by the tail's Let.
    if let [first @ (COp::Call { .. } | COp::External { .. }), rest @ ..] = ops.as_slice() {
        let mut call = first.clone();
        if let COp::Call { args, .. } | COp::External { args, .. } = &mut call {
            if let [input, constants @ ..] = args.as_mut_slice() {
                if constants.iter().all(|arg| matches!(arg, CExpr::Lit(_))) {
                    let mut field = analyze_field(name, input, in_item, sels)?;
                    check_tail(name, rest)?;
                    *input = CExpr::Pipe(Vec::new());
                    field.tail.push(COp::Let { bindings: Vec::new(), body: CExpr::Pipe(vec![call]) });
                    field.tail.extend_from_slice(rest);
                    field.fast_tail = FastTail::Generic;
                    return Ok(field);
                }
            }
        }
    }
    if matches!(ops.first(), Some(COp::Meta(_))) {
        check_tail(name, ops)?;
        return Ok(Field {
            name: name.to_string(),
            kind: FieldKind::Pure,
            tail: ops.to_vec(),
            fast_tail: FastTail::Generic,
        });
    }
    let (kind, rest): (FieldKind, &[COp]) = match ops.first() {
        Some(COp::Index) if in_item => (FieldKind::Index, &ops[1..]),
        Some(COp::Doctype) => (FieldKind::Doctype, &ops[1..]),
        Some(COp::Select(i)) | Some(COp::SelectFirst(i, _)) => {
            let first_only = matches!(ops[0], COp::SelectFirst(..));
            check_sel(sels, *i)?;
            let cap = |take: Take| FieldKind::Cap(Cap { src: Source::Sel(*i), take });
            match ops.get(1) {
                Some(COp::Text) => (cap(Take::Text), &ops[2..]),
                Some(COp::OwnTexts) => (cap(Take::OwnTexts), &ops[2..]),
                Some(COp::Comments { deep }) => (cap(Take::Comments(*deep)), &ops[2..]),
                Some(COp::TextOpts { sep, strip, without, br, deep }) => {
                    (cap(Take::TextOpts(text_spec(sep, *strip, without, br, *deep, sels)?)), &ops[2..])
                }
                Some(COp::Attr(a)) => (cap(Take::Attr(a.clone())), &ops[2..]),
                Some(COp::HasAttr(a)) => (cap(Take::HasAttr(a.clone())), &ops[2..]),
                Some(COp::Count) if !first_only => (cap(Take::Count), &ops[2..]),
                None if first_only => (cap(Take::Text), &ops[1..]),
                Some(op) if first_only && text_like_op(op) => (cap(Take::Text), &ops[1..]),
                _ => return Err(format!("field `{name}`: after a selector only text/attr/count/exists can be streamed")),
            }
        }
        Some(COp::SelectExists(i)) => {
            check_sel(sels, *i)?;
            (FieldKind::Cap(Cap { src: Source::Sel(*i), take: Take::Exists }), &ops[1..])
        }
        Some(COp::Text) if in_item => (FieldKind::Cap(Cap { src: Source::Own, take: Take::Text }), &ops[1..]),
        Some(COp::OwnTexts) if in_item => (FieldKind::Cap(Cap { src: Source::Own, take: Take::OwnTexts }), &ops[1..]),
        Some(COp::Comments { deep }) if in_item => (FieldKind::Cap(Cap { src: Source::Own, take: Take::Comments(*deep) }), &ops[1..]),
        Some(COp::TextOpts { sep, strip, without, br, deep }) if in_item => (
            FieldKind::Cap(Cap { src: Source::Own, take: Take::TextOpts(text_spec(sep, *strip, without, br, *deep, sels)?) }),
            &ops[1..],
        ),
        Some(COp::Attr(a)) if in_item => (FieldKind::Cap(Cap { src: Source::Own, take: Take::Attr(a.clone()) }), &ops[1..]),
        Some(COp::HasAttr(a)) if in_item => (FieldKind::Cap(Cap { src: Source::Own, take: Take::HasAttr(a.clone()) }), &ops[1..]),
        _ => return Err(format!("field `{name}`: this pipeline shape needs the DOM")),
    };
    check_tail(name, rest)?;
    let fast_tail = classify_tail(rest);
    Ok(Field { name: name.to_string(), kind, tail: rest.to_vec(), fast_tail })
}

fn analyze_top(name: &str, e: &CExpr, sels: &[Selector]) -> std::result::Result<Top, String> {
    if let CExpr::Pipe(ops) = e {
        if let Some(COp::MetaTags { prefixes, mode, .. }) = ops.first() {
            let tail = &ops[1..];
            check_tail(name, tail)?;
            return Ok(Top::Meta { name: name.to_string(), prefixes: prefixes.clone(), mode: *mode, tail: tail.to_vec() });
        }
        if let Some(COp::Comments { deep }) = ops.first() {
            let tail = &ops[1..];
            check_tail(name, tail)?;
            return Ok(Top::DocComments { name: name.to_string(), deep: *deep, tail: tail.to_vec() });
        }
        let map: Option<(&CExpr, OnError)> = match ops.get(1) {
            Some(COp::Map(body)) => Some((body, OnError::Raise)),
            Some(COp::MapSafe(body, mode)) => Some((body, *mode)),
            _ => None,
        };
        if let (Some(COp::Select(i)), Some((body, mode))) = (ops.first(), map) {
            check_sel(sels, *i)?;
            let body = match body {
                CExpr::Object(fs) => {
                    let mut v = Vec::with_capacity(fs.len());
                    for (k, fe) in fs {
                        v.push(analyze_field(k, fe, true, sels)?);
                    }
                    ListBody::Record(v)
                }
                CExpr::Pipe(_) => ListBody::Single(analyze_field("", body, true, sels)?),
                _ => return Err(format!("field `{name}`: map body must be an object or a pipeline")),
            };
            let fields: &[Field] = match &body {
                ListBody::Record(fs) => fs.as_slice(),
                ListBody::Single(f) => std::slice::from_ref(f),
            };
            let mut sel_fields = Vec::new();
            let mut own_fields = Vec::new();
            let mut has_count = false;
            for (fi, f) in fields.iter().enumerate() {
                if let FieldKind::Cap(cap) = &f.kind {
                    match cap.src {
                        Source::Sel(si) => {
                            sel_fields.push((fi, si));
                            if matches!(cap.take, Take::Count) {
                                has_count = true;
                            }
                        }
                        Source::Own => own_fields.push(fi),
                    }
                }
            }
            let has_sel_fields = !sel_fields.is_empty();
            let init_rem_fields = if has_count { usize::MAX } else { sel_fields.len() };
            let tail = &ops[2..];
            check_tail(name, tail)?;
            return Ok(Top::List {
                name: name.to_string(),
                item: *i,
                body,
                tail: tail.to_vec(),
                mode,
                has_sel_fields,
                sel_fields,
                own_fields,
                init_rem_fields,
            });
        }
    }
    Ok(Top::Field(analyze_field(name, e, false, sels)?))
}

fn analyze(base: &Plan<Selector>) -> std::result::Result<Program, String> {
    let fields = match &base.root {
        CExpr::Object(fs) => fs,
        _ => return Err("the root of the schema must be an object".into()),
    };
    if !base.subs.is_empty() || !base.foreign_specs.is_empty() || !base.pagers.is_empty() {
        return Err("`follow` / `paginate` needs a DOM engine for the parent page".into());
    }
    let mut tops = Vec::with_capacity(fields.len());
    for (name, e) in fields {
        tops.push(analyze_top(name, e, &base.sels)?);
    }
    let mut used: Vec<usize> = Vec::new();
    let mut note = |c: &Cap| {
        if let Source::Sel(i) = c.src {
            used.push(i);
        }
        if let Take::TextOpts(TextSpec { without: Some(w), .. }) = &c.take {
            used.push(*w);
        }
    };
    for t in &tops {
        match t {
            Top::Field(f) => {
                if let FieldKind::Cap(c) = &f.kind {
                    note(c);
                }
            }
            Top::Meta { .. } | Top::DocComments { .. } => {}
            Top::List { item, body, .. } => {
                note(&Cap { src: Source::Sel(*item), take: Take::Exists });
                match body {
                    ListBody::Record(fs) => fs.iter().for_each(|f| {
                        if let FieldKind::Cap(c) = &f.kind {
                            note(c)
                        }
                    }),
                    ListBody::Single(f) => {
                        if let FieldKind::Cap(c) = &f.kind {
                            note(c);
                        }
                    }
                }
            }
        }
    }
    used.sort_unstable();
    used.dedup();
    let is_count = |f: &Field| matches!(&f.kind, FieldKind::Cap(c) if matches!(c.take, Take::Count));
    let stoppable = tops.iter().all(|t| match t {
        Top::Field(f) => !is_count(f),
        Top::Meta { .. } => true,
        Top::DocComments { .. } | Top::List { .. } => false,
    });
    let has_meta = tops.iter().any(|t| matches!(t, Top::Meta { .. }));
    let singles = tops
        .iter()
        .filter(|t| matches!(t, Top::Field(f) if matches!(f.kind, FieldKind::Cap(_)) && !is_count(f)))
        .count();
    let needs_base = tops.iter().any(|t| {
        let ops_have_url = |ops: &[COp]| ops.iter().any(|o| matches!(o, COp::ResolveUrl { base: None, .. }));
        match t {
            Top::Field(f) => ops_have_url(&f.tail),
            Top::Meta { tail, .. } | Top::DocComments { tail, .. } => ops_have_url(tail),
            Top::List { body, tail, .. } => {
                ops_have_url(tail)
                    || match body {
                        ListBody::Record(fs) => fs.iter().any(|f| ops_have_url(&f.tail)),
                        ListBody::Single(f) => ops_have_url(&f.tail),
                    }
            }
        }
    });
    let cap_is_comment = |f: &Field| matches!(&f.kind, FieldKind::Cap(c) if matches!(c.take, Take::Comments(_)));
    let needs_comments = tops.iter().any(|t| match t {
        Top::DocComments { .. } => true,
        Top::Field(f) => cap_is_comment(f),
        Top::Meta { .. } => false,
        Top::List { body, .. } => match body {
            ListBody::Record(fs) => fs.iter().any(cap_is_comment),
            ListBody::Single(f) => cap_is_comment(f),
        },
    });
    let needs_doctype = tops.iter().any(|t| matches!(t, Top::Field(f) if matches!(f.kind, FieldKind::Doctype)));
    let needs_type_index = used.iter().any(|&si| base.sels[si].uses_type_index());
    let needs_legend = used.iter().any(|&si| base.sels[si].uses_disabled());
    let mut top_tag_mask = 0u64;
    let mut top_any_tag = false;
    let mut top_all_require_attrs = true;
    let mut list_tag_mask = 0u64;
    let mut list_any_tag = false;
    let mut list_all_require_attrs = true;
    let mut has_collector_open_hooks = false;
    let check_cap_hooks = |c: &Cap, hooks: &mut bool| {
        if let Take::TextOpts(s) = &c.take {
            if s.without.is_some() || s.br.is_some() {
                *hooks = true;
            }
        }
    };
    for t in &tops {
        match t {
            Top::Field(f) => {
                if let FieldKind::Cap(c) = &f.kind {
                    check_cap_hooks(c, &mut has_collector_open_hooks);
                    if let Source::Sel(si) = c.src {
                        let sel = &base.sels[si];
                        match sel.tag_bloom() {
                            Some(m) => top_tag_mask |= m,
                            None => top_any_tag = true,
                        }
                        if !sel.requires_attrs() {
                            top_all_require_attrs = false;
                        }
                        if matches!(c.take, Take::Count) {
                            match sel.tag_bloom() {
                                Some(m) => list_tag_mask |= m,
                                None => list_any_tag = true,
                            }
                            if !sel.requires_attrs() {
                                list_all_require_attrs = false;
                            }
                        }
                    }
                }
            }
            Top::List { item, body, .. } => {
                let sel = &base.sels[*item];
                match sel.tag_bloom() {
                    Some(m) => {
                        top_tag_mask |= m;
                        list_tag_mask |= m;
                    }
                    None => {
                        top_any_tag = true;
                        list_any_tag = true;
                    }
                }
                if !sel.requires_attrs() {
                    top_all_require_attrs = false;
                    list_all_require_attrs = false;
                }
                match body {
                    ListBody::Record(fs) => fs.iter().for_each(|f| {
                        if let FieldKind::Cap(c) = &f.kind {
                            check_cap_hooks(c, &mut has_collector_open_hooks);
                        }
                    }),
                    ListBody::Single(f) => {
                        if let FieldKind::Cap(c) = &f.kind {
                            check_cap_hooks(c, &mut has_collector_open_hooks);
                        }
                    }
                }
            }
            Top::Meta { .. } | Top::DocComments { .. } => {}
        }
    }
    let mut open_rec_tag_mask = list_tag_mask;
    let mut open_rec_any_tag = list_any_tag;
    let mut open_rec_all_require_attrs = list_all_require_attrs;
    for t in &tops {
        if let Top::List { sel_fields, .. } = t {
            for &(_, si) in sel_fields {
                let sel = &base.sels[si];
                match sel.tag_bloom() {
                    Some(m) => open_rec_tag_mask |= m,
                    None => open_rec_any_tag = true,
                }
                if !sel.requires_attrs() {
                    open_rec_all_require_attrs = false;
                }
            }
        }
    }
    Ok(Program {
        tops,
        used,
        stoppable,
        needs_base,
        has_meta,
        needs_type_index,
        needs_legend,
        needs_comments,
        needs_doctype,
        singles,
        top_tag_mask,
        top_any_tag,
        top_all_require_attrs,
        list_tag_mask,
        list_any_tag,
        list_all_require_attrs,
        open_rec_tag_mask,
        open_rec_any_tag,
        open_rec_all_require_attrs,
        has_collector_open_hooks,
    })
}

// ---------------------------------------------------------------------------------------------
// a Dom with no document, used to run the value-only "tail" operations
// ---------------------------------------------------------------------------------------------

struct NoDom;

impl Dom for NoDom {
    type Node = ();
    type Sel = ();
    const NAME: &'static str = "none";
    fn compile_css(_src: &str) -> std::result::Result<(), String> {
        Err("no document".into())
    }
    fn root(&self) {}
    fn select(&self, _n: &(), _s: &(), _f: bool, _o: &mut Vec<()>) {}
    fn text(&self, _n: &()) -> String {
        String::new()
    }
    fn html(&self, _n: &(), _i: bool) -> String {
        String::new()
    }
    fn attr(&self, _n: &(), _k: &str) -> Option<String> {
        None
    }
    fn to_value(&self, _n: &()) -> Value {
        Value::Null
    }
    fn node_key(&self, _n: &()) -> usize {
        0
    }
}

// ---------------------------------------------------------------------------------------------
// the plan
// ---------------------------------------------------------------------------------------------

/// A schema compiled for single-pass streaming execution.
pub struct StreamPlan {
    base: Plan<Selector>,
    prog: Program,
    tails: Plan<()>,
}

/// Outcome of a stream execution when `auto` fallback on DOM-reparenting quirks is enabled.
pub(crate) enum StreamOutcome {
    Done(Value, Vec<ErrorInfo>),
    NeedsDomFallback,
}

impl StreamPlan {
    /// Compile `ir`. Fails (with a reason) if the schema is not streamable.
    pub fn compile(ir: &Expr) -> Result<StreamPlan> {
        Self::with_registry(ir, None)
    }

    pub(crate) fn with_registry(ir: &Expr, registry: crate::extensions::Registry) -> Result<StreamPlan> {
        let base = lite::compile_for_stream(ir, registry)?;
        let prog = analyze(&base)
            .map_err(|why| Error::Compile { path: "$".to_string(), msg: format!("schema cannot be streamed: {why}") })?;
        let mut tails = Plan::empty();
        tails.html_subs = base.html_subs.clone();
        Ok(StreamPlan { base, prog, tails })
    }

    /// Run the schema over `src` in one pass.
    pub fn run(&self, src: &str, meta: &Value) -> Result<Value> {
        Ok(self.run_detailed(src, meta)?.0)
    }

    /// Like [`StreamPlan::run`], plus the records quarantined by `map(..., on_error="skip" | "null")`.
    pub fn run_detailed(&self, src: &str, meta: &Value) -> Result<(Value, Vec<ErrorInfo>)> {
        self.run_detailed_inner::<false>(src, meta)
            .map(|res| res.unwrap_or_else(|| (Value::Null, Vec::new())))
    }

    /// Run in `auto` mode, aborting early with [`StreamOutcome::NeedsDomFallback`] if the document
    /// triggers cross-block adoption agency or table foster parenting ("garbage in tables").
    pub(crate) fn run_detailed_auto(&self, src: &str, meta: &Value) -> Result<StreamOutcome> {
        match self.run_detailed_inner::<true>(src, meta)? {
            Some((v, errs)) => Ok(StreamOutcome::Done(v, errs)),
            None => Ok(StreamOutcome::NeedsDomFallback),
        }
    }

    fn run_detailed_inner<const ABORT_ON_QUIRK: bool>(
        &self,
        src: &str,
        meta: &Value,
    ) -> Result<Option<(Value, Vec<ErrorInfo>)>> {
        if self.prog.needs_comments || self.prog.needs_doctype {
            self.run_detailed_impl::<ABORT_ON_QUIRK, true>(src, meta)
        } else {
            self.run_detailed_impl::<ABORT_ON_QUIRK, false>(src, meta)
        }
    }

    fn run_detailed_impl<const ABORT_ON_QUIRK: bool, const DOC_EXTRAS: bool>(
        &self,
        src: &str,
        meta: &Value,
    ) -> Result<Option<(Value, Vec<ErrorInfo>)>> {
        let doctype = if DOC_EXTRAS && self.prog.needs_doctype {
            tokenizer::extract_doctype(src)
        } else {
            None
        };
        let comment_spans = if DOC_EXTRAS && self.prog.needs_comments {
            tokenizer::collect_comment_spans(src, false)
        } else {
            Vec::new()
        };
        let est_list_items = if self.prog.stoppable {
            0
        } else {
            (src.len() / 256).clamp(16, 8192)
        };
        let mut r = Run {
            plan: self,
            stack: Vec::with_capacity(if self.prog.stoppable { 8 } else { 24 }),
            root_children: 0,
            root_legends: 0,
            sibling_counts: Vec::new(),
            matcher: Matcher::new(self.base.sels.len()),
            state: self
                .prog
                .tops
                .iter()
                .map(|t| match t {
                    Top::Field(_) => TopState::Field(CapState::default()),
                    Top::Meta { .. } => TopState::Meta(IndexMap::new()),
                    Top::DocComments { .. } => TopState::DocComments(Vec::new()),
                    Top::List { body, .. } => {
                        let stride = match body {
                            ListBody::Record(fs) => fs.len(),
                            ListBody::Single(_) => 1,
                        };
                        TopState::List(ListState::with_capacity(stride, est_list_items))
                    }
                })
                .collect(),
            collectors: Vec::new(),
            free_collectors: Vec::new(),
            open_records: 0,
            remaining: self.prog.singles,
            base_href: None,
            base_seen: false,
            seen_body: false,
            doctype,
        };
        let base_ptr = src.as_ptr() as usize;
        let mut cm_idx = 0usize;
        let mut cursor = 0usize;
        let mut events = Events::with_stack_capacity(src, if self.prog.stoppable { 8 } else { 24 });
        if crate::dom::meta_doc_opts(meta).1 == Some(true) {
            events.set_scripting_enabled(true);
        }
        while let Some((ev, tag)) = events.next_tagged() {
            if ABORT_ON_QUIRK && events.needs_dom_reparent() {
                return Ok(None);
            }
            if DOC_EXTRAS && !comment_spans.is_empty() {
                let ev_pos = events.pos();
                let flush_until = match ev {
                    Event::Open { name, .. } => {
                        let off = (name.as_ptr() as usize).saturating_sub(base_ptr + 1);
                        if off >= cursor && off <= ev_pos { off } else { cursor }
                    }
                    Event::Text { text, .. } => {
                        let off = (text.as_ptr() as usize).saturating_sub(base_ptr);
                        if off >= cursor && off <= ev_pos { off } else { cursor }
                    }
                    Event::Close { .. } => ev_pos,
                };
                cursor = flush_until;
                while cm_idx < comment_spans.len() && comment_spans[cm_idx].0 < flush_until {
                    r.on_comment(comment_spans[cm_idx].1);
                    cm_idx += 1;
                }
            }
            match ev {
                Event::Open { name, attrs } => r.on_open(name, attrs, tag),
                Event::Close { .. } => {
                    r.on_close();
                    // every single-value capture is done and closed: the rest of the document cannot change the
                    // result (a title / og:image / first price on a 3 MB page is found in the first few KB)
                    if r.can_stop() {
                        break;
                    }
                }
                Event::Text { text, decode } => r.on_text(text, decode),
            }
        }
        if DOC_EXTRAS && !comment_spans.is_empty() && !r.can_stop() {
            while cm_idx < comment_spans.len() {
                r.on_comment(comment_spans[cm_idx].1);
                cm_idx += 1;
            }
        }
        if ABORT_ON_QUIRK && events.needs_dom_reparent() {
            return Ok(None);
        }
        r.finish(meta).map(Some)
    }

    fn describe(&self) -> String {
        let mut out = String::from("stream program (single pass, no DOM):\n");
        let sel = |i: usize| format!("css {:?} #{i}", self.base.sel_src[i]);
        let cap = |c: &Cap| {
            let src = match c.src {
                Source::Own => "item".to_string(),
                Source::Sel(i) => sel(i),
            };
            let take = match &c.take {
                Take::Text => "text".to_string(),
                Take::OwnTexts => "own_texts".to_string(),
                Take::Comments(deep) => format!("comments(deep={deep})"),
                Take::TextOpts(s) => format!("text(sep={:?}, strip={}, br={:?}, without={:?}, deep={})", s.sep, s.strip, s.br, s.without, s.deep),
                Take::Attr(a) => format!("attr({a:?})"),
                Take::HasAttr(a) => format!("has_attr({a:?})"),
                Take::Exists => "exists".to_string(),
                Take::Count => "count".to_string(),
            };
            format!("{src} -> {take}")
        };
        let field = |f: &Field| match &f.kind {
            FieldKind::Lit(v) => format!("{}: lit {v:?}", f.name),
            FieldKind::Index => format!("{}: index", f.name),
            FieldKind::Doctype => format!("{}: doctype", f.name),
            FieldKind::Pure => format!("{}: value-only pipeline ({} ops, from meta)", f.name, f.tail.len()),
            FieldKind::Cap(c) => format!("{}: {} (+{} value ops)", f.name, cap(c), f.tail.len()),
        };
        for t in &self.prog.tops {
            match t {
                Top::Field(f) => out.push_str(&format!("  {}\n", field(f))),
                Top::Meta { name, prefixes, mode, tail } => out.push_str(&format!(
                    "  {name}: meta_tags({prefixes:?}, mode={mode}) read from the head (+{} value ops)\n",
                    tail.len()
                )),
                Top::DocComments { name, deep, tail } => out.push_str(&format!(
                    "  {name}: comments(deep={deep}) (+{} value ops)\n",
                    tail.len()
                )),
                Top::List { name, item, body, mode, .. } => {
                    let policy = if *mode == OnError::Raise { String::new() } else { format!(" (on_error={mode:?})") };
                    out.push_str(&format!("  {name}: records of {}{policy}\n", sel(*item)));
                    match body {
                        ListBody::Record(fs) => fs.iter().for_each(|f| out.push_str(&format!("      {}\n", field(f)))),
                        ListBody::Single(f) => out.push_str(&format!("      {}\n", field(f))),
                    }
                }
            }
        }
        out
    }
}

// ---------------------------------------------------------------------------------------------
// execution
// ---------------------------------------------------------------------------------------------

struct CapState {
    done: bool,
    tail_done: bool,
    val: Value,
}

impl Default for CapState {
    fn default() -> Self {
        CapState { done: false, tail_done: false, val: Value::Null }
    }
}

struct ListState {
    /// Flat row-major storage: record `ri`, field `fi` lives at `ri * stride + fi`.
    vals: Vec<CapState>,
    stride: usize,
    len: usize,
    /// open records: `(record index, depth of the item element, remaining unfinished selector fields)`
    open: Vec<(usize, usize, usize)>,
}

impl ListState {
    fn with_capacity(stride: usize, items_cap: usize) -> Self {
        ListState {
            vals: Vec::with_capacity(items_cap.saturating_mul(stride)),
            stride,
            len: 0,
            open: Vec::new(),
        }
    }
}

enum TopState {
    Field(CapState),
    Meta(IndexMap<String, Value>),
    DocComments(Vec<String>),
    List(ListState),
}

#[derive(Clone, Copy)]
enum Target {
    Top(usize),
    Rec { top: usize, rec: usize, field: usize },
}

struct Collector<'a> {
    depth: usize,
    target: Target,
    fast_tail: FastTail,
    borrowed: Option<&'a str>,
    buf: String,
    /// `text(sep=..., br=...)`: the text nodes are kept apart (`None` = a `<br>`) and joined when the element closes
    spec: Option<TextSpec>,
    own_texts: bool,
    comments_mode: Option<bool>,
    pieces: Vec<Option<String>>,
    /// depth of the `without` element whose subtree is being skipped
    skip: Option<usize>,
}

impl<'a> Collector<'a> {
    fn init(&mut self, depth: usize, target: Target, take: &Take, fast_tail: FastTail) {
        self.depth = depth;
        self.target = target;
        self.fast_tail = fast_tail;
        self.borrowed = None;
        self.buf.clear();
        self.pieces.clear();
        self.skip = None;
        match take {
            Take::TextOpts(s) => {
                self.spec = Some(s.clone());
                self.own_texts = false;
                self.comments_mode = None;
            }
            Take::OwnTexts => {
                self.spec = None;
                self.own_texts = true;
                self.comments_mode = None;
            }
            Take::Comments(deep) => {
                self.spec = None;
                self.own_texts = false;
                self.comments_mode = Some(*deep);
            }
            _ => {
                self.spec = None;
                self.own_texts = false;
                self.comments_mode = None;
            }
        }
    }

    fn new(depth: usize, target: Target, take: &Take, fast_tail: FastTail) -> Collector<'a> {
        let mut c = Collector {
            depth,
            target,
            fast_tail,
            borrowed: None,
            buf: String::new(),
            spec: None,
            own_texts: false,
            comments_mode: None,
            pieces: Vec::new(),
            skip: None,
        };
        c.init(depth, target, take, fast_tail);
        c
    }

    #[inline]
    fn without(&self) -> Option<usize> {
        self.spec.as_ref().and_then(|s| s.without)
    }
}

#[derive(Clone, Copy)]
struct SiblingType<'a> {
    tag: TagId,
    name: &'a str,
}

impl PartialEq for SiblingType<'_> {
    fn eq(&self, other: &Self) -> bool {
        self.tag == other.tag
            && (self.tag != TagId::UNKNOWN || self.name.eq_ignore_ascii_case(other.name))
    }
}

impl Eq for SiblingType<'_> {}

impl Hash for SiblingType<'_> {
    fn hash<H: Hasher>(&self, state: &mut H) {
        self.tag.hash(state);
        if self.tag == TagId::UNKNOWN {
            self.name.len().hash(state);
            for b in self.name.bytes() {
                state.write_u8(b.to_ascii_lowercase());
            }
        }
    }
}

/// Count sibling types under one parent without retaining its entire child history.
#[derive(Default)]
struct SiblingCounts<'a> {
    // Uniform sibling lists (e.g. li or tr) need no hash table.
    first: Option<(SiblingType<'a>, usize)>,
    rest: Option<HashMap<SiblingType<'a>, usize>>,
}

impl<'a> SiblingCounts<'a> {
    fn next(&mut self, tag: TagId, name: &'a str) -> usize {
        let key = SiblingType { tag, name };
        let first = self.first.get_or_insert((key, 0));
        let count = if first.0 == key {
            &mut first.1
        } else {
            self.rest.get_or_insert_with(HashMap::new).entry(key).or_default()
        };
        *count += 1;
        *count
    }

    fn reset(&mut self) {
        self.first = None;
        if let Some(rest) = &mut self.rest {
            // Reuse small tables at this depth, but never carry a wide
            // custom-tag table into subsequent parents.
            if rest.capacity() <= 64 {
                rest.clear();
            } else {
                self.rest = None;
            }
        }
    }
}

struct Frame<'a> {
    name: &'a str,
    attrs: &'a str,
    tag: TagId,
    anc_mask: u64,
    index: usize,
    children: usize,
    legends: u32,
    first_legend: bool,
    type_index: usize,
}

/// An open element seen through the CSS matcher (ancestors only: a stream cannot look back at siblings).
#[derive(Clone, Copy)]
struct SView<'s, 'a> {
    stack: &'s [Frame<'a>],
    i: usize,
    /// stack depth of the `:scope` element: the open record while its fields are matched, `1` (the top-level
    /// element, i.e. the document's root) everywhere else; this is what `Elem::scope` is in the `lite` engine
    scope_depth: usize,
}

impl<'s, 'a> ElemView for SView<'s, 'a> {
    #[inline]
    fn name(&self) -> &str {
        self.stack[self.i].name
    }
    #[inline]
    fn tag_id(&self) -> Option<u8> {
        Some(self.stack[self.i].tag.0)
    }
    fn attr(&self, key: &str) -> Option<Cow<'_, str>> {
        tokenizer::find_attr(self.stack[self.i].attrs, key).map(entities::decode_attr)
    }
    fn has_attr(&self, key: &str) -> bool {
        tokenizer::find_attr(self.stack[self.i].attrs, key).is_some()
    }
    fn parent(&self) -> Option<Self> {
        if self.i > 0 {
            Some(SView { stack: self.stack, i: self.i - 1, scope_depth: self.scope_depth })
        } else {
            None
        }
    }
    fn is_scope(&self) -> bool {
        self.i + 1 == self.scope_depth
    }
    fn prev_sibling(&self) -> Option<Self> {
        None // rejected at compile time (Selector::stream_unsupported)
    }
    fn child_index(&self) -> usize {
        self.stack[self.i].index
    }
    fn type_index(&self) -> usize {
        self.stack[self.i].type_index
    }
    fn is_first_legend_of_parent(&self) -> bool {
        self.stack[self.i].first_legend
    }
    fn is_last_child(&self) -> bool {
        false
    }
    fn has_no_children(&self) -> bool {
        false
    }
    // `:has` / `:contains` need the tree: such selectors are rejected for the stream engine at compile time
    fn children(&self, _out: &mut Vec<Self>) {}
    fn next_sibling(&self) -> Option<Self> {
        None
    }
    fn contains_text(&self, _needle: &str) -> bool {
        false
    }
}

#[inline]
fn apply_fast_tail(ft: FastTail, s: Cow<'_, str>, st: &mut CapState) {
    match ft {
        FastTail::None => {
            st.val = Value::Str(s.into_owned());
            st.tail_done = true;
        }
        FastTail::Strip => {
            let tr = s.trim();
            st.val = Value::Str(if tr.len() == s.len() {
                s.into_owned()
            } else {
                tr.to_string()
            });
            st.tail_done = true;
        }
        FastTail::Int | FastTail::StripInt => match crate::exec::parse_int(&s) {
            Ok(i) => {
                st.val = Value::Int(i);
                st.tail_done = true;
            }
            Err(_) => {
                st.val = Value::Str(s.into_owned());
                st.tail_done = false;
            }
        },
        FastTail::Float | FastTail::StripFloat => match crate::exec::parse_number(&s) {
            Some(f) => {
                st.val = Value::Float(f);
                st.tail_done = true;
            }
            None => {
                st.val = Value::Str(s.into_owned());
                st.tail_done = false;
            }
        },
        FastTail::Lower => {
            st.val = Value::Str(s.to_lowercase());
            st.tail_done = true;
        }
        FastTail::Upper => {
            st.val = Value::Str(s.to_uppercase());
            st.tail_done = true;
        }
        FastTail::Bool => {
            let t = s.trim();
            let b = if t.is_ascii() {
                if t.eq_ignore_ascii_case("true")
                    || t == "1"
                    || t.eq_ignore_ascii_case("yes")
                    || t.eq_ignore_ascii_case("y")
                    || t.eq_ignore_ascii_case("on")
                {
                    Some(true)
                } else if t.eq_ignore_ascii_case("false")
                    || t == "0"
                    || t.eq_ignore_ascii_case("no")
                    || t.eq_ignore_ascii_case("n")
                    || t.eq_ignore_ascii_case("off")
                    || t.is_empty()
                {
                    Some(false)
                } else {
                    None
                }
            } else {
                match t.to_lowercase().as_str() {
                    "true" | "1" | "yes" | "y" | "on" => Some(true),
                    "false" | "0" | "no" | "n" | "off" | "" => Some(false),
                    _ => None,
                }
            };
            match b {
                Some(v) => {
                    st.val = Value::Bool(v);
                    st.tail_done = true;
                }
                None => {
                    st.val = Value::Str(s.into_owned());
                    st.tail_done = false;
                }
            }
        }
        FastTail::Generic => {
            st.val = Value::Str(s.into_owned());
            st.tail_done = false;
        }
    }
}

/// Apply a capture to a freshly opened element. Returns `true` if a text collector must start.
#[inline]
fn apply_take(cap: &Cap, fast_tail: FastTail, st: &mut CapState, attrs: &str) -> bool {
    match &cap.take {
        Take::Attr(a) => {
            if !st.done {
                st.done = true;
                match tokenizer::find_attr(attrs, a) {
                    Some(v) => apply_fast_tail(fast_tail, entities::decode_attr(v), st),
                    None => {
                        st.val = Value::Null;
                        st.tail_done = fast_tail != FastTail::Generic;
                    }
                }
            }
            false
        }
        Take::HasAttr(a) => {
            if !st.done {
                st.done = true;
                st.val = Value::Bool(tokenizer::find_attr(attrs, a).is_some());
                st.tail_done = fast_tail == FastTail::None;
            }
            false
        }
        Take::Exists => {
            st.done = true;
            false
        }
        Take::Count => {
            st.val = Value::Int(match st.val {
                Value::Int(n) => n + 1,
                _ => 1,
            });
            false
        }
        Take::Text | Take::TextOpts(_) | Take::OwnTexts | Take::Comments(_) => {
            if st.done {
                false
            } else {
                st.done = true;
                true
            }
        }
    }
}

/// `id` / `class` of the element being opened, read lazily: only if some selector actually has to be checked.
struct Lazy<'a> {
    attrs: &'a str,
    got_id: bool,
    got_class: bool,
    id: Option<&'a str>,
    class: Option<&'a str>,
}

impl<'a> Lazy<'a> {
    #[inline]
    fn ensure(&mut self, want_id: bool, want_class: bool) {
        let need_id = want_id && !self.got_id;
        let need_class = want_class && !self.got_class;
        if !need_id && !need_class {
            return;
        }
        if self.attrs.is_empty() {
            self.got_id = true;
            self.got_class = true;
            return;
        }
        for (k, v) in tokenizer::attrs(self.attrs) {
            // HTML5: the FIRST occurrence of a duplicated attribute wins (same as `find_attr`)
            if need_class && !self.got_class && k.len() == 5 && k.eq_ignore_ascii_case("class") {
                self.class = Some(v.unwrap_or(""));
                self.got_class = true;
                if !need_id || self.got_id {
                    break;
                }
            } else if need_id && !self.got_id && k.len() == 2 && k.eq_ignore_ascii_case("id") {
                self.id = Some(v.unwrap_or(""));
                self.got_id = true;
                if !need_class || self.got_class {
                    break;
                }
            }
        }
        if need_id {
            self.got_id = true;
        }
        if need_class {
            self.got_class = true;
        }
    }
}

const INLINE_MATCHER: usize = 12;

/// Memo of selector results per element: packed `(epoch << 32) | (scope << 1) | matched` inline up to 12 selectors.
struct Matcher {
    epoch: u32,
    len: usize,
    inline: [u64; INLINE_MATCHER],
    spill: Vec<u64>,
}

impl Matcher {
    #[inline]
    fn new(len: usize) -> Self {
        Matcher {
            epoch: 0,
            len,
            inline: [0u64; INLINE_MATCHER],
            spill: if len > INLINE_MATCHER { vec![0u64; len] } else { Vec::new() },
        }
    }

    #[inline]
    fn begin(&mut self) {
        self.epoch = self.epoch.wrapping_add(1);
        if self.epoch == 0 {
            if self.len <= INLINE_MATCHER {
                self.inline.fill(0);
            } else {
                self.spill.fill(0);
            }
            self.epoch = 1;
        }
    }

    #[inline]
    fn check<'f>(
        &mut self,
        sels: &[Selector],
        si: usize,
        stack: &[Frame<'f>],
        tag: TagId,
        anc_mask: u64,
        name: &str,
        lazy: &mut Lazy<'f>,
        scope: usize,
    ) -> bool {
        let slot = if self.len <= INLINE_MATCHER {
            &mut self.inline[si]
        } else {
            &mut self.spill[si]
        };
        let expected_hi = ((self.epoch as u64) << 32) | ((scope as u64) << 1);
        let entry = *slot;
        if (entry & !1u64) == expected_hi {
            return (entry & 1) != 0;
        }
        let sel = &sels[si];
        let matched = if let Some(want_tid) = sel.pure_tag() {
            tag == want_tid
        } else if !sel.may_match_tag_with_id(Some(tag), name)
            || (sel.requires_attrs() && lazy.attrs.is_empty())
            || (anc_mask & sel.required_anc_bloom()) != sel.required_anc_bloom()
        {
            false
        } else if let Some(want_cls) = sel.pure_class() {
            lazy.ensure(false, true);
            match lazy.class {
                Some(cls) if !cls.contains('&') => crate::markup::css::class_has_token(cls, want_cls),
                Some(_) => {
                    let view = SView { stack, i: stack.len() - 1, scope_depth: scope };
                    sel.matches_with_raw_id_class(&view, name, lazy.id, lazy.class)
                }
                None => false,
            }
        } else {
            let (want_id, want_class) = sel.hint_needs();
            lazy.ensure(want_id, want_class);
            let view = SView { stack, i: stack.len() - 1, scope_depth: scope };
            if sel.pure_anc_tag().is_some() {
                sel.matches_compound0_with_raw_id_class(&view, name, lazy.id, lazy.class)
            } else {
                sel.matches_with_raw_id_class(&view, name, lazy.id, lazy.class)
            }
        };
        *slot = expected_hi | (matched as u64);
        matched
    }
}

/// Does this capture still want to see matches? (`count` always does; the others only until they are done.)
#[inline]
fn needs_match(cap: &Cap, st: &CapState) -> bool {
    matches!(cap.take, Take::Count) || !st.done
}

struct Run<'p, 'a> {
    plan: &'p StreamPlan,
    stack: Vec<Frame<'a>>,
    root_children: usize,
    root_legends: u32,
    /// Child counts by parent depth (0 is the synthetic document parent).
    sibling_counts: Vec<SiblingCounts<'a>>,
    matcher: Matcher,
    state: Vec<TopState>,
    collectors: Vec<Collector<'a>>,
    free_collectors: Vec<Collector<'a>>,
    open_records: usize,
    /// captures that still have to find their (first) match before an early exit is possible
    remaining: usize,
    /// the first `<base href>` seen (`T.url()` resolves against it unless `meta["base_url"]` is given)
    base_href: Option<String>,
    base_seen: bool,
    /// `<body>` has opened: the `<head>` (and its `<base>`) is behind us
    seen_body: bool,
    doctype: Option<String>,
}

#[inline]
fn push_collector_into<'a>(
    collectors: &mut Vec<Collector<'a>>,
    free_collectors: &mut Vec<Collector<'a>>,
    depth: usize,
    target: Target,
    take: &Take,
    fast_tail: FastTail,
) {
    let c = match free_collectors.pop() {
        Some(mut reused) => {
            reused.init(depth, target, take, fast_tail);
            reused
        }
        None => Collector::new(depth, target, take, fast_tail),
    };
    collectors.push(c);
}

impl<'p, 'a> Run<'p, 'a> {
    #[inline]
    fn push_collector(&mut self, depth: usize, target: Target, take: &Take, fast_tail: FastTail) {
        push_collector_into(&mut self.collectors, &mut self.free_collectors, depth, target, take, fast_tail);
    }

    fn on_open(&mut self, name: &'a str, attrs: &'a str, tag: TagId) {
        let prog = &self.plan.prog;
        if !self.seen_body && tag == TagId::BODY {
            self.seen_body = true;
        }
        if prog.has_meta && !self.seen_body && tag == TagId::META {
            self.on_meta(attrs);
        }
        if prog.needs_base && !self.base_seen && tag == TagId::BASE {
            if let Some(h) = tokenizer::find_attr(attrs, "href") {
                self.base_seen = true;
                let h = entities::decode_attr(h);
                let h = h.trim();
                if !h.is_empty() {
                    self.base_href = Some(h.to_string());
                }
            }
        }
        let is_legend = prog.needs_legend && tag == TagId::LEGEND;
        let (anc_mask, index, first_legend) = match self.stack.last_mut() {
            Some(p) => {
                p.children += 1;
                let fl = if is_legend {
                    p.legends += 1;
                    p.legends == 1
                } else {
                    false
                };
                (p.anc_mask | p.tag.bloom_bit(), p.children, fl)
            }
            None => {
                self.root_children += 1;
                let fl = if is_legend {
                    self.root_legends += 1;
                    self.root_legends == 1
                } else {
                    false
                };
                (0u64, self.root_children, fl)
            }
        };
        let type_index = if prog.needs_type_index {
            let depth = self.stack.len();
            if depth == self.sibling_counts.len() {
                self.sibling_counts.push(SiblingCounts::default());
            }
            self.sibling_counts[depth].next(tag, name)
        } else {
            1
        };
        self.stack.push(Frame {
            name, attrs, tag, anc_mask, index, children: 0, legends: 0, first_legend, type_index,
        });
        if self.collectors.is_empty() || !prog.has_collector_open_hooks {
            if self.open_records == 0 {
                if !prog.top_any_tag && (prog.top_tag_mask & tag.bloom_bit()) == 0 {
                    return;
                }
                if self.remaining == 0 {
                    if !prog.list_any_tag && (prog.list_tag_mask & tag.bloom_bit()) == 0 {
                        return;
                    }
                    if prog.list_all_require_attrs && attrs.is_empty() {
                        return;
                    }
                } else if prog.top_all_require_attrs && attrs.is_empty() {
                    return;
                }
            } else if self.remaining == 0 {
                if !prog.open_rec_any_tag && (prog.open_rec_tag_mask & tag.bloom_bit()) == 0 {
                    return;
                }
                if prog.open_rec_all_require_attrs && attrs.is_empty() {
                    return;
                }
            } else {
                if !(prog.top_any_tag || prog.open_rec_any_tag)
                    && ((prog.top_tag_mask | prog.open_rec_tag_mask) & tag.bloom_bit()) == 0
                {
                    return;
                }
                if prog.top_all_require_attrs && prog.open_rec_all_require_attrs && attrs.is_empty() {
                    return;
                }
            }
        }
        let depth = self.stack.len();
        self.matcher.begin();
        let sels = &self.plan.base.sels;
        let mut lazy = Lazy {
            attrs,
            got_id: attrs.is_empty(),
            got_class: attrs.is_empty(),
            id: None,
            class: None,
        };
        // `text(without=...)`: an element matching it starts a subtree the asking collectors leave out
        for ci in 0..self.collectors.len() {
            let (w, cdepth, skipping) = {
                let c = &self.collectors[ci];
                (c.without(), c.depth, c.skip.is_some())
            };
            if let Some(si) = w {
                if !skipping
                    && cdepth < depth
                    && self.matcher.check(sels, si, &self.stack, tag, anc_mask, name, &mut lazy, cdepth)
                {
                    self.collectors[ci].skip = Some(depth);
                }
            }
        }
        if !self.collectors.is_empty() && tag == TagId::BR {
            for c in &mut self.collectors {
                if c.depth < depth
                    && c.skip.is_none()
                    && c.spec.as_ref().map_or(false, |s| (s.deep || depth == c.depth + 1) && s.br.is_some())
                {
                    c.pieces.push(None);
                }
            }
        }
        for (ti, top) in prog.tops.iter().enumerate() {
            match top {
                Top::Meta { .. } | Top::DocComments { .. } => {}
                Top::Field(f) => {
                    if let FieldKind::Cap(cap) = &f.kind {
                        if let Source::Sel(si) = cap.src {
                            let need = match &self.state[ti] {
                                TopState::Field(st) => needs_match(cap, st),
                                _ => false,
                            };
                            if need
                                && self.matcher.check(sels, si, &self.stack, tag, anc_mask, name, &mut lazy, 1)
                            {
                                let (was_done, now_done, start_col) = match &mut self.state[ti] {
                                    TopState::Field(st) => {
                                        let wd = st.done;
                                        let sc = apply_take(cap, f.fast_tail, st, attrs);
                                        (wd, st.done, sc)
                                    }
                                    _ => (false, false, false),
                                };
                                if start_col {
                                    self.push_collector(depth, Target::Top(ti), &cap.take, f.fast_tail);
                                }
                                if !was_done && now_done && self.remaining > 0 {
                                    self.remaining -= 1;
                                }
                            }
                        }
                    }
                }
                Top::List { item, body, has_sel_fields, sel_fields, own_fields, init_rem_fields, .. } => {
                    let fields: &[Field] = match body {
                        ListBody::Record(fs) => fs.as_slice(),
                        ListBody::Single(f) => std::slice::from_ref(f),
                    };
                    if let TopState::List(ls) = &mut self.state[ti] {
                        let stride = ls.stride;
                        // 1) selectors relative to records that are already open
                        if *has_sel_fields && !ls.open.is_empty() {
                            for (ri, rd, rem) in &mut ls.open {
                                if *rd >= depth || *rem == 0 {
                                    continue;
                                }
                                let base = *ri * stride;
                                for &(fi, si) in sel_fields {
                                    let f = &fields[fi];
                                    if let FieldKind::Cap(cap) = &f.kind {
                                        if needs_match(cap, &ls.vals[base + fi])
                                            && self.matcher.check(sels, si, &self.stack, tag, anc_mask, name, &mut lazy, *rd)
                                        {
                                            let st = &mut ls.vals[base + fi];
                                            let was_done = st.done;
                                            if apply_take(cap, f.fast_tail, st, attrs) {
                                                push_collector_into(
                                                    &mut self.collectors,
                                                    &mut self.free_collectors,
                                                    depth,
                                                    Target::Rec { top: ti, rec: *ri, field: fi },
                                                    &cap.take,
                                                    f.fast_tail,
                                                );
                                            }
                                            if !was_done && st.done && *rem != usize::MAX {
                                                *rem -= 1;
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        // 2) this element starts a new record
                        if self.matcher.check(sels, *item, &self.stack, tag, anc_mask, name, &mut lazy, 1) {
                            let ri = ls.len;
                            ls.len += 1;
                            if stride > 0 {
                                ls.vals.resize_with(ls.len * stride, CapState::default);
                            }
                            if *has_sel_fields {
                                ls.open.push((ri, depth, *init_rem_fields));
                                self.open_records += 1;
                            }
                            let base = ri * stride;
                            for &fi in own_fields {
                                let f = &fields[fi];
                                if let FieldKind::Cap(cap) = &f.kind {
                                    let st = &mut ls.vals[base + fi];
                                    if apply_take(cap, f.fast_tail, st, attrs) {
                                        push_collector_into(
                                            &mut self.collectors,
                                            &mut self.free_collectors,
                                            depth,
                                            Target::Rec { top: ti, rec: ri, field: fi },
                                            &cap.take,
                                            f.fast_tail,
                                        );
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    #[inline]
    fn can_stop(&self) -> bool {
        self.plan.prog.stoppable
            && self.remaining == 0
            && self.collectors.is_empty()
            // `url()` without an explicit base: wait for the `<base href>` or the start of the body
            && (!self.plan.prog.needs_base || self.base_seen || self.seen_body)
            // `meta_tags` reads the head: stop only once the body has started
            && (!self.plan.prog.has_meta || self.seen_body)
    }

    /// A `<meta property|name content>` in the head: add it to every `meta_tags` top (same key rules as the DOM engines).
    fn on_meta(&mut self, attrs: &'a str) {
        let content = match tokenizer::find_attr(attrs, "content") {
            Some(c) => c,
            None => return,
        };
        let pick = |k: &str| tokenizer::find_attr(attrs, k).map(|v| entities::decode_attr(v)).filter(|v| !v.trim().is_empty());
        let key = match pick("property").or_else(|| pick("name")) {
            Some(k) => k.trim().to_ascii_lowercase(),
            None => return,
        };
        let content = entities::decode_attr(content).into_owned();
        let plan = self.plan;
        for (top, st) in plan.prog.tops.iter().zip(self.state.iter_mut()) {
            if let (Top::Meta { prefixes, mode, .. }, TopState::Meta(m)) = (top, st) {
                if prefixes.is_empty() || prefixes.iter().any(|p| key.starts_with(p.as_str())) {
                    crate::exec::meta_insert(m, key.clone(), content.clone(), *mode);
                }
            }
        }
    }

    fn on_comment(&mut self, body: &str) {
        let depth = self.stack.len();
        let plan = self.plan;
        for (top, st) in plan.prog.tops.iter().zip(self.state.iter_mut()) {
            if let (Top::DocComments { deep, .. }, TopState::DocComments(list)) = (top, st) {
                if *deep || depth == 0 {
                    list.push(body.to_string());
                }
            }
        }
        for c in &mut self.collectors {
            let Some(deep) = c.comments_mode else {
                continue;
            };
            if c.skip.is_some() {
                continue;
            }
            if deep || c.depth == depth {
                c.pieces.push(Some(body.to_string()));
            }
        }
    }

    fn on_text(&mut self, text: &'a str, decode: bool) {
        if self.collectors.is_empty() {
            return;
        }
        let depth = self.stack.len();
        if self.collectors.len() == 1 {
            let c = &mut self.collectors[0];
            if c.comments_mode.is_none()
                && !c.own_texts
                && c.spec.is_none()
                && c.skip.is_none()
                && c.borrowed.is_none()
                && c.buf.is_empty()
                && (decode
                    || c.depth == depth
                    || !self
                        .stack
                        .last()
                        .is_some_and(|f| matches!(f.tag, TagId::SCRIPT | TagId::STYLE)))
                && (!decode || memchr::memchr(b'&', text.as_bytes()).is_none())
            {
                c.borrowed = Some(text);
                return;
            }
        }
        // same rule as the DOM engines: <script>/<style> content is not part of an ancestor's text
        let in_raw = !decode
            && self
                .stack
                .last()
                .is_some_and(|f| matches!(f.tag, TagId::SCRIPT | TagId::STYLE));
        let t: Cow<str> = if decode { entities::decode(text) } else { Cow::Borrowed(text) };
        for c in &mut self.collectors {
            if c.comments_mode.is_some() || (in_raw && c.depth < depth) || c.skip.is_some() {
                continue;
            }
            if (c.own_texts || c.spec.as_ref().map_or(false, |s| !s.deep)) && c.depth != depth {
                continue;
            }
            if c.own_texts || c.spec.is_some() {
                c.pieces.push(Some(t.to_string()));
            } else {
                if let Some(prev) = c.borrowed.take() {
                    c.buf.push_str(prev);
                }
                c.buf.push_str(&t);
            }
        }
    }

    #[inline]
    fn on_close(&mut self) {
        if let Some(counts) = self.sibling_counts.get_mut(self.stack.len()) {
            counts.reset();
        }
        if self.collectors.is_empty() && self.open_records == 0 {
            self.stack.pop();
            return;
        }
        self.on_close_slow();
    }

    fn on_close_slow(&mut self) {
        let depth = self.stack.len();
        for c in &mut self.collectors {
            if c.skip == Some(depth) {
                c.skip = None;
            }
        }
        while let Some(pos) = self.collectors.iter().position(|c| c.depth == depth) {
            let mut c = self.collectors.swap_remove(pos);
            let target = c.target;
            let fast_tail = c.fast_tail;
            if c.own_texts || c.comments_mode.is_some() {
                let val = Value::List(c.pieces.drain(..).flatten().map(Value::Str).collect());
                match target {
                    Target::Top(ti) => {
                        if let TopState::Field(st) = &mut self.state[ti] {
                            st.val = val;
                            st.tail_done = fast_tail == FastTail::None;
                        }
                    }
                    Target::Rec { top, rec, field } => {
                        if let TopState::List(ls) = &mut self.state[top] {
                            let st = &mut ls.vals[rec * ls.stride + field];
                            st.val = val;
                            st.tail_done = fast_tail == FastTail::None;
                        }
                    }
                }
            } else if let Some(s) = &c.spec {
                let joined = crate::exec::join_pieces(&c.pieces, &s.sep, s.strip, s.br.as_deref());
                match target {
                    Target::Top(ti) => {
                        if let TopState::Field(st) = &mut self.state[ti] {
                            apply_fast_tail(fast_tail, Cow::Owned(joined), st);
                        }
                    }
                    Target::Rec { top, rec, field } => {
                        if let TopState::List(ls) = &mut self.state[top] {
                            apply_fast_tail(fast_tail, Cow::Owned(joined), &mut ls.vals[rec * ls.stride + field]);
                        }
                    }
                }
            } else {
                let cow: Cow<'a, str> = match c.borrowed.take() {
                    Some(s) => Cow::Borrowed(s),
                    None => Cow::Owned(std::mem::take(&mut c.buf)),
                };
                match target {
                    Target::Top(ti) => {
                        if let TopState::Field(st) = &mut self.state[ti] {
                            apply_fast_tail(fast_tail, cow, st);
                        }
                    }
                    Target::Rec { top, rec, field } => {
                        if let TopState::List(ls) = &mut self.state[top] {
                            apply_fast_tail(fast_tail, cow, &mut ls.vals[rec * ls.stride + field]);
                        }
                    }
                }
            }
            c.spec = None;
            if !self.can_stop() {
                self.free_collectors.push(c);
            }
        }
        if self.open_records > 0 {
            for st in &mut self.state {
                if let TopState::List(ls) = st {
                    while let Some(&(_, d, _)) = ls.open.last() {
                        if d == depth {
                            ls.open.pop();
                            self.open_records -= 1;
                        } else {
                            break;
                        }
                    }
                }
            }
        }
        self.stack.pop();
    }

    /// `idx` is the record index inside a list (`None` outside lists): `T.index()` anywhere in the field,
    /// also inside `default(...)` / `if_(...)` of the tail, sees it like in the DOM engines.
    #[inline]
    fn field_value(
        &self,
        f: &Field,
        st: CapState,
        idx: Option<usize>,
        meta: &Value,
        json_cache: &mut JsonCache,
    ) -> Result<Value> {
        if st.tail_done {
            return Ok(st.val);
        }
        let raw = match &f.kind {
            FieldKind::Lit(v) => v.clone(),
            FieldKind::Index => idx.map(|i| Value::Int(i as i64)).unwrap_or(Value::Null),
            FieldKind::Doctype => self.doctype.as_deref().map(|s| Value::Str(s.to_string())).unwrap_or(Value::Null),
            FieldKind::Pure => Value::Null,
            FieldKind::Cap(c) => match c.take {
                Take::Count => match st.val {
                    Value::Int(n) => Value::Int(n),
                    _ => Value::Int(0),
                },
                Take::Exists => Value::Bool(st.done),
                Take::Text | Take::TextOpts(_) | Take::OwnTexts | Take::Comments(_) | Take::Attr(_) => st.val,
                // no matching element => `false` (same as the DOM engines), not null
                Take::HasAttr(_) => {
                    if st.done {
                        st.val
                    } else {
                        Value::Bool(false)
                    }
                }
            },
        };
        if f.fast_tail == FastTail::None
            || (raw.is_null() && f.fast_tail != FastTail::Generic)
        {
            return Ok(raw);
        }
        // the error path is only built when something fails (no allocations on the success path)
        self.plan
            .tails
            .run_tail(&NoDom, &f.tail, raw, meta, idx, Vec::new(), self.base_href.as_deref(), json_cache)
    }

    fn finish(mut self, meta: &Value) -> Result<(Value, Vec<ErrorInfo>)> {
        let plan = self.plan;
        let states = std::mem::take(&mut self.state);
        let mut out: IndexMap<String, Value> = IndexMap::new();
        let mut errors: Vec<ErrorInfo> = Vec::new();
        let mut json_cache: JsonCache = None;
        for (top, st) in plan.prog.tops.iter().zip(states) {
            match (top, st) {
                (Top::Field(f), TopState::Field(cs)) => {
                    let v = self
                        .field_value(f, cs, None, meta, &mut json_cache)
                        .map_err(|e| e.prefixed(&[f.name.clone()]))?;
                    out.insert(f.name.clone(), v);
                }
                (Top::Meta { name, tail, .. }, TopState::Meta(m)) => {
                    let raw = Value::Map(m);
                    let v = if tail.is_empty() {
                        raw
                    } else {
                        plan.tails
                            .run_tail(&NoDom, tail, raw, meta, None, Vec::new(), self.base_href.as_deref(), &mut json_cache)
                            .map_err(|e| e.prefixed(&[name.clone()]))?
                    };
                    out.insert(name.clone(), v);
                }
                (Top::DocComments { name, tail, .. }, TopState::DocComments(list)) => {
                    let raw = Value::List(list.into_iter().map(Value::Str).collect());
                    let v = if tail.is_empty() {
                        raw
                    } else {
                        plan.tails
                            .run_tail(&NoDom, tail, raw, meta, None, Vec::new(), self.base_href.as_deref(), &mut json_cache)
                            .map_err(|e| e.prefixed(&[name.clone()]))?
                    };
                    out.insert(name.clone(), v);
                }
                (Top::List { name, body, tail, mode, .. }, TopState::List(ls)) => {
                    let mut items = Vec::with_capacity(ls.len);
                    let mut vals_iter = ls.vals.into_iter();
                    let template = match body {
                        ListBody::Record(fs) if ls.len >= 4 => {
                            let mut t = IndexMap::with_capacity(fs.len());
                            for f in fs {
                                t.insert(f.name.clone(), Value::Null);
                            }
                            Some(t)
                        }
                        _ => None,
                    };
                    for ri in 0..ls.len {
                        let at = |field: Option<&str>| {
                            let mut p = vec![name.clone(), format!("[{ri}]")];
                            if let Some(f) = field {
                                p.push(f.to_string());
                            }
                            p
                        };
                        let built: Result<Value> = match body {
                            ListBody::Record(fs) => {
                                let mut m = match &template {
                                    Some(t) => t.clone(),
                                    None => IndexMap::with_capacity(fs.len()),
                                };
                                let mut failed: Option<Error> = None;
                                for (fi, f) in fs.iter().enumerate() {
                                    let cs = vals_iter.next().unwrap_or_default();
                                    if failed.is_none() {
                                        match self.field_value(f, cs, Some(ri), meta, &mut json_cache) {
                                            Ok(v) => {
                                                if template.is_some() {
                                                    if let Some((_, slot)) = m.get_index_mut(fi) {
                                                        *slot = v;
                                                    }
                                                } else {
                                                    m.insert(f.name.clone(), v);
                                                }
                                            }
                                            Err(e) => {
                                                failed = Some(e.prefixed(&at(Some(&f.name))));
                                            }
                                        }
                                    }
                                }
                                match failed {
                                    Some(e) => Err(e),
                                    None => Ok(Value::Map(m)),
                                }
                            }
                            ListBody::Single(f) => {
                                let cs = vals_iter.next().unwrap_or_default();
                                self.field_value(f, cs, Some(ri), meta, &mut json_cache).map_err(|e| e.prefixed(&at(None)))
                            }
                        };
                        match built {
                            Ok(v) => items.push(v),
                            // quarantine the record: report it and carry on (same as `map` in the DOM engines)
                            Err(Error::Exec { path, msg }) if *mode != OnError::Raise => {
                                errors.push(ErrorInfo { path, message: msg });
                                if *mode == OnError::Null {
                                    items.push(Value::Null);
                                }
                            }
                            Err(e) => return Err(e),
                        }
                    }
                    let list = Value::List(items);
                    let v = if tail.is_empty() {
                        list
                    } else {
                        plan.tails
                            .run_tail(&NoDom, tail, list, meta, None, Vec::new(), self.base_href.as_deref(), &mut json_cache)
                            .map_err(|e| e.prefixed(&[name.clone()]))?
                    };
                    out.insert(name.clone(), v);
                }
                _ => {}
            }
        }
        Ok((Value::Map(out), errors))
    }
}

impl Engine for StreamPlan {
    fn start(&self, src: &str, meta: Value) -> Result<Session> {
        let (value, errors) = self.run_detailed(src, &meta)?;
        Ok(Session::from_parts(value, errors))
    }
    fn resume(&self, _sess: &mut Session, _docs: &[(u64, String)]) -> Result<()> {
        Err(Error::Session("the stream engine has no follow requests".into()))
    }
    fn explain(&self) -> String {
        format!("{}\n{}", self.describe(), self.base.explain())
    }
    fn ir(&self) -> &Expr {
        self.base.ir()
    }
    fn backend(&self) -> &'static str {
        "stream"
    }
}

#[cfg(test)]
mod tests {
    use crate::{compile, Expr, Value};
    use serde_json::json;

    #[test]
    fn sibling_type_indices_are_scoped_to_parent() {
        let html = concat!(
            "<main><section><span>one</span><x-item>a</x-item>",
            "<x-other></x-other><X-ITEM>b</X-ITEM><SPAN>two</SPAN></section>",
            "<section><span>three</span><x-item>c</x-item>",
            "<x-other></x-other><x-item>d</x-item><span>four</span></section></main>",
        );
        let ir = Expr::from_json(
            r#"{"object":{
                "span":{"pipe":[{"css":"span:nth-of-type(2)"},{"map":{"pipe":["text"]}}]},
                "item":{"pipe":[{"css":"x-item:nth-of-type(2)"},{"map":{"pipe":["text"]}}]},
                "other":{"pipe":[{"css":"x-other:first-of-type"},"count"]},
                "ancestor":{"pipe":[{"css":"section:nth-of-type(2) > span"},{"map":{"pipe":["text"]}}]}
            }}"#,
        )
        .unwrap();
        let expected = json!({
            "span": ["two", "four"],
            "item": ["b", "d"],
            "other": 2,
            "ancestor": ["three", "four"],
        });
        for backend in ["stream", "lite"] {
            let plan = compile(&ir, backend).unwrap();
            assert_eq!(plan.extract(html, Value::Null).unwrap().to_json(), expected, "{backend}");
        }
    }
}
