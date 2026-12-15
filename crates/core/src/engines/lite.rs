//! `lite` engine: our own zero-copy tokenizer + arena DOM. No html5ever, no allocation per node
//! (names, attributes and text are slices of the input). CSS and XPath are supported.
//!
//! Trade-off: tree construction follows the common HTML rules (void elements, implied end tags for
//! `p/li/dt/dd/tr/td/th/option/...`) but is not the full HTML5 algorithm (no foster parenting, no adoption agency).
use crate::dom::{meta_doc_opts, wrap_fragment_html, Dom, Walk, FRAG_ATTR};
use crate::engine::Engine;
use crate::error::Result;
use crate::exec::Session;
use crate::ir::Expr;
use crate::markup::arena::{Doc, Kind, NIL};
use crate::markup::css::{class_has_token, ElemView, Selector};
use crate::markup::events::is_void;
use crate::markup::tag::TagId;
use crate::markup::{entities, tokenizer};
use crate::plan::Plan;
use crate::value::Value;
use std::borrow::Cow;
use std::collections::HashSet;

/// A parsed document borrowing the source text.
pub struct LiteDoc<'a> {
    doc: Doc<'a>,
    frag_root: Option<u32>,
}

impl<'a> LiteDoc<'a> {
    pub fn parse(src: &'a str) -> Self {
        LiteDoc { doc: Doc::parse(src), frag_root: None }
    }
    pub(crate) fn parse_with_scripting(src: &'a str, scripting_enabled: bool, is_fragment: bool) -> Self {
        let doc = Doc::parse_with_scripting(src, scripting_enabled);
        let frag_root = if is_fragment {
            (1..doc.nodes.len()).find(|&idx| match doc.nodes[idx].kind {
                Kind::Element { attrs, .. } => tokenizer::find_attr(attrs, FRAG_ATTR).is_some(),
                _ => false,
            }).map(|i| i as u32)
        } else {
            None
        };
        LiteDoc { doc, frag_root }
    }
    pub fn parse_xml(src: &'a str) -> Self {
        LiteDoc { doc: Doc::parse_xml(src), frag_root: None }
    }
    pub fn dom(&self) -> LiteDom<'_, 'a> {
        LiteDom { doc: &self.doc, frag_root: self.frag_root }
    }
}

pub struct LiteDom<'d, 'a> {
    doc: &'d Doc<'a>,
    frag_root: Option<u32>,
}

/// An element seen through the CSS matcher.
#[derive(Clone, Copy)]
pub struct Elem<'d, 'a> {
    doc: &'d Doc<'a>,
    id: u32,
    /// the node a `select` started from (`:scope`); the document node `0` for "no particular element"
    scope: u32,
    frag_root: Option<u32>,
}

impl<'d, 'a> ElemView for Elem<'d, 'a> {
    fn is_scope(&self) -> bool {
        if self.id == self.scope {
            return true;
        }
        // a query over the whole document: `:scope` is the root element, as in browsers
        (matches!(self.doc.node(self.scope).kind, Kind::Document) || Some(self.scope) == self.frag_root)
            && self.parent().is_none()
    }

    fn name(&self) -> &str {
        match self.doc.node(self.id).kind {
            Kind::Element { name, .. } => name,
            _ => "",
        }
    }

    #[inline]
    fn tag_id(&self) -> Option<u8> {
        if self.doc.xml_mode {
            None
        } else {
            Some(self.doc.tags[self.id as usize])
        }
    }

    fn attr(&self, key: &str) -> Option<Cow<'_, str>> {
        match self.doc.node(self.id).kind {
            Kind::Element { attrs, .. } => {
                let raw = if self.doc.xml_mode {
                    tokenizer::find_attr_exact(attrs, key)
                } else {
                    tokenizer::find_attr(attrs, key)
                };
                raw.map(entities::decode_attr)
            }
            _ => None,
        }
    }

    fn has_attr(&self, key: &str) -> bool {
        match self.doc.node(self.id).kind {
            Kind::Element { attrs, .. } => {
                if self.doc.xml_mode {
                    tokenizer::find_attr_exact(attrs, key).is_some()
                } else {
                    tokenizer::find_attr(attrs, key).is_some()
                }
            }
            _ => false,
        }
    }

    fn parent(&self) -> Option<Self> {
        let p = self.doc.node(self.id).parent;
        if p == NIL || p == 0 || Some(p) == self.frag_root {
            None
        } else {
            Some(Elem { doc: self.doc, id: p, scope: self.scope, frag_root: self.frag_root })
        }
    }

    fn prev_sibling(&self) -> Option<Self> {
        let mut p = self.doc.node(self.id).prev;
        while p != NIL {
            if self.doc.is_element(p) {
                return Some(Elem { doc: self.doc, id: p, scope: self.scope, frag_root: self.frag_root });
            }
            p = self.doc.node(p).prev;
        }
        None
    }

    fn child_index(&self) -> usize {
        let mut n = 1;
        let mut p = self.doc.node(self.id).prev;
        while p != NIL {
            if self.doc.is_element(p) {
                n += 1;
            }
            p = self.doc.node(p).prev;
        }
        n
    }

    fn child_index_from_end(&self) -> usize {
        let mut n = 1;
        let mut p = self.doc.node(self.id).next;
        while p != NIL {
            if self.doc.is_element(p) {
                n += 1;
            }
            p = self.doc.node(p).next;
        }
        n
    }

    fn type_index(&self) -> usize {
        let me = self.name();
        let mut n = 1;
        let mut p = self.doc.node(self.id).prev;
        while p != NIL {
            if let Kind::Element { name, .. } = self.doc.node(p).kind {
                if name.eq_ignore_ascii_case(me) {
                    n += 1;
                }
            }
            p = self.doc.node(p).prev;
        }
        n
    }

    fn type_index_from_end(&self) -> usize {
        let me = self.name();
        let mut n = 1;
        let mut p = self.doc.node(self.id).next;
        while p != NIL {
            if let Kind::Element { name, .. } = self.doc.node(p).kind {
                if name.eq_ignore_ascii_case(me) {
                    n += 1;
                }
            }
            p = self.doc.node(p).next;
        }
        n
    }

    fn is_first_legend_of_parent(&self) -> bool {
        if !self.name().eq_ignore_ascii_case("legend") {
            return false;
        }
        let mut p = self.doc.node(self.id).prev;
        while p != NIL {
            if let Kind::Element { name, .. } = self.doc.node(p).kind {
                if name.eq_ignore_ascii_case("legend") {
                    return false;
                }
            }
            p = self.doc.node(p).prev;
        }
        true
    }

    fn is_last_child(&self) -> bool {
        let mut p = self.doc.node(self.id).next;
        while p != NIL {
            if self.doc.is_element(p) {
                return false;
            }
            p = self.doc.node(p).next;
        }
        true
    }

    fn has_no_children(&self) -> bool {
        self.doc.node(self.id).first_child == NIL
    }

    fn children(&self, out: &mut Vec<Self>) {
        let mut c = self.doc.node(self.id).first_child;
        while c != NIL {
            if self.doc.is_element(c) {
                out.push(Elem { doc: self.doc, id: c, scope: self.scope, frag_root: self.frag_root });
            }
            c = self.doc.node(c).next;
        }
    }

    fn next_sibling(&self) -> Option<Self> {
        let mut p = self.doc.node(self.id).next;
        while p != NIL {
            if self.doc.is_element(p) {
                return Some(Elem { doc: self.doc, id: p, scope: self.scope, frag_root: self.frag_root });
            }
            p = self.doc.node(p).next;
        }
        None
    }

    fn contains_text(&self, needle: &str) -> bool {
        let mut buf = String::new();
        LiteDom { doc: self.doc, frag_root: self.frag_root }.walk_text(self.id, &HashSet::new(), |s| buf.push_str(s));
        buf.contains(needle)
    }

    fn own_text(&self) -> String {
        LiteDom { doc: self.doc, frag_root: self.frag_root }.direct_texts(&self.id).concat()
    }

    fn full_text(&self) -> String {
        LiteDom { doc: self.doc, frag_root: self.frag_root }.text(&self.id)
    }
}

impl<'d, 'a> LiteDom<'d, 'a> {
    fn push_children(&self, id: u32, stack: &mut Vec<(u32, bool)>) {
        let mut ch: Vec<u32> = Vec::new();
        let mut c = self.doc.node(id).first_child;
        while c != NIL {
            ch.push(c);
            c = self.doc.node(c).next;
        }
        for c in ch.into_iter().rev() {
            stack.push((c, false));
        }
    }

    fn serialize(&self, id: u32, inner: bool, out: &mut String) {
        let mut stack: Vec<(u32, bool)> = Vec::new();
        if inner {
            self.push_children(id, &mut stack);
        } else {
            stack.push((id, false));
        }
        while let Some((n, closing)) = stack.pop() {
            let kind = self.doc.node(n).kind;
            if closing {
                if let Kind::Element { name, .. } = kind {
                    out.push_str("</");
                    out.push_str(name);
                    out.push('>');
                }
                continue;
            }
            match kind {
                Kind::Text { text, .. } => out.push_str(text),
                Kind::Element { name, attrs } => {
                    out.push('<');
                    out.push_str(name);
                    let a = attrs.trim();
                    if !a.is_empty() {
                        out.push(' ');
                        out.push_str(a);
                    }
                    out.push('>');
                    if is_void(name) {
                        continue;
                    }
                    stack.push((n, true));
                    self.push_children(n, &mut stack);
                }
                Kind::Document => {}
            }
        }
    }

    /// Text nodes below `root` in document order, skipping `<script>` and `<style>` descendant subtrees and emitting
    /// `decode: false` nodes (such as XML CDATA and direct rawtext children) verbatim.
    fn walk_text<F: FnMut(&str)>(&self, root: u32, skip: &HashSet<usize>, mut f: F) {
        if skip.is_empty() && !self.doc.xml_mode {
            let mut idx = root as usize + 1;
            let end = self.doc.subtree_end(root);
            let tags = &self.doc.tags;
            let nodes = &self.doc.nodes;
            while idx < end {
                let t = tags[idx];
                if t == TagId::TEXT.0 {
                    if let Kind::Text { text, decode } = nodes[idx].kind {
                        if decode {
                            f(&entities::decode(text));
                        } else {
                            f(text);
                        }
                    }
                    idx += 1;
                } else if t == TagId::SCRIPT.0 || t == TagId::STYLE.0 {
                    idx = self.doc.subtree_end(idx as u32);
                } else {
                    idx += 1;
                }
            }
            return;
        }
        let mut cur = self.doc.next_preorder(root, root);
        while cur != NIL {
            match self.doc.node(cur).kind {
                Kind::Text { text, decode } => {
                    if decode {
                        f(&entities::decode(text));
                    } else {
                        f(text);
                    }
                }
                Kind::Element { name, .. } => {
                    if name.eq_ignore_ascii_case("script")
                        || name.eq_ignore_ascii_case("style")
                        || (!skip.is_empty() && skip.contains(&(cur as usize)))
                    {
                        cur = self.doc.next_after(cur, root);
                        continue;
                    }
                }
                Kind::Document => {}
            }
            cur = self.doc.next_preorder(cur, root);
        }
    }

    #[inline]
    fn text_cow(&self, node: u32) -> Cow<'a, str> {
        let n = self.doc.node(node);
        if n.first_child == NIL {
            return Cow::Borrowed("");
        }
        if n.first_child == n.last_child {
            if let Kind::Text { text, decode } = self.doc.node(n.first_child).kind {
                return if decode {
                    entities::decode(text)
                } else {
                    Cow::Borrowed(text)
                };
            }
        }
        let mut out = String::new();
        self.walk_text(node, &HashSet::new(), |s| out.push_str(s));
        Cow::Owned(out)
    }

    #[inline]
    fn attr_cow(&self, node: u32, name: &str) -> Option<Cow<'a, str>> {
        match self.doc.node(node).kind {
            Kind::Element { attrs, .. } => tokenizer::find_attr(attrs, name).map(entities::decode_attr),
            _ => None,
        }
    }

    #[inline]
    fn select_visit(&self, root: u32, sel: &Selector, mut on_match: impl FnMut(u32) -> bool) {
        let start = root as usize + 1;
        let end = self.doc.subtree_end(root);
        if start >= end {
            return;
        }
        let tags = &self.doc.tags;
        let nodes = &self.doc.nodes;
        let req_attrs = sel.requires_attrs();
        if !self.doc.xml_mode {
            if let Some(tid) = sel.single_tag() {
                for off in memchr::memchr_iter(tid.0, &tags[start..end]) {
                    let id = (start + off) as u32;
                    if req_attrs {
                        if let Kind::Element { attrs, .. } = nodes[id as usize].kind {
                            if attrs.is_empty() {
                                continue;
                            }
                        }
                    }
                    if sel.matches(&Elem { doc: self.doc, id, scope: root, frag_root: self.frag_root }) && on_match(id) {
                        return;
                    }
                }
                return;
            }
            if let Some(bloom) = sel.tag_bloom() {
                for idx in start..end {
                    let t = tags[idx];
                    if t < TagId::UNKNOWN.0 || (bloom & TagId(t).bloom_bit()) == 0 {
                        continue;
                    }
                    if req_attrs {
                        if let Kind::Element { attrs, .. } = nodes[idx].kind {
                            if attrs.is_empty() {
                                continue;
                            }
                        }
                    }
                    let id = idx as u32;
                    if sel.matches(&Elem { doc: self.doc, id, scope: root, frag_root: self.frag_root }) && on_match(id) {
                        return;
                    }
                }
                return;
            }
            for idx in start..end {
                let t = tags[idx];
                if t < TagId::UNKNOWN.0 {
                    continue;
                }
                if let Kind::Element { name, attrs } = nodes[idx].kind {
                    if req_attrs && attrs.is_empty() {
                        continue;
                    }
                    let id = idx as u32;
                    if sel.may_match_tag_with_id(Some(TagId(t)), name)
                        && sel.matches(&Elem { doc: self.doc, id, scope: root, frag_root: self.frag_root })
                        && on_match(id)
                    {
                        return;
                    }
                }
            }
            return;
        }
        for idx in start..end {
            if tags[idx] < TagId::UNKNOWN.0 {
                continue;
            }
            if let Kind::Element { name, attrs } = nodes[idx].kind {
                if req_attrs && attrs.is_empty() {
                    continue;
                }
                let id = idx as u32;
                if sel.may_match_tag(name)
                    && sel.matches(&Elem { doc: self.doc, id, scope: root, frag_root: self.frag_root })
                    && on_match(id)
                {
                    return;
                }
            }
        }
    }

    fn elem_children(&self, id: u32, out: &mut Vec<u32>) {
        let mut c = self.doc.node(id).first_child;
        while c != NIL {
            if self.doc.is_element(c) {
                out.push(c);
            }
            c = self.doc.node(c).next;
        }
    }
}

impl<'d, 'a> Dom for LiteDom<'d, 'a> {
    type Node = u32;
    type Sel = Selector;
    const NAME: &'static str = "lite";
    const XPATH: bool = true;

    fn is_xml(&self) -> bool {
        self.doc.xml_mode
    }

    fn compile_css(src: &str) -> std::result::Result<Selector, String> {
        Selector::parse(src)
    }

    fn root(&self) -> u32 {
        self.frag_root.unwrap_or(0)
    }

    fn select(&self, node: &u32, sel: &Selector, first_only: bool, out: &mut Vec<u32>) {
        self.select_visit(*node, sel, |id| {
            out.push(id);
            first_only
        });
    }

    fn select_first(&self, node: &u32, sel: &Selector) -> Option<u32> {
        let mut hit = None;
        self.select_visit(*node, sel, |id| {
            hit = Some(id);
            true
        });
        hit
    }

    const MULTI_SELECT: bool = true;

    fn distill(&self, node: &u32, keep: usize, max_text: usize, max_chars: usize) -> Option<String> {
        let opts = crate::markup::distill::DistillOptions { keep, max_text, max_chars };
        Some(crate::markup::distill::distill_node(self.doc, *node, &opts))
    }

    fn matches_sel(&self, node: &u32, sel: &Selector) -> bool {
        sel.matches(&Elem { doc: self.doc, id: *node, scope: *node, frag_root: self.frag_root })
    }
    const SCOPE: bool = true;

    /// One walk of the subtree for all selectors, no allocation. `id` / `class` of an element are read once and feed
    /// the cheap `may_match` pre-filter of every selector; the walk ends as soon as every selector that only wants
    /// its first match has found it.
    fn select_multi(&self, node: &u32, sels: &[&Selector], first_only: &[bool], out: &mut [Vec<u32>]) {
        let n = sels.len();
        if n > 64 {
            for k in 0..n {
                self.select(node, sels[k], first_only[k], &mut out[k]);
            }
            return;
        }
        let root = *node;
        let start = root as usize + 1;
        let end = self.doc.subtree_end(root);
        if start >= end {
            return;
        }
        // bit k set = selector k still collects
        let mut active: u64 = if n == 64 { u64::MAX } else { (1u64 << n) - 1 };
        // For class-only groups the tag filter cannot discard any element.
        // Decode the first class attribute once, including character references.
        if !self.doc.xml_mode && sels.iter().all(|s| s.pure_class().is_some()) {
            for idx in start..end {
                if active == 0 {
                    break;
                }
                if self.doc.tags[idx] < TagId::UNKNOWN.0 {
                    continue;
                }
                let Some(classes) = self.attr_cow(idx as u32, "class") else { continue };
                let mut bits = active;
                while bits != 0 {
                    let k = bits.trailing_zeros() as usize;
                    bits &= bits - 1;
                    if sels[k].pure_class().is_some_and(|class| class_has_token(&classes, class)) {
                        out[k].push(idx as u32);
                        if first_only[k] {
                            active &= !(1u64 << k);
                        }
                    }
                }
            }
            return;
        }
        let want_id = sels.iter().any(|s| s.hint_needs().0);
        let want_class = sels.iter().any(|s| s.hint_needs().1);
        let tags = &self.doc.tags;
        let nodes = &self.doc.nodes;
        let xml = self.doc.xml_mode;
        for idx in start..end {
            if active == 0 {
                break;
            }
            let t = tags[idx];
            if t < TagId::UNKNOWN.0 {
                continue;
            }
            if let Kind::Element { name, attrs } = nodes[idx].kind {
                let tid = if xml { None } else { Some(TagId(t)) };
                let mut candidates: u64 = 0;
                let mut bits = active;
                while bits != 0 {
                    let k = bits.trailing_zeros() as usize;
                    bits &= bits - 1;
                    if sels[k].may_match_tag_with_id(tid, name) {
                        candidates |= 1u64 << k;
                    }
                }
                if candidates != 0 {
                    let mut id: Option<&str> = None;
                    let mut class: Option<&str> = None;
                    if (want_id || want_class) && !attrs.is_empty() {
                        for (k, v) in tokenizer::attrs(attrs) {
                            // HTML5: the first occurrence of a duplicated attribute wins (as in `find_attr`)
                            if want_class && class.is_none() && k.len() == 5 && k.eq_ignore_ascii_case("class") {
                                class = Some(v.unwrap_or(""));
                                if !want_id || id.is_some() {
                                    break;
                                }
                            } else if want_id && id.is_none() && k.len() == 2 && k.eq_ignore_ascii_case("id") {
                                id = Some(v.unwrap_or(""));
                                if !want_class || class.is_some() {
                                    break;
                                }
                            }
                        }
                    }
                    let cur = idx as u32;
                    let view = Elem { doc: self.doc, id: cur, scope: root, frag_root: self.frag_root };
                    let mut cbits = candidates;
                    while cbits != 0 {
                        let k = cbits.trailing_zeros() as usize;
                        cbits &= cbits - 1;
                        let sel = sels[k];
                        if sel.matches_with_raw_id_class(&view, name, id, class) {
                            out[k].push(cur);
                            if first_only[k] {
                                active &= !(1u64 << k);
                            }
                        }
                    }
                }
            }
        }
    }

    fn text(&self, node: &u32) -> String {
        self.text_cow(*node).into_owned()
    }

    fn with_text<R>(&self, node: &u32, f: impl FnOnce(&str) -> R) -> R {
        let s = self.text_cow(*node);
        f(&s)
    }

    fn with_attr<R>(&self, node: &u32, name: &str, f: impl FnOnce(Option<&str>) -> R) -> R {
        let a = self.attr_cow(*node, name);
        f(a.as_deref())
    }

    fn text_parts(&self, node: &u32, skip: &HashSet<usize>, out: &mut Vec<String>) {
        self.walk_text(*node, skip, |s| out.push(s.to_owned()));
    }

    fn walk(&self, node: &u32, skip: &HashSet<usize>, f: &mut dyn FnMut(Walk<'_>)) -> bool {
        let root = *node;
        let mut cur = root;
        loop {
            let mut descended = false;
            match self.doc.node(cur).kind {
                Kind::Element { name, .. } => {
                    if cur == root || skip.is_empty() || !skip.contains(&(cur as usize)) {
                        let view = Elem { doc: self.doc, id: cur, scope: root, frag_root: self.frag_root };
                        let attr = |k: &str| view.attr(k).map(Cow::into_owned);
                        f(Walk::Open { name, attr: &attr });
                        let fc = self.doc.node(cur).first_child;
                        if fc != NIL {
                            cur = fc;
                            descended = true;
                        } else {
                            f(Walk::Close { name });
                        }
                    }
                }
                Kind::Text { text, decode } => {
                    if decode {
                        f(Walk::Text(&entities::decode(text)));
                    } else {
                        f(Walk::Text(text));
                    }
                }
                Kind::Document => {
                    let fc = self.doc.node(cur).first_child;
                    if fc != NIL {
                        cur = fc;
                        descended = true;
                    }
                }
            }
            if descended {
                continue;
            }
            loop {
                if cur == root {
                    return true;
                }
                let nx = self.doc.node(cur).next;
                if nx != NIL {
                    cur = nx;
                    break;
                }
                cur = self.doc.node(cur).parent;
                if let Kind::Element { name, .. } = self.doc.node(cur).kind {
                    f(Walk::Close { name });
                }
            }
        }
    }

    fn html(&self, node: &u32, inner: bool) -> String {
        let mut out = String::new();
        self.serialize(*node, inner, &mut out);
        out
    }

    fn attr(&self, node: &u32, name: &str) -> Option<String> {
        Elem { doc: self.doc, id: *node, scope: 0, frag_root: self.frag_root }
            .attr(name)
            .map(Cow::into_owned)
    }

    fn to_value(&self, node: &u32) -> Value {
        Value::Str(self.text(node))
    }

    fn node_key(&self, node: &u32) -> usize {
        *node as usize
    }

    fn parent(&self, node: &u32) -> Option<u32> {
        Elem { doc: self.doc, id: *node, scope: 0, frag_root: self.frag_root }
            .parent()
            .map(|e| e.id)
    }

    fn children(&self, node: &u32, out: &mut Vec<u32>) {
        self.elem_children(*node, out);
    }

    fn prev_sibling(&self, node: &u32) -> Option<u32> {
        Elem { doc: self.doc, id: *node, scope: 0, frag_root: self.frag_root }
            .prev_sibling()
            .map(|e| e.id)
    }

    fn next_sibling(&self, node: &u32) -> Option<u32> {
        let mut p = self.doc.node(*node).next;
        while p != NIL {
            if self.doc.is_element(p) {
                return Some(p);
            }
            p = self.doc.node(p).next;
        }
        None
    }

    fn name<'s>(&'s self, node: &u32) -> Option<Cow<'s, str>> {
        match self.doc.node(*node).kind {
            Kind::Element { name, .. } => Some(Cow::Borrowed(name)),
            _ => None,
        }
    }

    fn attrs(&self, node: &u32, out: &mut Vec<(String, String)>) {
        if let Kind::Element { attrs, .. } = self.doc.node(*node).kind {
            for (k, v) in tokenizer::attrs(attrs) {
                let key = if self.doc.xml_mode { k.to_string() } else { k.to_ascii_lowercase() };
                out.push((key, entities::decode_attr(v.unwrap_or("")).into_owned()));
            }
        }
    }

    fn direct_texts(&self, node: &u32) -> Vec<String> {
        let mut out = Vec::new();
        let mut c = self.doc.node(*node).first_child;
        while c != NIL {
            if let Kind::Text { text, decode } = self.doc.node(c).kind {
                out.push(if decode { entities::decode(text).into_owned() } else { text.to_string() });
            }
            c = self.doc.node(c).next;
        }
        out
    }

    fn document_children(&self, out: &mut Vec<u32>) {
        self.elem_children(self.root(), out);
    }

    fn comments(&self, node: &u32, deep: bool) -> Vec<String> {
        let base = self.doc.src.as_ptr() as usize;
        if *node == 0 {
            return tokenizer::scan_comments_in(self.doc.src, self.doc.xml_mode, deep, None);
        }
        let (tag_name, attrs) = match self.doc.node(*node).kind {
            Kind::Element { name, attrs } => (name, attrs),
            _ => return Vec::new(),
        };
        if !self.doc.xml_mode && is_void(tag_name) {
            return Vec::new();
        }
        let after_attrs = if attrs.is_empty() {
            tag_name.as_ptr() as usize - base + tag_name.len()
        } else {
            attrs.as_ptr() as usize - base + attrs.len()
        };
        let bytes = self.doc.src.as_bytes();
        let mut inner_start = after_attrs.min(bytes.len());
        while inner_start < bytes.len() && bytes[inner_start] != b'>' {
            inner_start += 1;
        }
        if inner_start > 0 && inner_start <= bytes.len() && bytes[inner_start - 1] == b'/' && self.doc.xml_mode {
            return Vec::new();
        }
        if inner_start < bytes.len() && bytes[inner_start] == b'>' {
            inner_start += 1;
        }
        if inner_start > self.doc.src.len() || !self.doc.src.is_char_boundary(inner_start) {
            return Vec::new();
        }
        let mut end_bound = self.doc.src.len();
        let nx = self.doc.next_after(*node, 0);
        if nx != NIL {
            let cand_off = match self.doc.node(nx).kind {
                Kind::Element { name, .. } => (name.as_ptr() as usize).saturating_sub(base + 1),
                Kind::Text { text, .. } => (text.as_ptr() as usize).saturating_sub(base),
                Kind::Document => end_bound,
            };
            if cand_off >= inner_start && cand_off <= end_bound && self.doc.src.is_char_boundary(cand_off) {
                end_bound = cand_off;
            }
        }
        tokenizer::scan_comments_in(&self.doc.src[inner_start..end_bound], self.doc.xml_mode, deep, Some(tag_name))
    }

    fn doc_comments(&self, deep: bool) -> Vec<String> {
        if let Some(fr) = self.frag_root {
            return self.comments(&fr, deep);
        }
        tokenizer::scan_comments_in(self.doc.src, self.doc.xml_mode, deep, None)
    }

    fn doctype(&self) -> Option<String> {
        if self.doc.xml_mode || self.frag_root.is_some() {
            None
        } else {
            tokenizer::extract_doctype(self.doc.src)
        }
    }
}

/// Compile an IR expression for the lite engine.
pub fn compile(ir: &Expr) -> Result<Plan<Selector>> {
    compile_with(ir, None)
}

/// Like [`compile`] with a custom fingerprint store for `adaptive` selectors.
pub fn compile_with(ir: &Expr, store: Option<std::sync::Arc<dyn crate::adaptive::Store>>) -> Result<Plan<Selector>> {
    Plan::compile_with_opts::<LiteDom<'static, 'static>>(ir, store, "lite", Some("lite"), None)
}

/// Compile for `StreamPlan` analysis without pinning nested `parse_html` sub-plans to `lite`.
#[cfg(feature = "engine-stream")]
pub(crate) fn compile_for_stream(ir: &Expr, registry: crate::extensions::Registry) -> Result<Plan<Selector>> {
    Plan::compile_with_opts::<LiteDom<'static, 'static>>(ir, None, "lite", None, registry)
}

impl Engine for Plan<Selector> {
    fn start(&self, src: &str, meta: Value) -> Result<Session> {
        let (frag, scripting) = meta_doc_opts(&meta);
        if frag.is_none() && scripting.is_none() {
            let doc = LiteDoc::parse(src);
            let mut sess = self.start_dom(&doc.dom(), meta)?;
            sess.attach_source(None, src);
            return Ok(sess);
        }
        let wrapped = frag.as_deref().map(|f| wrap_fragment_html(src, f));
        let eff_src = wrapped.as_deref().unwrap_or(src);
        let doc = LiteDoc::parse_with_scripting(eff_src, scripting.unwrap_or(false), wrapped.is_some());
        let mut sess = self.start_dom(&doc.dom(), meta)?;
        sess.attach_source(None, src);
        Ok(sess)
    }
    fn resume(&self, sess: &mut Session, docs: &[(u64, String)]) -> Result<()> {
        let with_meta: Vec<(u64, String, Option<Value>)> =
            docs.iter().map(|(id, body)| (*id, body.clone(), None)).collect();
        self.resume_with_meta(sess, &with_meta)
    }
    fn resume_with_meta(&self, sess: &mut Session, docs: &[(u64, String, Option<Value>)]) -> Result<()> {
        let mut local: Vec<(u64, &str, Option<&Value>)> = Vec::new();
        let mut foreign: Vec<(u64, String, Option<Value>)> = Vec::new();
        for (id, body, meta) in docs {
            if sess.is_foreign_request(*id) {
                foreign.push((*id, body.clone(), meta.clone()));
            } else {
                local.push((*id, body.as_str(), meta.as_ref()));
            }
        }
        if !foreign.is_empty() {
            self.resume_foreign(sess, &foreign)?;
        }
        if !local.is_empty() {
            {
                let prepared: Vec<(u64, Option<String>, bool, bool, usize, Option<&Value>)> = local
                    .iter()
                    .enumerate()
                    .map(|(idx, (i, _, m))| {
                        let (frag, scripting) = m.map_or((None, None), meta_doc_opts);
                        let wrapped = frag.as_deref().map(|f| wrap_fragment_html(local[idx].1, f));
                        let has_frag = wrapped.is_some();
                        (*i, wrapped, scripting.unwrap_or(false), has_frag, idx, *m)
                    })
                    .collect();
                let parsed: Vec<(u64, LiteDoc<'_>, Option<&Value>)> = prepared
                    .iter()
                    .map(|(i, wrapped, scr, has_frag, idx, m)| {
                        let eff: &str = wrapped.as_deref().unwrap_or(local[*idx].1);
                        let d = if !scr && !has_frag {
                            LiteDoc::parse(eff)
                        } else {
                            LiteDoc::parse_with_scripting(eff, *scr, *has_frag)
                        };
                        (*i, d, *m)
                    })
                    .collect();
                let doms: Vec<(u64, LiteDom<'_, '_>, Option<&Value>)> =
                    parsed.iter().map(|(i, d, m)| (*i, d.dom(), *m)).collect();
                let refs: Vec<(u64, &LiteDom<'_, '_>, Option<&Value>)> =
                    doms.iter().map(|(i, d, m)| (*i, d, *m)).collect();
                self.resume_dom_with_meta(sess, &refs)?;
            }
            for (i, h, _) in local {
                sess.attach_source(Some(i), h);
            }
        }
        Ok(())
    }
    fn fail_requests(&self, sess: &mut Session, failures: &[(u64, String)]) -> Result<()> {
        Plan::fail_requests(self, sess, failures)
    }
    fn repair(&self, sess: &mut Session, answers: &[(u64, indexmap::IndexMap<String, String>)]) -> Result<()> {
        self.repair_with(sess, answers, &|css| Selector::parse(css).map(|_| ()).map_err(|e| e.to_string()), &mut |plan, sess, doc, src| {
            let parsed = LiteDoc::parse(src);
            plan.rerun_dom(sess, doc, &parsed.dom())
        })
    }
    fn reject_repairs(&self, sess: &mut Session, rejections: &[(u64, String)]) -> Result<()> {
        self.reject_repairs_with(sess, rejections, &mut |plan, sess, doc, src| {
            let parsed = LiteDoc::parse(src);
            plan.rerun_dom(sess, doc, &parsed.dom())
        })
    }
    fn explain(&self) -> String {
        Plan::explain(self)
    }
    fn ir(&self) -> &Expr {
        Plan::ir(self)
    }
    fn backend(&self) -> &'static str {
        Plan::backend(self)
    }
    fn adaptive_store(&self) -> std::sync::Arc<dyn crate::adaptive::Store> {
        std::sync::Arc::clone(&self.store)
    }
    fn sample_tracker(&self) -> Option<&crate::adaptive::SampleTracker> {
        Some(&self.samples)
    }
}

/// Compiled extraction plan that parses source text with the native zero-copy XML parser.
pub struct XmlPlan(pub(crate) Plan<Selector>);

/// Compile an IR expression for the `xml` engine.
pub fn compile_xml_with(
    ir: &Expr,
    store: Option<std::sync::Arc<dyn crate::adaptive::Store>>,
) -> Result<XmlPlan> {
    Ok(XmlPlan(Plan::compile_with_backend::<LiteDom<'static, 'static>>(ir, store, "xml")?))
}

impl Engine for XmlPlan {
    fn start(&self, src: &str, meta: Value) -> Result<Session> {
        let doc = LiteDoc::parse_xml(src);
        let mut sess = self.0.start_dom(&doc.dom(), meta)?;
        sess.attach_source(None, src);
        Ok(sess)
    }
    fn resume(&self, sess: &mut Session, docs: &[(u64, String)]) -> Result<()> {
        let with_meta: Vec<(u64, String, Option<Value>)> =
            docs.iter().map(|(id, body)| (*id, body.clone(), None)).collect();
        self.resume_with_meta(sess, &with_meta)
    }
    fn resume_with_meta(&self, sess: &mut Session, docs: &[(u64, String, Option<Value>)]) -> Result<()> {
        let mut local: Vec<(u64, &str, Option<&Value>)> = Vec::new();
        let mut foreign: Vec<(u64, String, Option<Value>)> = Vec::new();
        for (id, body, meta) in docs {
            if sess.is_foreign_request(*id) {
                foreign.push((*id, body.clone(), meta.clone()));
            } else {
                local.push((*id, body.as_str(), meta.as_ref()));
            }
        }
        if !foreign.is_empty() {
            self.0.resume_foreign(sess, &foreign)?;
        }
        if !local.is_empty() {
            {
                let parsed: Vec<(u64, LiteDoc<'_>, Option<&Value>)> =
                    local.iter().map(|(i, h, m)| (*i, LiteDoc::parse_xml(h), *m)).collect();
                let doms: Vec<(u64, LiteDom<'_, '_>, Option<&Value>)> =
                    parsed.iter().map(|(i, d, m)| (*i, d.dom(), *m)).collect();
                let refs: Vec<(u64, &LiteDom<'_, '_>, Option<&Value>)> =
                    doms.iter().map(|(i, d, m)| (*i, d, *m)).collect();
                self.0.resume_dom_with_meta(sess, &refs)?;
            }
            for (i, h, _) in local {
                sess.attach_source(Some(i), h);
            }
        }
        Ok(())
    }
    fn fail_requests(&self, sess: &mut Session, failures: &[(u64, String)]) -> Result<()> {
        self.0.fail_requests(sess, failures)
    }
    fn repair(&self, sess: &mut Session, answers: &[(u64, indexmap::IndexMap<String, String>)]) -> Result<()> {
        self.0.repair_with(sess, answers, &|css| Selector::parse(css).map(|_| ()).map_err(|e| e.to_string()), &mut |plan, sess, doc, src| {
            let parsed = LiteDoc::parse_xml(src);
            plan.rerun_dom(sess, doc, &parsed.dom())
        })
    }
    fn reject_repairs(&self, sess: &mut Session, rejections: &[(u64, String)]) -> Result<()> {
        self.0.reject_repairs_with(sess, rejections, &mut |plan, sess, doc, src| {
            let parsed = LiteDoc::parse_xml(src);
            plan.rerun_dom(sess, doc, &parsed.dom())
        })
    }
    fn explain(&self) -> String {
        self.0.explain()
    }
    fn ir(&self) -> &Expr {
        self.0.ir()
    }
    fn backend(&self) -> &'static str {
        self.0.backend()
    }
    fn adaptive_store(&self) -> std::sync::Arc<dyn crate::adaptive::Store> {
        std::sync::Arc::clone(&self.0.store)
    }
    fn sample_tracker(&self) -> Option<&crate::adaptive::SampleTracker> {
        Some(&self.0.samples)
    }
}
