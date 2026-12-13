//! `scraper` engine: html5ever (spec-compliant tree building) + `selectors` (full CSS).
//! XPath comes from the generic evaluator in [`crate::xpath`].
use crate::dom::{meta_doc_opts, wrap_fragment_html, Dom, Walk, FRAG_ATTR};
use crate::engine::Engine;
use crate::error::{Error, Result};
use crate::exec::Session;
use crate::ir::Expr;
use crate::plan::Plan;
use crate::value::Value;
use ::scraper::{ElementRef, Html, Selector};
use std::borrow::Cow;
use std::collections::HashSet;

fn is_raw_text(name: &str) -> bool {
    name.eq_ignore_ascii_case("script") || name.eq_ignore_ascii_case("style")
}

/// Direct single-text child slice (`""` when empty), bypassing DFS stack setup when unambiguous.
#[inline]
fn single_text_slice<'a>(node: &ElementRef<'a>) -> Option<&'a str> {
    let mut ch = node.children();
    let Some(first) = ch.next() else {
        return Some("");
    };
    if ch.next().is_some() {
        return None;
    }
    match first.value() {
        ::scraper::Node::Text(t) => Some(&**t),
        _ => None,
    }
}

/// Text nodes below `node` in document order; `<script>`/`<style>` content is skipped unless `node` is itself
/// one of them; subtrees whose element pointer is in `skip` are left out.
fn walk_text<'a, F: FnMut(&str)>(node: &ElementRef<'a>, skip: &HashSet<usize>, mut f: F) {
    let root_raw = is_raw_text(node.value().name());
    let mut stack = Vec::new();
    for k in node.children().rev() {
        stack.push((k, root_raw));
    }
    while let Some((n, raw_parent)) = stack.pop() {
        match n.value() {
            ::scraper::Node::Text(t) => {
                if !raw_parent || root_raw {
                    f(&**t);
                }
            }
            ::scraper::Node::Element(e) => {
                if !skip.is_empty() && skip.contains(&(e as *const _ as usize)) {
                    continue;
                }
                let raw = is_raw_text(e.name());
                for k in n.children().rev() {
                    stack.push((k, raw));
                }
            }
            _ => {}
        }
    }
}

/// Maximum HTML element nesting depth accepted by the `scraper` (`html5ever`) backend before failing fast.
pub const MAX_NESTING_DEPTH: usize = 512;
/// Maximum attributes per tag accepted by the `scraper` (`html5ever`) backend before failing fast.
pub const MAX_ATTRS_PER_TAG: usize = 2048;

#[inline]
fn is_ws(b: u8) -> bool {
    matches!(b, b' ' | b'\t' | b'\n' | b'\r' | 0x0c)
}

fn is_void_tag(name: &[u8]) -> bool {
    matches!(name.len(), 2..=8)
        && (name.eq_ignore_ascii_case(b"area")
            || name.eq_ignore_ascii_case(b"base")
            || name.eq_ignore_ascii_case(b"basefont")
            || name.eq_ignore_ascii_case(b"bgsound")
            || name.eq_ignore_ascii_case(b"br")
            || name.eq_ignore_ascii_case(b"col")
            || name.eq_ignore_ascii_case(b"command")
            || name.eq_ignore_ascii_case(b"embed")
            || name.eq_ignore_ascii_case(b"frame")
            || name.eq_ignore_ascii_case(b"hr")
            || name.eq_ignore_ascii_case(b"img")
            || name.eq_ignore_ascii_case(b"image")
            || name.eq_ignore_ascii_case(b"input")
            || name.eq_ignore_ascii_case(b"keygen")
            || name.eq_ignore_ascii_case(b"link")
            || name.eq_ignore_ascii_case(b"meta")
            || name.eq_ignore_ascii_case(b"menuitem")
            || name.eq_ignore_ascii_case(b"param")
            || name.eq_ignore_ascii_case(b"source")
            || name.eq_ignore_ascii_case(b"track")
            || name.eq_ignore_ascii_case(b"wbr"))
}

fn is_raw_text_elem(name: &[u8]) -> bool {
    name.eq_ignore_ascii_case(b"script")
        || name.eq_ignore_ascii_case(b"style")
        || name.eq_ignore_ascii_case(b"textarea")
        || name.eq_ignore_ascii_case(b"title")
        || name.eq_ignore_ascii_case(b"xmp")
        || name.eq_ignore_ascii_case(b"iframe")
        || name.eq_ignore_ascii_case(b"noembed")
        || name.eq_ignore_ascii_case(b"noframes")
}

fn is_foreign_elem(name: &[u8]) -> bool {
    name.eq_ignore_ascii_case(b"svg") || name.eq_ignore_ascii_case(b"math")
}

fn is_heading(name: &[u8]) -> bool {
    name.len() == 2 && (name[0] == b'h' || name[0] == b'H') && (b'1'..=b'6').contains(&name[1])
}

fn is_p_scope_barrier(name: &[u8]) -> bool {
    name.eq_ignore_ascii_case(b"applet")
        || name.eq_ignore_ascii_case(b"button")
        || name.eq_ignore_ascii_case(b"caption")
        || name.eq_ignore_ascii_case(b"html")
        || name.eq_ignore_ascii_case(b"marquee")
        || name.eq_ignore_ascii_case(b"object")
        || name.eq_ignore_ascii_case(b"table")
        || name.eq_ignore_ascii_case(b"td")
        || name.eq_ignore_ascii_case(b"template")
        || name.eq_ignore_ascii_case(b"th")
}

fn closes_open_p(name: &[u8]) -> bool {
    is_heading(name)
        || name.eq_ignore_ascii_case(b"address")
        || name.eq_ignore_ascii_case(b"article")
        || name.eq_ignore_ascii_case(b"aside")
        || name.eq_ignore_ascii_case(b"blockquote")
        || name.eq_ignore_ascii_case(b"center")
        || name.eq_ignore_ascii_case(b"dd")
        || name.eq_ignore_ascii_case(b"details")
        || name.eq_ignore_ascii_case(b"dialog")
        || name.eq_ignore_ascii_case(b"dir")
        || name.eq_ignore_ascii_case(b"div")
        || name.eq_ignore_ascii_case(b"dl")
        || name.eq_ignore_ascii_case(b"dt")
        || name.eq_ignore_ascii_case(b"fieldset")
        || name.eq_ignore_ascii_case(b"figcaption")
        || name.eq_ignore_ascii_case(b"figure")
        || name.eq_ignore_ascii_case(b"footer")
        || name.eq_ignore_ascii_case(b"form")
        || name.eq_ignore_ascii_case(b"header")
        || name.eq_ignore_ascii_case(b"hgroup")
        || name.eq_ignore_ascii_case(b"hr")
        || name.eq_ignore_ascii_case(b"li")
        || name.eq_ignore_ascii_case(b"listing")
        || name.eq_ignore_ascii_case(b"main")
        || name.eq_ignore_ascii_case(b"menu")
        || name.eq_ignore_ascii_case(b"nav")
        || name.eq_ignore_ascii_case(b"ol")
        || name.eq_ignore_ascii_case(b"p")
        || name.eq_ignore_ascii_case(b"pre")
        || name.eq_ignore_ascii_case(b"search")
        || name.eq_ignore_ascii_case(b"section")
        || name.eq_ignore_ascii_case(b"summary")
        || name.eq_ignore_ascii_case(b"table")
        || name.eq_ignore_ascii_case(b"ul")
}

fn find_stack_back(stack: &[&[u8]], pred: impl Fn(&[u8]) -> bool, stop: impl Fn(&[u8]) -> bool) -> Option<usize> {
    for (idx, tag) in stack.iter().enumerate().rev() {
        if pred(tag) {
            return Some(idx);
        }
        if stop(tag) {
            return None;
        }
    }
    None
}

fn apply_implicit_closes(stack: &mut Vec<&[u8]>, name: &[u8]) {
    if closes_open_p(name) {
        if let Some(i) = find_stack_back(stack, |t| t.eq_ignore_ascii_case(b"p"), is_p_scope_barrier) {
            stack.truncate(i);
        }
    }
    if name.eq_ignore_ascii_case(b"li") {
        if let Some(i) = find_stack_back(
            stack,
            |t| t.eq_ignore_ascii_case(b"li"),
            |t| t.eq_ignore_ascii_case(b"ul") || t.eq_ignore_ascii_case(b"ol") || t.eq_ignore_ascii_case(b"menu") || is_p_scope_barrier(t),
        ) {
            stack.truncate(i);
        }
    } else if name.eq_ignore_ascii_case(b"dt") || name.eq_ignore_ascii_case(b"dd") {
        if let Some(i) = find_stack_back(
            stack,
            |t| t.eq_ignore_ascii_case(b"dt") || t.eq_ignore_ascii_case(b"dd"),
            |t| t.eq_ignore_ascii_case(b"dl") || is_p_scope_barrier(t),
        ) {
            stack.truncate(i);
        }
    } else if name.eq_ignore_ascii_case(b"option") {
        if stack.last().is_some_and(|t| t.eq_ignore_ascii_case(b"option")) {
            stack.pop();
        }
    } else if name.eq_ignore_ascii_case(b"optgroup") {
        if stack.last().is_some_and(|t| t.eq_ignore_ascii_case(b"option")) {
            stack.pop();
        }
        if stack.last().is_some_and(|t| t.eq_ignore_ascii_case(b"optgroup")) {
            stack.pop();
        }
    } else if name.eq_ignore_ascii_case(b"tr") {
        while let Some(i) = find_stack_back(
            stack,
            |t| t.eq_ignore_ascii_case(b"td") || t.eq_ignore_ascii_case(b"th") || t.eq_ignore_ascii_case(b"tr"),
            |t| t.eq_ignore_ascii_case(b"table") || t.eq_ignore_ascii_case(b"tbody") || t.eq_ignore_ascii_case(b"thead") || t.eq_ignore_ascii_case(b"tfoot"),
        ) {
            stack.truncate(i);
        }
    } else if name.eq_ignore_ascii_case(b"td") || name.eq_ignore_ascii_case(b"th") {
        while let Some(i) = find_stack_back(
            stack,
            |t| t.eq_ignore_ascii_case(b"td") || t.eq_ignore_ascii_case(b"th"),
            |t| t.eq_ignore_ascii_case(b"tr") || t.eq_ignore_ascii_case(b"table") || t.eq_ignore_ascii_case(b"tbody") || t.eq_ignore_ascii_case(b"thead") || t.eq_ignore_ascii_case(b"tfoot"),
        ) {
            stack.truncate(i);
        }
    } else if name.eq_ignore_ascii_case(b"tbody") || name.eq_ignore_ascii_case(b"thead") || name.eq_ignore_ascii_case(b"tfoot") {
        while let Some(i) = find_stack_back(
            stack,
            |t| {
                t.eq_ignore_ascii_case(b"td")
                    || t.eq_ignore_ascii_case(b"th")
                    || t.eq_ignore_ascii_case(b"tr")
                    || t.eq_ignore_ascii_case(b"tbody")
                    || t.eq_ignore_ascii_case(b"thead")
                    || t.eq_ignore_ascii_case(b"tfoot")
            },
            |t| t.eq_ignore_ascii_case(b"table"),
        ) {
            stack.truncate(i);
        }
    } else if is_heading(name) && stack.last().is_some_and(|t| is_heading(t)) {
        stack.pop();
    }
}

fn skip_until_end_tag(b: &[u8], mut i: usize, tag: &[u8]) -> usize {
    let tlen = tag.len();
    while i + 2 + tlen < b.len() {
        let Some(rel) = b[i..].iter().position(|&c| c == b'<') else {
            return b.len();
        };
        i += rel;
        if i + 2 + tlen <= b.len()
            && b[i + 1] == b'/'
            && b[i + 2..i + 2 + tlen].eq_ignore_ascii_case(tag)
        {
            let after = i + 2 + tlen;
            if after == b.len() || b[after] == b'>' || b[after] == b'/' || is_ws(b[after]) {
                let mut k = after;
                while k < b.len() && b[k] != b'>' {
                    k += 1;
                }
                return if k < b.len() { k + 1 } else { b.len() };
            }
        }
        i += 1;
    }
    b.len()
}

fn scan_attrs_checked(b: &[u8], mut i: usize) -> Result<(usize, bool)> {
    let len = b.len();
    let mut attr_count = 0usize;
    let mut trailing_slash = false;
    loop {
        while i < len && is_ws(b[i]) {
            i += 1;
        }
        if i >= len {
            return Ok((len, false));
        }
        if b[i] == b'>' {
            return Ok((i + 1, trailing_slash));
        }
        if b[i] == b'/' {
            trailing_slash = true;
            i += 1;
            continue;
        }
        trailing_slash = false;
        attr_count += 1;
        if attr_count > MAX_ATTRS_PER_TAG {
            return Err(Error::Exec {
                path: "$".into(),
                msg: format!(
                    "HTML tag exceeds maximum attribute count ({MAX_ATTRS_PER_TAG}); use backend=\"lite\" or backend=\"stream\" for untrusted oversized markup"
                ),
            });
        }
        let start = i;
        while i < len && !is_ws(b[i]) && b[i] != b'=' && b[i] != b'>' && b[i] != b'/' {
            i += 1;
        }
        if i == start && i < len && b[i] == b'=' {
            i += 1;
        }
        while i < len && is_ws(b[i]) {
            i += 1;
        }
        if i < len && b[i] == b'=' {
            i += 1;
            while i < len && is_ws(b[i]) {
                i += 1;
            }
            if i < len && (b[i] == b'"' || b[i] == b'\'') {
                let q = b[i];
                i += 1;
                if let Some(off) = b[i..].iter().position(|&c| c == q) {
                    i += off + 1;
                } else {
                    return Ok((len, false));
                }
            } else {
                while i < len && !is_ws(b[i]) && b[i] != b'>' {
                    i += 1;
                }
            }
        }
    }
}

fn skip_comment_or_decl(b: &[u8], p: usize) -> usize {
    if b[p..].starts_with(b"<!--") {
        let rest = &b[p + 4..];
        if rest.starts_with(b">") {
            return p + 5;
        }
        if rest.starts_with(b"->") {
            return p + 6;
        }
        if let Some(off) = rest.windows(3).position(|w| w == b"-->") {
            return p + 4 + off + 3;
        }
        return b.len();
    }
    match b[p..].iter().position(|&c| c == b'>') {
        Some(off) => p + off + 1,
        None => b.len(),
    }
}

fn check_html_limits(src: &str) -> Result<()> {
    let b = src.as_bytes();
    let len = b.len();
    let mut stack: Vec<&[u8]> = Vec::with_capacity(32);
    let mut foreign_depth = 0usize;
    let mut i = 0usize;
    while i < len {
        let Some(rel) = b[i..].iter().position(|&c| c == b'<') else {
            break;
        };
        i += rel;
        if i + 1 >= len {
            break;
        }
        let c = b[i + 1];
        if c == b'!' || c == b'?' {
            i = skip_comment_or_decl(b, i);
            continue;
        }
        if c == b'/' {
            let name_start = i + 2;
            if name_start >= len || !b[name_start].is_ascii_alphabetic() {
                i = b[i + 2..].iter().position(|&ch| ch == b'>').map_or(len, |o| i + 2 + o + 1);
                continue;
            }
            let mut k = name_start;
            while k < len && !is_ws(b[k]) && b[k] != b'>' && b[k] != b'/' {
                k += 1;
            }
            let name = &b[name_start..k];
            i = b[k..].iter().position(|&ch| ch == b'>').map_or(len, |o| k + o + 1);
            if name.eq_ignore_ascii_case(b"body") || name.eq_ignore_ascii_case(b"html") {
                continue;
            }
            if let Some(idx) = stack.iter().rposition(|t| t.eq_ignore_ascii_case(name)) {
                for popped in &stack[idx..] {
                    if is_foreign_elem(popped) {
                        foreign_depth = foreign_depth.saturating_sub(1);
                    }
                }
                stack.truncate(idx);
            }
            continue;
        }
        if !c.is_ascii_alphabetic() {
            i += 1;
            continue;
        }
        let name_start = i + 1;
        let mut k = name_start;
        while k < len && !is_ws(b[k]) && b[k] != b'>' && b[k] != b'/' {
            k += 1;
        }
        let name = &b[name_start..k];
        let (next_i, self_closing) = scan_attrs_checked(b, k)?;
        i = next_i;
        if name.eq_ignore_ascii_case(b"plaintext") {
            break;
        }
        if is_raw_text_elem(name) && !(self_closing && foreign_depth > 0) {
            i = skip_until_end_tag(b, i, name);
            continue;
        }
        if is_void_tag(name) || (self_closing && foreign_depth > 0) {
            continue;
        }
        if foreign_depth == 0 {
            apply_implicit_closes(&mut stack, name);
        }
        if is_foreign_elem(name) {
            foreign_depth += 1;
        }
        stack.push(name);
        if stack.len() > MAX_NESTING_DEPTH {
            return Err(Error::Exec {
                path: "$".into(),
                msg: format!(
                    "HTML nesting depth exceeds maximum ({MAX_NESTING_DEPTH}); use backend=\"lite\" or backend=\"stream\" for deeply nested untrusted markup"
                ),
            });
        }
    }
    Ok(())
}

pub struct HtmlDoc {
    html: Html,
    is_fragment: bool,
}

impl HtmlDoc {
    pub fn parse(src: &str) -> Self {
        HtmlDoc {
            html: Html::parse_document(src),
            is_fragment: false,
        }
    }

    pub fn parse_checked(src: &str) -> Result<Self> {
        check_html_limits(src)?;
        Ok(Self::parse(src))
    }

    pub(crate) fn parse_checked_opts(src: &str, meta: &Value) -> Result<Self> {
        let (frag, _) = meta_doc_opts(meta);
        if let Some(f) = frag {
            let wrapped = wrap_fragment_html(src, &f);
            check_html_limits(&wrapped)?;
            return Ok(HtmlDoc {
                html: Html::parse_document(&wrapped),
                is_fragment: true,
            });
        }
        Self::parse_checked(src)
    }

    pub fn dom(&self) -> HtmlDom<'_> {
        let frag_root = if self.is_fragment {
            find_frag_root(self.html.root_element())
                .map(|el| el.value() as *const _ as usize)
        } else {
            None
        };
        HtmlDom {
            html: &self.html,
            frag_root_key: frag_root,
        }
    }
}

fn find_frag_root<'a>(root: ElementRef<'a>) -> Option<ElementRef<'a>> {
    let mut stack = vec![root];
    let mut visited = 0usize;
    while let Some(el) = stack.pop() {
        visited += 1;
        if el.value().attr(FRAG_ATTR).is_some() {
            return Some(el);
        }
        if visited > 16 {
            break;
        }
        for c in el.children().filter_map(ElementRef::wrap) {
            stack.push(c);
        }
    }
    None
}

pub struct HtmlDom<'a> {
    html: &'a Html,
    frag_root_key: Option<usize>,
}

impl<'a> Dom for HtmlDom<'a> {
    type Node = ElementRef<'a>;
    type Sel = Selector;
    const NAME: &'static str = "scraper";
    const XPATH: bool = true;

    fn compile_css(src: &str) -> std::result::Result<Selector, String> {
        Selector::parse(src).map_err(|e| e.to_string())
    }

    fn root(&self) -> ElementRef<'a> {
        if let Some(k) = self.frag_root_key {
            if let Some(el) = find_frag_root(self.html.root_element()) {
                if (el.value() as *const _ as usize) == k {
                    return el;
                }
            }
        }
        self.html.root_element()
    }

    fn matches_sel(&self, node: &ElementRef<'a>, sel: &Selector) -> bool {
        sel.matches(node)
    }

    fn select(
        &self,
        node: &ElementRef<'a>,
        sel: &Selector,
        first_only: bool,
        out: &mut Vec<ElementRef<'a>>,
    ) {
        if self.frag_root_key.is_none() && *node == self.html.root_element() {
            let mut it = self.html.select(sel);
            if first_only {
                if let Some(x) = it.next() {
                    out.push(x);
                }
            } else {
                out.extend(it);
            }
            return;
        }
        let mut it = node.select(sel);
        if first_only {
            if let Some(x) = it.next() {
                out.push(x);
            }
        } else {
            out.extend(it);
        }
    }

    fn select_first(&self, node: &ElementRef<'a>, sel: &Selector) -> Option<ElementRef<'a>> {
        if self.frag_root_key.is_none() && *node == self.html.root_element() {
            self.html.select(sel).next()
        } else {
            node.select(sel).next()
        }
    }

    fn text(&self, node: &ElementRef<'a>) -> String {
        if let Some(s) = single_text_slice(node) {
            return s.to_owned();
        }
        let mut out = String::new();
        walk_text(node, &HashSet::new(), |s| out.push_str(s));
        out
    }

    fn with_text<R>(&self, node: &ElementRef<'a>, f: impl FnOnce(&str) -> R) -> R {
        if let Some(s) = single_text_slice(node) {
            return f(s);
        }
        let s = self.text(node);
        f(&s)
    }

    fn with_attr<R>(&self, node: &ElementRef<'a>, name: &str, f: impl FnOnce(Option<&str>) -> R) -> R {
        f(node.value().attr(name))
    }

    fn text_parts(&self, node: &ElementRef<'a>, skip: &HashSet<usize>, out: &mut Vec<String>) {
        walk_text(node, skip, |s| out.push(s.to_owned()));
    }

    fn walk(&self, node: &ElementRef<'a>, skip: &HashSet<usize>, f: &mut dyn FnMut(Walk<'_>)) -> bool {
        enum Step<N> {
            Enter(N),
            Exit(String),
        }
        let root = node.value();
        {
            let attr = |k: &str| root.attr(k).map(str::to_owned);
            f(Walk::Open { name: root.name(), attr: &attr });
        }
        let mut stack = vec![Step::Exit(root.name().to_owned())];
        let kids: Vec<_> = node.children().collect();
        for k in kids.into_iter().rev() {
            stack.push(Step::Enter(k));
        }
        while let Some(step) = stack.pop() {
            match step {
                Step::Exit(name) => f(Walk::Close { name: &name }),
                Step::Enter(n) => match n.value() {
                    ::scraper::Node::Text(t) => f(Walk::Text(&**t)),
                    ::scraper::Node::Element(e) => {
                        if !skip.is_empty() && skip.contains(&(e as *const _ as usize)) {
                            continue;
                        }
                        {
                            let attr = |k: &str| e.attr(k).map(str::to_owned);
                            f(Walk::Open { name: e.name(), attr: &attr });
                        }
                        stack.push(Step::Exit(e.name().to_owned()));
                        let kids: Vec<_> = n.children().collect();
                        for k in kids.into_iter().rev() {
                            stack.push(Step::Enter(k));
                        }
                    }
                    _ => {}
                },
            }
        }
        true
    }

    fn html(&self, node: &ElementRef<'a>, inner: bool) -> String {
        if inner {
            node.inner_html()
        } else {
            node.html()
        }
    }

    fn attr(&self, node: &ElementRef<'a>, name: &str) -> Option<String> {
        node.value().attr(name).map(str::to_owned)
    }

    fn to_value(&self, node: &ElementRef<'a>) -> Value {
        Value::Str(self.text(node))
    }

    fn node_key(&self, node: &ElementRef<'a>) -> usize {
        node.value() as *const _ as usize
    }

    fn parent(&self, node: &ElementRef<'a>) -> Option<ElementRef<'a>> {
        let p = node.parent().and_then(ElementRef::wrap)?;
        if let Some(fk) = self.frag_root_key {
            if (p.value() as *const _ as usize) == fk {
                return None;
            }
        }
        Some(p)
    }

    fn prev_sibling(&self, node: &ElementRef<'a>) -> Option<ElementRef<'a>> {
        let mut cur = node.prev_sibling();
        while let Some(s) = cur {
            if let Some(el) = ElementRef::wrap(s) {
                return Some(el);
            }
            cur = s.prev_sibling();
        }
        None
    }

    fn next_sibling(&self, node: &ElementRef<'a>) -> Option<ElementRef<'a>> {
        let mut cur = node.next_sibling();
        while let Some(s) = cur {
            if let Some(el) = ElementRef::wrap(s) {
                return Some(el);
            }
            cur = s.next_sibling();
        }
        None
    }

    fn children(&self, node: &ElementRef<'a>, out: &mut Vec<ElementRef<'a>>) {
        out.extend(node.children().filter_map(ElementRef::wrap));
    }

    fn name<'s>(&'s self, node: &ElementRef<'a>) -> Option<Cow<'s, str>> {
        Some(Cow::Borrowed(node.value().name()))
    }

    fn attrs(&self, node: &ElementRef<'a>, out: &mut Vec<(String, String)>) {
        out.extend(
            node.value()
                .attrs()
                .map(|(k, v)| (k.to_string(), v.to_string())),
        );
    }

    fn direct_texts(&self, node: &ElementRef<'a>) -> Vec<String> {
        node.children()
            .filter_map(|c| c.value().as_text().map(|t| (&**t).to_owned()))
            .collect()
    }

    fn document_children(&self, out: &mut Vec<ElementRef<'a>>) {
        if self.frag_root_key.is_some() {
            self.children(&self.root(), out);
        } else {
            out.push(self.root());
        }
    }

    fn comments(&self, node: &ElementRef<'a>, deep: bool) -> Vec<String> {
        collect_scraper_comments(node, deep)
    }

    fn doc_comments(&self, deep: bool) -> Vec<String> {
        let mut out = Vec::new();
        if deep {
            for n in self.html.tree.root().descendants() {
                if let ::scraper::Node::Comment(cm) = n.value() {
                    out.push((&*cm.comment).to_string());
                }
            }
        } else {
            for c in self.html.tree.root().children() {
                if let ::scraper::Node::Comment(cm) = c.value() {
                    out.push((&*cm.comment).to_string());
                }
            }
        }
        out
    }

    fn doctype(&self) -> Option<String> {
        for c in self.html.tree.root().children() {
            if let ::scraper::Node::Doctype(d) = c.value() {
                let name = d.name.trim().to_ascii_lowercase();
                if !d.public_id.is_empty() {
                    return Some(format!("{name} PUBLIC \"{}\" \"{}\"", d.public_id, d.system_id));
                }
                if !d.system_id.is_empty() {
                    return Some(format!("{name} SYSTEM \"{}\"", d.system_id));
                }
                return Some(name);
            }
        }
        None
    }
}

fn collect_scraper_comments(root: &ElementRef<'_>, deep: bool) -> Vec<String> {
    let mut out = Vec::new();
    if deep {
        for n in root.descendants() {
            if let ::scraper::Node::Comment(cm) = n.value() {
                out.push((&*cm.comment).to_string());
            }
        }
    } else {
        for c in root.children() {
            if let ::scraper::Node::Comment(cm) = c.value() {
                out.push((&*cm.comment).to_string());
            }
        }
    }
    out
}

/// Compile an IR expression for this engine.
pub fn compile(ir: &Expr) -> Result<Plan<Selector>> {
    compile_with(ir, None)
}

/// Like [`compile`] with a custom fingerprint store for `adaptive` selectors.
pub fn compile_with(
    ir: &Expr,
    store: Option<std::sync::Arc<dyn crate::adaptive::Store>>,
) -> Result<Plan<Selector>> {
    Plan::compile_with::<HtmlDom<'static>>(ir, store)
}

impl Engine for Plan<Selector> {
    fn start(&self, src: &str, meta: Value) -> Result<Session> {
        let doc = HtmlDoc::parse_checked_opts(src, &meta)?;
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
                let mut parsed: Vec<(u64, HtmlDoc, Option<&Value>)> = Vec::with_capacity(local.len());
                let mut failed: Vec<(u64, String)> = Vec::new();
                let empty_meta = Value::Null;
                for &(i, h, m) in &local {
                    let meta_ref = m.unwrap_or(&empty_meta);
                    match HtmlDoc::parse_checked_opts(h, meta_ref) {
                        Ok(doc) => parsed.push((i, doc, m)),
                        Err(e) => {
                            if sess
                                .request_on_error(i)
                                .is_some_and(|pol| pol != crate::plan::FetchOnError::Raise)
                            {
                                failed.push((i, e.to_string()));
                            } else {
                                return Err(e);
                            }
                        }
                    }
                }
                if !failed.is_empty() {
                    Plan::fail_requests(self, sess, &failed)?;
                }
                if !parsed.is_empty() {
                    let doms: Vec<(u64, HtmlDom<'_>, Option<&Value>)> =
                        parsed.iter().map(|(i, d, m)| (*i, d.dom(), *m)).collect();
                    let refs: Vec<(u64, &HtmlDom<'_>, Option<&Value>)> =
                        doms.iter().map(|(i, d, m)| (*i, d, *m)).collect();
                    self.resume_dom_with_meta(sess, &refs)?;
                }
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
            let parsed = HtmlDoc::parse_checked(src)?;
            plan.rerun_dom(sess, doc, &parsed.dom())
        })
    }
    fn reject_repairs(&self, sess: &mut Session, rejections: &[(u64, String)]) -> Result<()> {
        self.reject_repairs_with(sess, rejections, &mut |plan, sess, doc, src| {
            let parsed = HtmlDoc::parse_checked(src)?;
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
