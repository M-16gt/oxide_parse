//! Engine-independent XPath 1.0 evaluator over [`Dom`].
//!
//! Results are typed like in parsel: element paths give `Nodes`, `@attr` / `text()` / `comment()` / `namespace::*`
//! paths give `Strings`, functions give `Num` / `Str` / `Bool`.
mod parser;
mod formula;

pub(crate) use formula::{functions::Program, Formula};
pub(crate) use parser::algorithm_name;

pub use parser::{parse, XPathExpr};

use crate::dom::Dom;
use parser::{Axis, BinOp, Expr, Start, Step, Test};
use std::collections::{BTreeMap, HashMap, HashSet};
use std::rc::Rc;

const MAX_XPATH_OPS: usize = 10_000_000;

struct EvalBudget<N> {
    ops: usize,
    root_cache: HashMap<usize, V<N>>,
}

impl<N> EvalBudget<N> {
    fn new() -> Self {
        Self {
            ops: 0,
            root_cache: HashMap::new(),
        }
    }

    fn charge(&mut self, n: usize) -> Result<(), String> {
        self.ops = self.ops.saturating_add(n);
        if self.ops > MAX_XPATH_OPS {
            Err(format!("xpath evaluation exceeded the {MAX_XPATH_OPS}-step safety budget"))
        } else {
            Ok(())
        }
    }
}

/// Result of evaluating an XPath expression.
#[derive(Debug, Clone, PartialEq)]
pub enum XValue<N> {
    Nodes(Vec<N>),
    Strings(Vec<String>),
    Num(f64),
    Str(String),
    Bool(bool),
}

/// Evaluate `xp` with `ctx` as the context node.
pub fn evaluate<D: Dom>(dom: &D, ctx: &D::Node, xp: &XPathExpr) -> Result<XValue<D::Node>, String> {
    let cx = Cx {
        item: Item::El(ctx.clone()),
        pos: 1,
        size: 1,
    };
    let mut budget = EvalBudget::new();
    Ok(match eval(dom, &xp.expr, &cx, &mut budget)? {
        V::Items(items) => {
            let items = Rc::unwrap_or_clone(items);
            if items.iter().any(|i| matches!(i, Item::Ns { .. } | Item::Attr { .. })) {
                XValue::Strings(
                    items
                        .into_iter()
                        .filter_map(|i| match i {
                            Item::Ns { uri, .. } => Some(uri),
                            Item::Attr { value, .. } => Some(value),
                            _ => None,
                        })
                        .collect(),
                )
            } else {
                XValue::Nodes(
                    items
                        .into_iter()
                        .filter_map(|i| match i {
                            Item::El(n) => Some(n),
                            Item::Doc | Item::Ns { .. } | Item::Attr { .. } => None,
                        })
                        .collect(),
                )
            }
        }
        V::Strings(s) => XValue::Strings(Rc::unwrap_or_clone(s)),
        V::Num(n) => XValue::Num(n),
        V::Str(s) => XValue::Str(s),
        V::Bool(b) => XValue::Bool(b),
    })
}

// ---------------------------------------------------------------------------------------------

type Nd<D> = <D as Dom>::Node;

/// A node of the XPath data model that we can hold: virtual document, element, attribute, or namespace binding.
#[derive(Clone)]
enum Item<N> {
    Doc,
    El(N),
    Attr { owner: N, owner_key: usize, name: String, value: String },
    Ns { owner: usize, owner_node: N, prefix: String, uri: String },
}

#[derive(PartialEq, Eq, Hash)]
enum ItemKey {
    Doc,
    El(usize),
    Attr(usize, String),
    Ns(usize, String),
}

enum V<N> {
    Items(Rc<Vec<Item<N>>>),
    Strings(Rc<Vec<String>>),
    Num(f64),
    Str(String),
    Bool(bool),
}

impl<N> Clone for V<N> {
    fn clone(&self) -> Self {
        match self {
            V::Items(v) => V::Items(Rc::clone(v)),
            V::Strings(v) => V::Strings(Rc::clone(v)),
            V::Num(n) => V::Num(*n),
            V::Str(s) => V::Str(s.clone()),
            V::Bool(b) => V::Bool(*b),
        }
    }
}

struct Cx<N> {
    item: Item<N>,
    pos: usize,
    size: usize,
}

fn key_of<D: Dom>(dom: &D, it: &Item<Nd<D>>) -> ItemKey {
    match it {
        Item::Doc => ItemKey::Doc,
        Item::El(n) => ItemKey::El(dom.node_key(n)),
        Item::Attr { owner_key, name, .. } => ItemKey::Attr(*owner_key, name.clone()),
        Item::Ns { owner, prefix, .. } => ItemKey::Ns(*owner, prefix.clone()),
    }
}

fn descendants<D: Dom>(dom: &D, n: &Nd<D>, out: &mut Vec<Item<Nd<D>>>) {
    let mut stack: Vec<Nd<D>> = Vec::new();
    let mut tmp: Vec<Nd<D>> = Vec::new();
    dom.children(n, &mut tmp);
    stack.extend(tmp.drain(..).rev());
    while let Some(x) = stack.pop() {
        out.push(Item::El(x.clone()));
        tmp.clear();
        dom.children(&x, &mut tmp);
        stack.extend(tmp.drain(..).rev());
    }
}

fn all_doc_elements<D: Dom>(dom: &D) -> Vec<Nd<D>> {
    let mut tops: Vec<Nd<D>> = Vec::new();
    dom.document_children(&mut tops);
    let mut out: Vec<Nd<D>> = Vec::new();
    let mut stack: Vec<Nd<D>> = tops.into_iter().rev().collect();
    let mut tmp: Vec<Nd<D>> = Vec::new();
    while let Some(x) = stack.pop() {
        out.push(x.clone());
        tmp.clear();
        dom.children(&x, &mut tmp);
        stack.extend(tmp.drain(..).rev());
    }
    out
}

fn in_scope_namespaces<D: Dom>(dom: &D, n: &Nd<D>) -> Vec<(String, String)> {
    let mut chain: Vec<Nd<D>> = Vec::new();
    let mut cur = Some(n.clone());
    while let Some(el) = cur {
        cur = dom.parent(&el);
        chain.push(el);
    }
    chain.reverse();
    let mut map: BTreeMap<String, String> = BTreeMap::new();
    map.insert(
        "xml".to_string(),
        "http://www.w3.org/XML/1998/namespace".to_string(),
    );
    let mut attrs: Vec<(String, String)> = Vec::new();
    for el in &chain {
        attrs.clear();
        dom.attrs(el, &mut attrs);
        for (k, v) in &attrs {
            if k == "xmlns" {
                if v.is_empty() {
                    map.remove("");
                } else {
                    map.insert(String::new(), v.clone());
                }
            } else if let Some(pfx) = k.strip_prefix("xmlns:") {
                if !pfx.is_empty() && pfx != "xml" {
                    if v.is_empty() {
                        map.remove(pfx);
                    } else {
                        map.insert(pfx.to_string(), v.clone());
                    }
                }
            }
        }
    }
    map.into_iter().collect()
}

fn axis_items<D: Dom>(dom: &D, it: &Item<Nd<D>>, axis: Axis, out: &mut Vec<Item<Nd<D>>>) {
    match it {
        Item::Doc => {
            let mut tops: Vec<Nd<D>> = Vec::new();
            dom.document_children(&mut tops);
            match axis {
                Axis::Child => out.extend(tops.into_iter().map(Item::El)),
                Axis::Descendant | Axis::DescendantOrSelf => {
                    if axis == Axis::DescendantOrSelf {
                        out.push(Item::Doc);
                    }
                    for t in tops {
                        out.push(Item::El(t.clone()));
                        descendants(dom, &t, out);
                    }
                }
                Axis::SelfAxis | Axis::AncestorOrSelf => out.push(Item::Doc),
                _ => {}
            }
        }
        Item::Attr { owner, .. } | Item::Ns { owner_node: owner, .. } => match axis {
            Axis::SelfAxis | Axis::DescendantOrSelf => out.push(it.clone()),
            Axis::Parent => out.push(Item::El(owner.clone())),
            Axis::Ancestor | Axis::AncestorOrSelf => {
                if axis == Axis::AncestorOrSelf {
                    out.push(it.clone());
                }
                let mut cur = Some(owner.clone());
                while let Some(el) = cur {
                    cur = dom.parent(&el);
                    out.push(Item::El(el));
                }
                out.push(Item::Doc);
            }
            Axis::Following => axis_items(dom, &Item::El(owner.clone()), Axis::Following, out),
            Axis::Preceding => {
                let target = dom.node_key(owner);
                let mut excluded: HashSet<usize> = HashSet::new();
                excluded.insert(target);
                let mut p = dom.parent(owner);
                while let Some(anc) = p {
                    excluded.insert(dom.node_key(&anc));
                    p = dom.parent(&anc);
                }
                let start_len = out.len();
                for el in all_doc_elements(dom) {
                    let k = dom.node_key(&el);
                    if k == target {
                        break;
                    }
                    if !excluded.contains(&k) {
                        out.push(Item::El(el));
                    }
                }
                out[start_len..].reverse();
            }
            _ => {}
        },
        Item::El(n) => match axis {
            Axis::Child => {
                let mut ch: Vec<Nd<D>> = Vec::new();
                dom.children(n, &mut ch);
                out.extend(ch.into_iter().map(Item::El));
            }
            Axis::Descendant => descendants(dom, n, out),
            Axis::DescendantOrSelf => {
                out.push(it.clone());
                descendants(dom, n, out);
            }
            Axis::SelfAxis => out.push(it.clone()),
            Axis::Parent => out.push(match dom.parent(n) {
                Some(p) => Item::El(p),
                None => Item::Doc,
            }),
            Axis::Ancestor | Axis::AncestorOrSelf => {
                if axis == Axis::AncestorOrSelf {
                    out.push(it.clone());
                }
                let mut cur = dom.parent(n);
                while let Some(p) = cur {
                    cur = dom.parent(&p);
                    out.push(Item::El(p));
                }
                out.push(Item::Doc);
            }
            Axis::Following => {
                let mut cur = Some(n.clone());
                while let Some(c) = cur {
                    let mut sib = dom.next_sibling(&c);
                    while let Some(s) = sib {
                        out.push(Item::El(s.clone()));
                        descendants(dom, &s, out);
                        sib = dom.next_sibling(&s);
                    }
                    cur = dom.parent(&c);
                }
            }
            Axis::FollowingSibling => {
                let mut cur = dom.next_sibling(n);
                while let Some(s) = cur {
                    cur = dom.next_sibling(&s);
                    out.push(Item::El(s));
                }
            }
            Axis::Preceding => {
                let target = dom.node_key(n);
                let mut ancestors: HashSet<usize> = HashSet::new();
                let mut p = dom.parent(n);
                while let Some(anc) = p {
                    ancestors.insert(dom.node_key(&anc));
                    p = dom.parent(&anc);
                }
                let start_len = out.len();
                for el in all_doc_elements(dom) {
                    let k = dom.node_key(&el);
                    if k == target {
                        break;
                    }
                    if !ancestors.contains(&k) {
                        out.push(Item::El(el));
                    }
                }
                // Reverse so predicates see reverse document order (`preceding::*[1]` is nearest).
                out[start_len..].reverse();
            }
            Axis::PrecedingSibling => {
                let mut cur = dom.prev_sibling(n);
                while let Some(s) = cur {
                    cur = dom.prev_sibling(&s);
                    out.push(Item::El(s));
                }
            }
            Axis::Namespace => {
                let owner = dom.node_key(n);
                for (prefix, uri) in in_scope_namespaces(dom, n) {
                    out.push(Item::Ns { owner, owner_node: n.clone(), prefix, uri });
                }
            }
            Axis::Attribute => {
                let owner_key = dom.node_key(n);
                let mut attrs = Vec::new();
                dom.attrs(n, &mut attrs);
                for (name, value) in attrs {
                    if name == "xmlns" || name.starts_with("xmlns:") {
                        continue;
                    }
                    out.push(Item::Attr { owner: n.clone(), owner_key, name, value });
                }
            }
        },
    }
}

fn name_matches(dom_is_xml: bool, have: &str, want: &str) -> bool {
    let eq = |a: &str, b: &str| if dom_is_xml { a == b } else { a.eq_ignore_ascii_case(b) };
    if let Some(pfx) = want.strip_suffix(":*") {
        have.split_once(':').map_or(false, |(p, _)| eq(p, pfx))
    } else {
        eq(have, want)
    }
}

fn test_ok<D: Dom>(dom: &D, it: &Item<Nd<D>>, test: &Test, axis: Axis) -> bool {
    let xml = dom.is_xml();
    match (test, it) {
        (Test::Node, _) => true,
        (Test::Any, Item::Attr { .. }) => axis == Axis::Attribute,
        (Test::Any, Item::Ns { .. }) => axis == Axis::Namespace,
        (Test::Any, Item::El(_)) => !matches!(axis, Axis::Attribute | Axis::Namespace),
        (Test::Name(want), Item::El(n)) => dom.name(n).map_or(false, |have| name_matches(xml, &have, want)),
        (Test::Name(want), Item::Attr { name, .. }) => {
            (axis == Axis::Attribute || axis == Axis::SelfAxis) && name_matches(xml, name, want)
        }
        (Test::Name(want), Item::Ns { prefix, .. }) => prefix == want,
        _ => false,
    }
}

fn eval_step<D: Dom>(
    dom: &D,
    input: &[Item<Nd<D>>],
    step: &Step,
    budget: &mut EvalBudget<Nd<D>>,
) -> Result<Vec<Item<Nd<D>>>, String> {
    if step.preds.is_empty() && matches!(step.axis, Axis::Descendant | Axis::DescendantOrSelf) {
        let mut out: Vec<Item<Nd<D>>> = Vec::new();
        let mut seen: HashSet<ItemKey> = HashSet::new();
        let mut expanded: HashSet<usize> = HashSet::new();
        let mut doc_expanded = false;
        let mut stack: Vec<Nd<D>> = Vec::new();
        let mut tmp: Vec<Nd<D>> = Vec::new();
        for it in input {
            budget.charge(1)?;
            match it {
                Item::Doc => {
                    if step.axis == Axis::DescendantOrSelf
                        && test_ok(dom, &Item::Doc, &step.test, step.axis)
                        && seen.insert(ItemKey::Doc)
                    {
                        out.push(Item::Doc);
                    }
                    if !doc_expanded {
                        doc_expanded = true;
                        tmp.clear();
                        dom.document_children(&mut tmp);
                        stack.extend(tmp.drain(..).rev());
                    }
                }
                Item::Attr { .. } | Item::Ns { .. } => {
                    if step.axis == Axis::DescendantOrSelf
                        && test_ok(dom, it, &step.test, step.axis)
                        && seen.insert(key_of(dom, it))
                    {
                        out.push(it.clone());
                    }
                }
                Item::El(n) => {
                    let nk = dom.node_key(n);
                    if step.axis == Axis::DescendantOrSelf
                        && test_ok(dom, it, &step.test, step.axis)
                        && seen.insert(ItemKey::El(nk))
                    {
                        out.push(it.clone());
                    }
                    if expanded.insert(nk) {
                        tmp.clear();
                        dom.children(n, &mut tmp);
                        stack.extend(tmp.drain(..).rev());
                    }
                }
            }
            while let Some(x) = stack.pop() {
                budget.charge(1)?;
                let k = dom.node_key(&x);
                let item = Item::El(x.clone());
                if test_ok(dom, &item, &step.test, step.axis) && seen.insert(ItemKey::El(k)) {
                    out.push(item);
                }
                if expanded.insert(k) {
                    tmp.clear();
                    dom.children(&x, &mut tmp);
                    stack.extend(tmp.drain(..).rev());
                }
            }
        }
        return Ok(out);
    }
    let mut out: Vec<Item<Nd<D>>> = Vec::new();
    let mut seen: HashSet<ItemKey> = HashSet::new();
    for it in input {
        let mut cand: Vec<Item<Nd<D>>> = Vec::new();
        axis_items(dom, it, step.axis, &mut cand);
        budget.charge(cand.len().max(1))?;
        cand.retain(|c| test_ok(dom, c, &step.test, step.axis));
        for pred in &step.preds {
            cand = apply_pred(dom, cand, pred, budget)?;
        }
        if step.axis == Axis::Preceding {
            cand.reverse();
        }
        for c in cand {
            if seen.insert(key_of(dom, &c)) {
                out.push(c);
            }
        }
    }
    Ok(out)
}

fn apply_pred<D: Dom>(
    dom: &D,
    cand: Vec<Item<Nd<D>>>,
    pred: &Expr,
    budget: &mut EvalBudget<Nd<D>>,
) -> Result<Vec<Item<Nd<D>>>, String> {
    let size = cand.len();
    let mut out = Vec::with_capacity(size);
    for (i, c) in cand.into_iter().enumerate() {
        let cx = Cx {
            item: c.clone(),
            pos: i + 1,
            size,
        };
        let v = eval(dom, pred, &cx, budget)?;
        let keep = match &v {
            V::Num(n) => *n == (i + 1) as f64,
            other => to_bool(other),
        };
        if keep {
            out.push(c);
        }
    }
    Ok(out)
}

fn terminal_values<D: Dom>(dom: &D, input: &[Item<Nd<D>>], step: &Step) -> Vec<String> {
    let mut out = Vec::new();
    for it in input {
        if step.test == Test::Comment {
            match (it, step.axis) {
                (Item::Doc, Axis::Child) => out.extend(dom.doc_comments(false)),
                (Item::Doc, Axis::Descendant | Axis::DescendantOrSelf) => out.extend(dom.doc_comments(true)),
                (Item::El(n), Axis::Child) => out.extend(dom.comments(n, false)),
                (Item::El(n), Axis::Descendant | Axis::DescendantOrSelf) => out.extend(dom.comments(n, true)),
                (Item::El(n), Axis::Following | Axis::Preceding | Axis::FollowingSibling | Axis::PrecedingSibling | Axis::SelfAxis) => {
                    let mut els: Vec<Item<Nd<D>>> = Vec::new();
                    axis_items(dom, &Item::El(n.clone()), step.axis, &mut els);
                    if step.axis == Axis::Preceding {
                        els.reverse();
                    }
                    for item in els {
                        if let Item::El(e) = item {
                            out.extend(dom.comments(&e, false));
                        }
                    }
                }
                _ => {}
            }
            continue;
        }
        let n = match it {
            Item::El(n) => n,
            Item::Attr { owner, .. } | Item::Ns { owner_node: owner, .. }
                if matches!(step.axis, Axis::Following | Axis::Preceding) =>
            {
                let mut els: Vec<Item<Nd<D>>> = Vec::new();
                axis_items(dom, it, step.axis, &mut els);
                if step.axis == Axis::Preceding {
                    els.reverse();
                }
                for item in els {
                    if let Item::El(e) = item {
                        out.extend(dom.direct_texts(&e));
                    }
                }
                continue;
            }
            Item::Doc | Item::Attr { .. } | Item::Ns { .. } => continue,
        };
        if step.axis == Axis::Attribute {
            match &step.test {
                Test::Name(a) => {
                    if dom.is_xml() {
                        out.extend(dom.attr(n, a));
                    } else {
                        out.extend(dom.attr(n, a));
                    }
                }
                _ => {
                    let mut all = Vec::new();
                    dom.attrs(n, &mut all);
                    for (k, v) in all {
                        if k != "xmlns" && !k.starts_with("xmlns:") {
                            out.push(v);
                        }
                    }
                }
            }
        } else if matches!(step.axis, Axis::Following | Axis::Preceding | Axis::FollowingSibling | Axis::PrecedingSibling | Axis::SelfAxis) {
            let mut els: Vec<Item<Nd<D>>> = Vec::new();
            axis_items(dom, it, step.axis, &mut els);
            if step.axis == Axis::Preceding {
                els.reverse();
            }
            for item in els {
                if let Item::El(e) = item {
                    out.extend(dom.direct_texts(&e));
                }
            }
        } else {
            out.extend(dom.direct_texts(n));
            if step.axis != Axis::Child {
                let mut d = Vec::new();
                descendants(dom, n, &mut d);
                for x in d {
                    if let Item::El(e) = x {
                        out.extend(dom.direct_texts(&e));
                    }
                }
            }
        }
    }
    out
}

fn eval_steps<D: Dom>(
    dom: &D,
    mut cur: Vec<Item<Nd<D>>>,
    steps: &[Step],
    budget: &mut EvalBudget<Nd<D>>,
) -> Result<V<Nd<D>>, String> {
    let last = steps.len().saturating_sub(1);
    for (i, step) in steps.iter().enumerate() {
        if i == last && step.is_terminal() {
            let vals = terminal_values(dom, &cur, step);
            budget.charge(vals.len())?;
            return Ok(V::Strings(Rc::new(vals)));
        }
        cur = eval_step(dom, &cur, step, budget)?;
    }
    Ok(V::Items(Rc::new(cur)))
}

// ---- value conversions -----------------------------------------------------------------------

fn fmt_num(f: f64) -> String {
    if f.is_nan() {
        "NaN".into()
    } else if f.is_infinite() {
        if f.is_sign_negative() {
            "-Infinity".into()
        } else {
            "Infinity".into()
        }
    } else if f.fract() == 0.0 && f.abs() < 1e15 {
        format!("{}", f as i64)
    } else if f.abs() >= 1e15 {
        let s = format!("{f:.14e}");
        let Some((mant, exp)) = s.split_once('e') else {
            return s;
        };
        let mant = mant.trim_end_matches('0').trim_end_matches('.');
        let (sign, digits) = if let Some(d) = exp.strip_prefix('-') {
            ('-', d)
        } else {
            ('+', exp.strip_prefix('+').unwrap_or(exp))
        };
        format!("{mant}e{sign}{digits:0>2}")
    } else {
        f.to_string()
    }
}

fn xpath_round(n: f64) -> f64 {
    if !n.is_finite() || n.fract() == 0.0 {
        return n;
    }
    if (-0.5..0.0).contains(&n) {
        return -0.0;
    }
    let r = (n + 0.5).floor();
    if r == 0.0 && n.is_sign_negative() {
        -0.0
    } else {
        r
    }
}

fn item_string<D: Dom>(dom: &D, it: &Item<Nd<D>>) -> String {
    match it {
        Item::Doc => String::new(),
        Item::El(n) => dom.text(n),
        Item::Attr { value, .. } => value.clone(),
        Item::Ns { uri, .. } => uri.clone(),
    }
}

fn to_bool<N>(v: &V<N>) -> bool {
    match v {
        V::Items(i) => !i.is_empty(),
        V::Strings(s) => !s.is_empty(),
        V::Num(n) => *n != 0.0 && !n.is_nan(),
        V::Str(s) => !s.is_empty(),
        V::Bool(b) => *b,
    }
}

fn to_str<D: Dom>(dom: &D, v: &V<Nd<D>>) -> String {
    match v {
        V::Items(i) => i.first().map(|x| item_string(dom, x)).unwrap_or_default(),
        V::Strings(s) => s.first().cloned().unwrap_or_default(),
        V::Num(n) => fmt_num(*n),
        V::Str(s) => s.clone(),
        V::Bool(b) => b.to_string(),
    }
}

fn str_to_num(s: &str) -> f64 {
    s.trim().parse::<f64>().unwrap_or(f64::NAN)
}

fn to_num<D: Dom>(dom: &D, v: &V<Nd<D>>) -> f64 {
    match v {
        V::Num(n) => *n,
        V::Bool(b) => {
            if *b {
                1.0
            } else {
                0.0
            }
        }
        other => str_to_num(&to_str(dom, other)),
    }
}

/// String values of a set-like value, `None` for scalars.
fn set_strings<D: Dom>(dom: &D, v: &V<Nd<D>>) -> Option<Vec<String>> {
    match v {
        V::Items(i) => Some(i.iter().map(|x| item_string(dom, x)).collect()),
        V::Strings(s) => Some(s.as_ref().clone()),
        _ => None,
    }
}

fn cmp_num(op: BinOp, a: f64, b: f64) -> bool {
    match op {
        BinOp::Eq => a == b,
        BinOp::Ne => a != b,
        BinOp::Lt => a < b,
        BinOp::Le => a <= b,
        BinOp::Gt => a > b,
        BinOp::Ge => a >= b,
        _ => false,
    }
}

fn cmp_strs(op: BinOp, a: &str, b: &str) -> bool {
    match op {
        BinOp::Eq => a == b,
        BinOp::Ne => a != b,
        _ => cmp_num(op, str_to_num(a), str_to_num(b)),
    }
}

fn compare<D: Dom>(dom: &D, op: BinOp, a: &V<Nd<D>>, b: &V<Nd<D>>) -> bool {
    if matches!(a, V::Bool(_)) || matches!(b, V::Bool(_)) {
        let (x, y) = (to_bool(a), to_bool(b));
        return match op {
            BinOp::Eq => x == y,
            BinOp::Ne => x != y,
            _ => cmp_num(op, x as u8 as f64, y as u8 as f64),
        };
    }
    match (set_strings(dom, a), set_strings(dom, b)) {
        (Some(x), Some(y)) => x.iter().any(|p| y.iter().any(|q| cmp_strs(op, p, q))),
        (Some(x), None) => x.iter().any(|p| cmp_scalar(dom, op, p, b)),
        (None, Some(y)) => y.iter().any(|q| cmp_scalar_rev(dom, op, a, q)),
        (None, None) => match (a, b) {
            (V::Num(_), _) | (_, V::Num(_)) => cmp_num(op, to_num(dom, a), to_num(dom, b)),
            _ => cmp_strs(op, &to_str(dom, a), &to_str(dom, b)),
        },
    }
}

/// `item_string <op> scalar`
fn cmp_scalar<D: Dom>(dom: &D, op: BinOp, item: &str, scalar: &V<Nd<D>>) -> bool {
    match scalar {
        V::Num(n) => cmp_num(op, str_to_num(item), *n),
        other => cmp_strs(op, item, &to_str(dom, other)),
    }
}

/// `scalar <op> item_string`
fn cmp_scalar_rev<D: Dom>(dom: &D, op: BinOp, scalar: &V<Nd<D>>, item: &str) -> bool {
    match scalar {
        V::Num(n) => cmp_num(op, *n, str_to_num(item)),
        other => cmp_strs(op, &to_str(dom, other), item),
    }
}

// ---- expressions -----------------------------------------------------------------------------

fn eval<D: Dom>(
    dom: &D,
    e: &Expr,
    cx: &Cx<Nd<D>>,
    budget: &mut EvalBudget<Nd<D>>,
) -> Result<V<Nd<D>>, String> {
    budget.charge(1)?;
    match e {
        Expr::Literal(s) => Ok(V::Str(s.clone())),
        Expr::Number(n) => Ok(V::Num(*n)),
        Expr::Neg(inner) => {
            let v = eval(dom, inner, cx, budget)?;
            Ok(V::Num(-to_num(dom, &v)))
        }
        Expr::Path { start, steps } => match start {
            Start::Root => {
                // Root-anchored paths do not depend on the context node, so caching avoids O(n^2) re-walks in predicates.
                let key = e as *const Expr as usize;
                if let Some(cached) = budget.root_cache.get(&key) {
                    return Ok(cached.clone());
                }
                let res = eval_steps(dom, vec![Item::Doc], steps, budget)?;
                budget.root_cache.insert(key, res.clone());
                Ok(res)
            }
            Start::Context => eval_steps(dom, vec![cx.item.clone()], steps, budget),
            Start::Expr(base, preds) => {
                let mut items = match eval(dom, base, cx, budget)? {
                    V::Items(i) => Rc::unwrap_or_clone(i),
                    _ => return Err("a path step can only be applied to a node-set".into()),
                };
                for p in preds {
                    items = apply_pred(dom, items, p, budget)?;
                }
                eval_steps(dom, items, steps, budget)
            }
        },
        Expr::Binary(op, a, b) => match op {
            BinOp::Or => {
                let l = eval(dom, a, cx, budget)?;
                if to_bool(&l) {
                    return Ok(V::Bool(true));
                }
                Ok(V::Bool(to_bool(&eval(dom, b, cx, budget)?)))
            }
            BinOp::And => {
                let l = eval(dom, a, cx, budget)?;
                if !to_bool(&l) {
                    return Ok(V::Bool(false));
                }
                Ok(V::Bool(to_bool(&eval(dom, b, cx, budget)?)))
            }
            BinOp::Eq | BinOp::Ne | BinOp::Lt | BinOp::Le | BinOp::Gt | BinOp::Ge => {
                let (l, r) = (eval(dom, a, cx, budget)?, eval(dom, b, cx, budget)?);
                Ok(V::Bool(compare(dom, *op, &l, &r)))
            }
            BinOp::Add | BinOp::Sub | BinOp::Mul | BinOp::Div | BinOp::Mod => {
                let (l, r) = (eval(dom, a, cx, budget)?, eval(dom, b, cx, budget)?);
                let (x, y) = (to_num(dom, &l), to_num(dom, &r));
                Ok(V::Num(match op {
                    BinOp::Add => x + y,
                    BinOp::Sub => x - y,
                    BinOp::Mul => x * y,
                    BinOp::Div => x / y,
                    _ => x % y,
                }))
            }
            BinOp::Union => {
                let (l, r) = (eval(dom, a, cx, budget)?, eval(dom, b, cx, budget)?);
                match (l, r) {
                    (V::Items(x), V::Items(y)) => {
                        let mut x = Rc::unwrap_or_clone(x);
                        let y = Rc::unwrap_or_clone(y);
                        let mut seen: HashSet<ItemKey> =
                            x.iter().map(|i| key_of(dom, i)).collect();
                        for i in y {
                            if seen.insert(key_of(dom, &i)) {
                                x.push(i);
                            }
                        }
                        Ok(V::Items(Rc::new(x)))
                    }
                    (V::Strings(x), V::Strings(y)) => {
                        let mut x = Rc::unwrap_or_clone(x);
                        x.extend(y.iter().cloned());
                        Ok(V::Strings(Rc::new(x)))
                    }
                    _ => Err("`|` needs two node-sets (or two attribute/text sets)".into()),
                }
            }
        },
        Expr::Func(name, args) => call(dom, name, args, cx, budget),
    }
}

fn arg<'a>(name: &str, args: &'a [Expr], i: usize) -> Result<&'a Expr, String> {
    args.get(i)
        .ok_or_else(|| format!("{name}() is missing argument {}", i + 1))
}

/// Value of the optional first argument, defaulting to the context node.
fn arg_or_ctx<D: Dom>(
    dom: &D,
    name: &str,
    args: &[Expr],
    cx: &Cx<Nd<D>>,
    budget: &mut EvalBudget<Nd<D>>,
) -> Result<V<Nd<D>>, String> {
    let _ = name;
    match args.first() {
        Some(a) => eval(dom, a, cx, budget),
        None => Ok(V::Items(Rc::new(vec![cx.item.clone()]))),
    }
}

fn eval_str<D: Dom>(
    dom: &D,
    name: &str,
    args: &[Expr],
    i: usize,
    cx: &Cx<Nd<D>>,
    budget: &mut EvalBudget<Nd<D>>,
) -> Result<String, String> {
    Ok(to_str(dom, &eval(dom, arg(name, args, i)?, cx, budget)?))
}

fn call<D: Dom>(
    dom: &D,
    name: &str,
    args: &[Expr],
    cx: &Cx<Nd<D>>,
    budget: &mut EvalBudget<Nd<D>>,
) -> Result<V<Nd<D>>, String> {
    Ok(match name {
        "position" => V::Num(cx.pos as f64),
        "last" => V::Num(cx.size as f64),
        "true" => V::Bool(true),
        "false" => V::Bool(false),
        "not" => V::Bool(!to_bool(&eval(dom, arg(name, args, 0)?, cx, budget)?)),
        "boolean" => V::Bool(to_bool(&eval(dom, arg(name, args, 0)?, cx, budget)?)),
        "count" => match eval(dom, arg(name, args, 0)?, cx, budget)? {
            V::Items(i) => V::Num(i.len() as f64),
            V::Strings(s) => V::Num(s.len() as f64),
            _ => return Err("count() needs a node-set".into()),
        },
        "string" => V::Str(to_str(dom, &arg_or_ctx(dom, name, args, cx, budget)?)),
        "number" => V::Num(to_num(dom, &arg_or_ctx(dom, name, args, cx, budget)?)),
        "string-length" => V::Num(
            to_str(dom, &arg_or_ctx(dom, name, args, cx, budget)?)
                .chars()
                .count() as f64,
        ),
        "normalize-space" => {
            let t = to_str(dom, &arg_or_ctx(dom, name, args, cx, budget)?);
            V::Str(t.split_whitespace().collect::<Vec<_>>().join(" "))
        }
        "lower-case" => V::Str(eval_str(dom, name, args, 0, cx, budget)?.to_lowercase()),
        "upper-case" => V::Str(eval_str(dom, name, args, 0, cx, budget)?.to_uppercase()),
        "contains" => {
            let (a, b) = (eval_str(dom, name, args, 0, cx, budget)?, eval_str(dom, name, args, 1, cx, budget)?);
            V::Bool(a.contains(b.as_str()))
        }
        "starts-with" => {
            let (a, b) = (eval_str(dom, name, args, 0, cx, budget)?, eval_str(dom, name, args, 1, cx, budget)?);
            V::Bool(a.starts_with(b.as_str()))
        }
        "ends-with" => {
            let (a, b) = (eval_str(dom, name, args, 0, cx, budget)?, eval_str(dom, name, args, 1, cx, budget)?);
            V::Bool(a.ends_with(b.as_str()))
        }
        "substring" => {
            if args.len() > 3 {
                return Err("substring() takes 2 or 3 arguments".into());
            }
            let src = eval_str(dom, name, args, 0, cx, budget)?;
            let start = xpath_round(to_num(dom, &eval(dom, arg(name, args, 1)?, cx, budget)?));
            if let Some(len_arg) = args.get(2) {
                let len = xpath_round(to_num(dom, &eval(dom, len_arg, cx, budget)?));
                let end = start + len;
                V::Str(
                    src.chars()
                        .enumerate()
                        .filter(|&(i, _)| {
                            let p = (i + 1) as f64;
                            p >= start && p < end
                        })
                        .map(|(_, c)| c)
                        .collect(),
                )
            } else {
                V::Str(
                    src.chars()
                        .enumerate()
                        .filter(|&(i, _)| ((i + 1) as f64) >= start)
                        .map(|(_, c)| c)
                        .collect(),
                )
            }
        }
        "lang" => {
            let want = eval_str(dom, name, args, 0, cx, budget)?.to_ascii_lowercase();
            let mut found = None;
            let mut cur = match &cx.item {
                Item::El(n) => Some(n.clone()),
                Item::Attr { owner, .. } | Item::Ns { owner_node: owner, .. } => Some(owner.clone()),
                Item::Doc => None,
            };
            while let Some(n) = cur {
                if let Some(v) = dom.attr(&n, "xml:lang").or_else(|| dom.attr(&n, "lang")) {
                    found = Some(v.to_ascii_lowercase());
                    break;
                }
                cur = dom.parent(&n);
            }
            let ok = found.map_or(false, |have| {
                have == want
                    || (have.starts_with(want.as_str())
                        && have.as_bytes().get(want.len()) == Some(&b'-'))
            });
            V::Bool(ok)
        }
        "id" => {
            if args.len() != 1 {
                return Err("id() takes 1 argument".into());
            }
            let raw_strs: Vec<String> = match eval(dom, arg(name, args, 0)?, cx, budget)? {
                V::Items(items) => items.iter().map(|it| item_string(dom, it)).collect(),
                V::Strings(strs) => strs.as_ref().clone(),
                other => vec![to_str(dom, &other)],
            };
            let mut want_ids: Vec<String> = Vec::new();
            let mut want_set: HashSet<String> = HashSet::new();
            for raw in raw_strs {
                for tok in raw.split_whitespace() {
                    if !tok.is_empty() && want_set.insert(tok.to_string()) {
                        want_ids.push(tok.to_string());
                    }
                }
            }
            if want_set.is_empty() {
                V::Items(Rc::new(Vec::new()))
            } else {
                let all = all_doc_elements(dom);
                budget.charge(all.len())?;
                let mut claimed: HashSet<String> = HashSet::new();
                let mut found: Vec<Item<Nd<D>>> = Vec::new();
                for el in all {
                    if let Some(id_val) = dom.attr(&el, "id") {
                        if want_set.contains(&id_val) && claimed.insert(id_val) {
                            found.push(Item::El(el));
                        }
                    }
                }
                V::Items(Rc::new(found))
            }
        }
        "substring-before" => {
            let (a, b) = (eval_str(dom, name, args, 0, cx, budget)?, eval_str(dom, name, args, 1, cx, budget)?);
            V::Str(
                a.find(b.as_str())
                    .map(|p| a[..p].to_string())
                    .unwrap_or_default(),
            )
        }
        "substring-after" => {
            let (a, b) = (eval_str(dom, name, args, 0, cx, budget)?, eval_str(dom, name, args, 1, cx, budget)?);
            V::Str(
                a.find(b.as_str())
                    .map(|p| a[p + b.len()..].to_string())
                    .unwrap_or_default(),
            )
        }
        "concat" => {
            let mut out = String::new();
            for i in 0..args.len() {
                out.push_str(&eval_str(dom, name, args, i, cx, budget)?);
            }
            V::Str(out)
        }
        "translate" => {
            let (src, from, to) = (
                eval_str(dom, name, args, 0, cx, budget)?,
                eval_str(dom, name, args, 1, cx, budget)?,
                eval_str(dom, name, args, 2, cx, budget)?,
            );
            let (from, to): (Vec<char>, Vec<char>) = (from.chars().collect(), to.chars().collect());
            V::Str(
                src.chars()
                    .filter_map(|c| match from.iter().position(|f| *f == c) {
                        Some(i) => to.get(i).copied(),
                        None => Some(c),
                    })
                    .collect(),
            )
        }
        "matches" => {
            let (text, pat) = (eval_str(dom, name, args, 0, cx, budget)?, eval_str(dom, name, args, 1, cx, budget)?);
            let re = regex::Regex::new(&pat).map_err(|e| format!("matches(): bad regex: {e}"))?;
            V::Bool(re.is_match(&text))
        }
        "sum" => match eval(dom, arg(name, args, 0)?, cx, budget)? {
            V::Items(i) => V::Num(i.iter().map(|x| str_to_num(&item_string(dom, x))).sum()),
            V::Strings(s) => V::Num(s.iter().map(|x| str_to_num(x)).sum()),
            _ => return Err("sum() needs a node-set".into()),
        },
        "floor" => V::Num(to_num(dom, &eval(dom, arg(name, args, 0)?, cx, budget)?).floor()),
        "ceiling" => V::Num(to_num(dom, &eval(dom, arg(name, args, 0)?, cx, budget)?).ceil()),
        "round" => V::Num(xpath_round(to_num(
            dom,
            &eval(dom, arg(name, args, 0)?, cx, budget)?,
        ))),
        "name" => {
            let v = arg_or_ctx(dom, name, args, cx, budget)?;
            let first = match &v {
                V::Items(i) => i.first().cloned(),
                _ => None,
            };
            let xml = dom.is_xml();
            match first {
                Some(Item::El(n)) => V::Str(
                    dom.name(&n)
                        .map(|c| if xml { c.into_owned() } else { c.to_lowercase() })
                        .unwrap_or_default(),
                ),
                Some(Item::Attr { name, .. }) => V::Str(name),
                Some(Item::Ns { prefix, .. }) => V::Str(prefix),
                _ => V::Str(String::new()),
            }
        }
        "local-name" => {
            let v = arg_or_ctx(dom, name, args, cx, budget)?;
            let first = match &v {
                V::Items(i) => i.first().cloned(),
                _ => None,
            };
            let xml = dom.is_xml();
            match first {
                Some(Item::El(n)) => {
                    let raw = dom
                        .name(&n)
                        .map(|c| if xml { c.into_owned() } else { c.to_lowercase() })
                        .unwrap_or_default();
                    let local = raw.rsplit(':').next().unwrap_or(raw.as_str()).to_string();
                    V::Str(local)
                }
                Some(Item::Attr { name, .. }) => {
                    let local = name.rsplit(':').next().unwrap_or(name.as_str()).to_string();
                    V::Str(local)
                }
                Some(Item::Ns { prefix, .. }) => V::Str(prefix),
                _ => V::Str(String::new()),
            }
        }
        "namespace-uri" => {
            let v = arg_or_ctx(dom, name, args, cx, budget)?;
            let first = match &v {
                V::Items(i) => i.first().cloned(),
                _ => None,
            };
            match first {
                Some(Item::El(n)) => {
                    let raw = dom.name(&n).map(|c| c.into_owned()).unwrap_or_default();
                    let uri = match raw.split_once(':') {
                        Some((pfx, _)) => {
                            if pfx.eq_ignore_ascii_case("xml") {
                                Some("http://www.w3.org/XML/1998/namespace".to_string())
                            } else {
                                let attr_name = format!("xmlns:{pfx}");
                                let mut found = None;
                                let mut cur = Some(n);
                                while let Some(el) = cur {
                                    if let Some(u) = dom.attr(&el, &attr_name) {
                                        if !u.is_empty() {
                                            found = Some(u);
                                        }
                                        break;
                                    }
                                    cur = dom.parent(&el);
                                }
                                found
                            }
                        }
                        None => {
                            let mut found = None;
                            let mut cur = Some(n);
                            while let Some(el) = cur {
                                if let Some(u) = dom.attr(&el, "xmlns") {
                                    if !u.is_empty() {
                                        found = Some(u);
                                    }
                                    break;
                                }
                                cur = dom.parent(&el);
                            }
                            found
                        }
                    };
                    V::Str(uri.unwrap_or_default())
                }
                Some(Item::Attr { owner, name, .. }) => {
                    let uri = match name.split_once(':') {
                        Some((pfx, _)) => {
                            if pfx == "xml" {
                                Some("http://www.w3.org/XML/1998/namespace".to_string())
                            } else {
                                let attr_name = format!("xmlns:{pfx}");
                                let mut found = None;
                                let mut cur = Some(owner);
                                while let Some(el) = cur {
                                    if let Some(u) = dom.attr(&el, &attr_name) {
                                        if !u.is_empty() {
                                            found = Some(u);
                                        }
                                        break;
                                    }
                                    cur = dom.parent(&el);
                                }
                                found
                            }
                        }
                        None => None,
                    };
                    V::Str(uri.unwrap_or_default())
                }
                _ => V::Str(String::new()),
            }
        }
        other => return Err(format!("unsupported XPath function {other}()")),
    })
}
