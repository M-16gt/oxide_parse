//! A small CSS selector engine that works on any [`ElemView`] (arena DOM node or streaming stack frame).
//!
//! Supported: `tag`, `*`, `#id`, `.class`, `[attr]`, `[attr=v]` (`~= |= ^= $= *=`, `i`/`s` flags),
//! combinators ` ` `>` `+` `~`, lists `a, b`, and the pseudo-classes
//! `:first-child :last-child :only-child :first-of-type :last-of-type :only-of-type :empty :root :scope`,
//! `:nth-child :nth-last-child :nth-of-type :nth-last-of-type :not(...) :is(...) :where(...) :has(...) :contains(...)`,
//! `:any-link :checked :disabled :enabled`.
use super::entities;
use super::tag::TagId;
use std::borrow::Cow;

/// What the matcher needs to know about an element.
pub trait ElemView: Sized + Clone {
    fn name(&self) -> &str;
    /// Interned HTML tag id if available (`None` in XML mode or engines without `TagId`).
    #[inline]
    fn tag_id(&self) -> Option<u8> {
        None
    }
    /// Decoded attribute value.
    fn attr(&self, key: &str) -> Option<Cow<'_, str>>;
    /// Fast presence check (avoids decoding values for `[attr]`).
    #[inline]
    fn has_attr(&self, key: &str) -> bool {
        self.attr(key).is_some()
    }
    /// Parent element (the document node is not an element).
    fn parent(&self) -> Option<Self>;
    fn prev_sibling(&self) -> Option<Self>;
    /// 1-based position among the parent's element children.
    fn child_index(&self) -> usize;
    fn is_last_child(&self) -> bool;
    fn has_no_children(&self) -> bool;
    /// Element children in document order (needed by `:has`).
    fn children(&self, out: &mut Vec<Self>);
    /// Next element sibling (needed by `:has(+ x)` / `:has(~ x)`).
    fn next_sibling(&self) -> Option<Self>;
    /// Does the text of the element contain `needle`? (needed by `:contains`)
    fn contains_text(&self, needle: &str) -> bool;
    /// Concatenated direct-child text of the element (needed by `:containsOwn` / `:matchesOwn`).
    fn own_text(&self) -> String {
        String::new()
    }
    /// Concatenated full text of the element (needed by `:matches`).
    fn full_text(&self) -> String {
        self.own_text()
    }
    /// Is this the `:scope` element, i.e. the element a `select` started from (for a select over the whole
    /// document: the root element)? Engines that cannot say reject `:scope` selectors.
    fn is_scope(&self) -> bool {
        false
    }
    /// 1-based position from the end among the parent's element children.
    fn child_index_from_end(&self) -> usize {
        let mut n = 1;
        let mut cur = self.next_sibling();
        while let Some(s) = cur {
            n += 1;
            cur = s.next_sibling();
        }
        n
    }
    /// 1-based position among preceding element siblings of the same tag name.
    fn type_index(&self) -> usize {
        let me = self.name();
        let mut n = 1;
        let mut cur = self.prev_sibling();
        while let Some(s) = cur {
            if s.name().eq_ignore_ascii_case(me) {
                n += 1;
            }
            cur = s.prev_sibling();
        }
        n
    }
    /// 1-based position from the end among element siblings of the same tag name.
    fn type_index_from_end(&self) -> usize {
        let me = self.name();
        let mut n = 1;
        let mut cur = self.next_sibling();
        while let Some(s) = cur {
            if s.name().eq_ignore_ascii_case(me) {
                n += 1;
            }
            cur = s.next_sibling();
        }
        n
    }
    /// True if this element is a `<legend>` and has no preceding `<legend>` element siblings.
    fn is_first_legend_of_parent(&self) -> bool {
        if !self.name().eq_ignore_ascii_case("legend") {
            return false;
        }
        let mut cur = self.prev_sibling();
        while let Some(s) = cur {
            if s.name().eq_ignore_ascii_case("legend") {
                return false;
            }
            cur = s.prev_sibling();
        }
        true
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Comb {
    Descendant,
    Child,
    Adjacent,
    General,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum AttrOp {
    Exists,
    Eq,
    NotEq,
    Includes,
    Dash,
    Prefix,
    Suffix,
    Substr,
    Regex,
}

#[derive(Debug, Clone)]
struct AttrSel {
    name: String,
    op: AttrOp,
    value: String,
    ci: bool,
    re: Option<regex::Regex>,
}

#[derive(Debug, Clone)]
enum Pseudo {
    FirstChild,
    LastChild,
    OnlyChild,
    FirstOfType,
    LastOfType,
    OnlyOfType,
    Empty,
    Parent,
    Root,
    /// `:scope`: the element the query started from (`T.css(":scope > .title")` inside a record)
    Scope,
    Nth(i32, i32),
    NthLastChild(i32, i32),
    NthOf(i32, i32, Vec<Complex>),
    NthLastOf(i32, i32, Vec<Complex>),
    NthOfType(i32, i32),
    NthLastOfType(i32, i32),
    Not(Vec<Complex>),
    Is(Vec<Complex>),
    Never,
    /// `:has(> a, b + c, ...)` or `:haschild(...)`
    Has(Vec<Rel>),
    /// `:contains("text")` (case-sensitive substring of the element's text)
    Contains(String),
    /// `:containsOwn("text")` (case-sensitive substring of the element's direct text)
    ContainsOwn(String),
    /// `:matches(regex)` on the element's full text
    Matches(regex::Regex),
    /// `:matchesOwn(regex)` on the element's direct text
    MatchesOwn(regex::Regex),
    Input,
    Header,
    Button,
    TextInput,
    Selected,
    Link,
    Lang(String),
    AnyLink,
    Checked,
    Disabled,
    Enabled,
    Required,
    Optional,
    ReadOnly,
    ReadWrite,
    PlaceholderShown,
    DefaultPseudo,
    Indeterminate,
}

/// A relative selector of `:has`, left to right: how the first compound relates to the anchor, then the chain.
#[derive(Debug, Clone)]
struct Rel {
    lead: Comb,
    compounds: Vec<Compound>,
    /// `combs[k]` links `compounds[k]` to `compounds[k + 1]`
    combs: Vec<Comb>,
}

#[derive(Debug, Clone)]
enum TagSel {
    AnyNoNs,
    AnyPrefix(String),
    NoNs(String),
    AnyNs(String),
    Exact(Option<TagId>, String),
}

impl TagSel {
    #[inline]
    fn matches_with_id(&self, tid: Option<u8>, name: &str) -> bool {
        match self {
            TagSel::Exact(want_tid, want) => match (want_tid, tid) {
                (Some(wt), Some(ht)) => wt.0 == ht,
                (None, Some(ht)) if ht != TagId::UNKNOWN.0 => false,
                _ => name.len() == want.len() && name.eq_ignore_ascii_case(want),
            },
            TagSel::NoNs(local) => !name.contains(':') && name.eq_ignore_ascii_case(local),
            TagSel::AnyNoNs => !name.contains(':'),
            TagSel::AnyNs(local) => {
                let actual = name.rsplit(':').next().unwrap_or(name);
                actual.eq_ignore_ascii_case(local)
            }
            TagSel::AnyPrefix(pfx) => name
                .split_once(':')
                .is_some_and(|(p, _)| p.eq_ignore_ascii_case(pfx)),
        }
    }

    #[inline]
    fn matches(&self, name: &str) -> bool {
        self.matches_with_id(None, name)
    }
}

#[derive(Debug, Clone, Default)]
struct Compound {
    tag: Option<TagSel>,
    id: Option<String>,
    classes: Vec<String>,
    attrs: Vec<AttrSel>,
    pseudos: Vec<Pseudo>,
}

/// Parts are stored right-to-left: `parts[0]` is the rightmost compound; its `comb` links it to `parts[1]`.
#[derive(Debug, Clone)]
struct Complex {
    parts: Vec<Part>,
}

#[derive(Debug, Clone)]
struct Part {
    compound: Compound,
    comb: Comb,
}

/// A compiled selector list.
#[derive(Debug, Clone)]
pub struct Selector {
    alts: Vec<Complex>,
    src: String,
    all_have_tag: bool,
    needs_id: bool,
    needs_class: bool,
    uses_disabled: bool,
    single_tag: Option<TagId>,
    tag_bloom: Option<u64>,
    requires_attrs: bool,
    required_anc_bloom: u64,
    #[cfg_attr(not(feature = "engine-stream"), allow(dead_code))]
    pure_anc_tag: Option<TagId>,
    pure_class: Option<Box<str>>,
    pure_tag: Option<TagId>,
}

// ---------------------------------------------------------------------------------------------
// parsing
// ---------------------------------------------------------------------------------------------

/// `:not(:not(...))` nesting limit (see xpath::parser::MAX_DEPTH).
const MAX_NEST: usize = 32;

struct P<'s> {
    b: &'s [u8],
    s: &'s str,
    i: usize,
    depth: usize,
}

fn is_ident_start(c: u8) -> bool {
    c.is_ascii_alphabetic() || c == b'_' || c == b'-' || c >= 0x80 || c == b'\\'
}

impl<'s> P<'s> {
    fn eof(&self) -> bool {
        self.i >= self.b.len()
    }
    fn peek(&self) -> Option<u8> {
        self.b.get(self.i).copied()
    }
    fn skip_ws(&mut self) -> bool {
        let start = self.i;
        loop {
            while matches!(self.peek(), Some(c) if c.is_ascii_whitespace()) {
                self.i += 1;
            }
            if self.b.get(self.i..self.i + 2) == Some(b"/*") {
                self.i += 2;
                while self.i < self.b.len() && self.b.get(self.i..self.i + 2) != Some(b"*/") {
                    self.i += 1;
                }
                if self.b.get(self.i..self.i + 2) == Some(b"*/") {
                    self.i += 2;
                }
                continue;
            }
            break;
        }
        self.i > start
    }
    fn eat(&mut self, c: u8) -> bool {
        if self.peek() == Some(c) {
            self.i += 1;
            true
        } else {
            false
        }
    }
    fn err<T>(&self, what: &str) -> Result<T, String> {
        Err(format!("{what} at position {} in {:?}", self.i, self.s))
    }

    fn ident(&mut self) -> Result<String, String> {
        let mut buf: Vec<u8> = Vec::new();
        loop {
            match self.peek() {
                Some(c) if c.is_ascii_alphanumeric() || c == b'-' || c == b'_' || c >= 0x80 => {
                    buf.push(c);
                    self.i += 1;
                }
                Some(b'\\') => {
                    self.i += 1;
                    match self.peek() {
                        Some(c) => {
                            buf.push(c);
                            self.i += 1;
                        }
                        None => return self.err("dangling escape"),
                    }
                }
                _ => break,
            }
        }
        if buf.is_empty() {
            return self.err("expected an identifier");
        }
        String::from_utf8(buf).map_err(|_| "invalid utf-8 in selector".to_string())
    }

    fn quoted(&mut self, q: u8) -> Result<String, String> {
        self.i += 1; // opening quote
        let mut buf: Vec<u8> = Vec::new();
        loop {
            match self.peek() {
                None => return self.err("unterminated string"),
                Some(c) if c == q => {
                    self.i += 1;
                    break;
                }
                Some(b'\\') => {
                    self.i += 1;
                    if let Some(c) = self.peek() {
                        buf.push(c);
                        self.i += 1;
                    }
                }
                Some(c) => {
                    buf.push(c);
                    self.i += 1;
                }
            }
        }
        String::from_utf8(buf).map_err(|_| "invalid utf-8 in selector".to_string())
    }

    fn paren_arg_raw(&mut self) -> Result<String, String> {
        let start = self.i;
        let mut depth = 1usize;
        let mut in_class = false;
        while self.i < self.b.len() {
            let c = self.b[self.i];
            if c == b'\\' && self.i + 1 < self.b.len() {
                self.i += 2;
                continue;
            }
            if in_class {
                if c == b']' {
                    in_class = false;
                }
                self.i += 1;
                continue;
            }
            if c == b'[' {
                in_class = true;
            } else if c == b'(' {
                depth += 1;
            } else if c == b')' {
                depth -= 1;
                if depth == 0 {
                    let out = self.s[start..self.i].to_string();
                    self.i += 1;
                    return Ok(out);
                }
            }
            self.i += 1;
        }
        self.err("expected ')'")
    }

    fn text_or_ident_arg(&mut self) -> Result<String, String> {
        if !self.eat(b'(') {
            return self.err("expected '('");
        }
        self.skip_ws();
        let text = match self.peek() {
            Some(q) if q == b'"' || q == b'\'' => self.quoted(q)?,
            _ => {
                let start = self.i;
                while matches!(self.peek(), Some(c) if c != b')') {
                    self.i += 1;
                }
                self.s[start..self.i].trim().to_string()
            }
        };
        self.skip_ws();
        if !self.eat(b')') {
            return self.err("expected ')'");
        }
        Ok(text)
    }

    fn attr(&mut self) -> Result<AttrSel, String> {
        self.skip_ws();
        let first = self.ident()?;
        let name = if self.peek() == Some(b'|') && self.b.get(self.i + 1) != Some(&b'=') {
            self.i += 1;
            let local = self.ident()?;
            format!("{first}:{local}").to_ascii_lowercase()
        } else if self.eat(b':') {
            let local = self.ident()?;
            format!("{first}:{local}").to_ascii_lowercase()
        } else {
            first.to_ascii_lowercase()
        };
        self.skip_ws();
        if self.eat(b']') {
            return Ok(AttrSel {
                name,
                op: AttrOp::Exists,
                value: String::new(),
                ci: false,
                re: None,
            });
        }
        let op = if self.eat(b'=') {
            AttrOp::Eq
        } else {
            let c = self.peek();
            self.i += 1;
            if !self.eat(b'=') {
                return self.err("expected '=' in attribute selector");
            }
            match c {
                Some(b'!') => AttrOp::NotEq,
                Some(b'~') => AttrOp::Includes,
                Some(b'|') => AttrOp::Dash,
                Some(b'^') => AttrOp::Prefix,
                Some(b'$') => AttrOp::Suffix,
                Some(b'*') => AttrOp::Substr,
                Some(b'#') => AttrOp::Regex,
                _ => return self.err("unknown attribute operator"),
            }
        };
        self.skip_ws();
        let value = match op {
            AttrOp::Regex => {
                if self.eat(b'(') {
                    self.paren_arg_raw()?
                } else {
                    match self.peek() {
                        Some(q) if q == b'"' || q == b'\'' => self.quoted(q)?,
                        _ => {
                            let start = self.i;
                            while matches!(self.peek(), Some(c) if c != b']' && !c.is_ascii_whitespace()) {
                                self.i += 1;
                            }
                            self.s[start..self.i].to_string()
                        }
                    }
                }
            }
            _ => match self.peek() {
                Some(q) if q == b'"' || q == b'\'' => self.quoted(q)?,
                _ => {
                    let start = self.i;
                    while matches!(self.peek(), Some(c) if c != b']' && !c.is_ascii_whitespace()) {
                        self.i += 1;
                    }
                    self.s[start..self.i].to_string()
                }
            },
        };
        self.skip_ws();
        let mut ci = false;
        if matches!(self.peek(), Some(b'i') | Some(b'I')) {
            ci = true;
            self.i += 1;
            self.skip_ws();
        } else if matches!(self.peek(), Some(b's') | Some(b'S')) {
            self.i += 1;
            self.skip_ws();
        }
        if !self.eat(b']') {
            return self.err("expected ']'");
        }
        let re = if op == AttrOp::Regex {
            let norm = normalize_css_regex(&value);
            let pat = if ci { format!("(?i){norm}") } else { norm };
            Some(regex::Regex::new(&pat).map_err(|e| format!("invalid regex in [{name}#=]: {e}"))?)
        } else {
            None
        };
        Ok(AttrSel {
            name,
            op,
            value,
            ci,
            re,
        })
    }

    fn parse_nth_or_of(&mut self, name: &str) -> Result<(i32, i32, Option<Vec<Complex>>), String> {
        if !self.eat(b'(') {
            return self.err("expected '('");
        }
        let raw = self.paren_arg_raw()?;
        // Look for top-level whitespace + `of` + whitespace outside nested parens/brackets/quotes.
        let bytes = raw.as_bytes();
        let mut pdepth = 0usize;
        let mut bdepth = 0usize;
        let mut quote: Option<u8> = None;
        let mut split_at: Option<usize> = None;
        let mut idx = 0usize;
        while idx < bytes.len() {
            let c = bytes[idx];
            if c == b'\\' && idx + 1 < bytes.len() {
                idx += 2;
                continue;
            }
            if let Some(q) = quote {
                if c == q {
                    quote = None;
                }
                idx += 1;
                continue;
            }
            if c == b'"' || c == b'\'' {
                quote = Some(c);
                idx += 1;
                continue;
            }
            match c {
                b'(' => pdepth += 1,
                b')' => pdepth = pdepth.saturating_sub(1),
                b'[' => bdepth += 1,
                b']' => bdepth = bdepth.saturating_sub(1),
                _ if pdepth == 0 && bdepth == 0 && c.is_ascii_whitespace() => {
                    let mut k = idx + 1;
                    while k < bytes.len() && bytes[k].is_ascii_whitespace() {
                        k += 1;
                    }
                    if k + 3 <= bytes.len()
                        && (bytes[k] == b'o' || bytes[k] == b'O')
                        && (bytes[k + 1] == b'f' || bytes[k + 1] == b'F')
                        && bytes[k + 2].is_ascii_whitespace()
                    {
                        split_at = Some(idx);
                        break;
                    }
                }
                _ => {}
            }
            idx += 1;
        }
        if let Some(sp) = split_at {
            let nth_part = &raw[..sp];
            let (a, b) = parse_nth(nth_part).ok_or_else(|| format!("bad :{name} argument {raw:?}"))?;
            let after_ws = raw[sp..].trim_start();
            let sel_part = after_ws[2..].trim();
            if sel_part.is_empty() {
                return Err(format!("bad :{name} argument {raw:?}: expected selector list after 'of'"));
            }
            self.depth += 1;
            if self.depth > MAX_NEST {
                return Err(format!(":{name}(...) is nested too deeply"));
            }
            let list = parse_complex_list_strict(sel_part, self.depth)?;
            self.depth -= 1;
            Ok((a, b, Some(list)))
        } else {
            let (a, b) = parse_nth(&raw).ok_or_else(|| format!("bad :{name} argument {raw:?}"))?;
            Ok((a, b, None))
        }
    }

    fn forgiving_selector_list_arg(&mut self, name: &str) -> Result<Vec<Complex>, String> {
        if !self.eat(b'(') {
            return self.err("expected '('");
        }
        let raw = self.paren_arg_raw()?;
        self.depth += 1;
        if self.depth > MAX_NEST {
            return Err(format!(":{name}(...) is nested too deeply"));
        }
        let branches = split_top_level_commas(&raw);
        let mut list = Vec::new();
        for branch in branches {
            let t = branch.trim();
            if t.is_empty() {
                continue;
            }
            let mut sub = P { b: t.as_bytes(), s: t, i: 0, depth: self.depth };
            sub.skip_ws();
            if let Ok(cx) = sub.complex(false) {
                sub.skip_ws();
                if sub.eof() {
                    list.push(cx);
                }
            }
        }
        self.depth -= 1;
        Ok(list)
    }

    fn parse_nth_arg(&mut self, name: &str) -> Result<(i32, i32), String> {
        if !self.eat(b'(') {
            return self.err("expected '('");
        }
        let start = self.i;
        while matches!(self.peek(), Some(c) if c != b')') {
            self.i += 1;
        }
        let src = self.s;
        let arg = &src[start..self.i];
        if !self.eat(b')') {
            return self.err("expected ')'");
        }
        parse_nth(arg).ok_or_else(|| format!("bad :{name} argument {arg:?}"))
    }

    fn selector_list_arg(&mut self, name: &str) -> Result<Vec<Complex>, String> {
        if !self.eat(b'(') {
            return self.err("expected '('");
        }
        self.depth += 1;
        if self.depth > MAX_NEST {
            return Err(format!(":{name}(...) is nested too deeply"));
        }
        let mut list = Vec::new();
        loop {
            self.skip_ws();
            list.push(self.complex(true)?);
            self.skip_ws();
            if self.eat(b',') {
                continue;
            }
            if !self.eat(b')') {
                return self.err("expected ')'");
            }
            break;
        }
        self.depth -= 1;
        Ok(list)
    }

    fn pseudo(&mut self) -> Result<Pseudo, String> {
        if self.peek() == Some(b':') {
            return self.err("pseudo-elements (::x) are not supported");
        }
        let name = self.ident()?.to_ascii_lowercase();
        Ok(match name.as_str() {
            "first-child" => Pseudo::FirstChild,
            "last-child" => Pseudo::LastChild,
            "only-child" => Pseudo::OnlyChild,
            "first-of-type" => Pseudo::FirstOfType,
            "last-of-type" => Pseudo::LastOfType,
            "only-of-type" => Pseudo::OnlyOfType,
            "empty" => Pseudo::Empty,
            "parent" => Pseudo::Parent,
            "root" => Pseudo::Root,
            "scope" => Pseudo::Scope,
            "any-link" => Pseudo::AnyLink,
            "link" => Pseudo::Link,
            "checked" => Pseudo::Checked,
            "disabled" => Pseudo::Disabled,
            "enabled" => Pseudo::Enabled,
            "required" => Pseudo::Required,
            "optional" => Pseudo::Optional,
            "read-only" => Pseudo::ReadOnly,
            "read-write" => Pseudo::ReadWrite,
            "placeholder-shown" => Pseudo::PlaceholderShown,
            "default" => Pseudo::DefaultPseudo,
            "indeterminate" => Pseudo::Indeterminate,
            "input" => Pseudo::Input,
            "header" => Pseudo::Header,
            "button" => Pseudo::Button,
            "text" => Pseudo::TextInput,
            "selected" => Pseudo::Selected,
            "lang" => Pseudo::Lang(self.text_or_ident_arg()?.to_ascii_lowercase()),
            "nth-child" => match self.parse_nth_or_of("nth-child")? {
                (a, b, Some(list)) => Pseudo::NthOf(a, b, list),
                (a, b, None) => Pseudo::Nth(a, b),
            },
            "nth-last-child" => match self.parse_nth_or_of("nth-last-child")? {
                (a, b, Some(list)) => Pseudo::NthLastOf(a, b, list),
                (a, b, None) => Pseudo::NthLastChild(a, b),
            },
            "nth-of-type" => {
                let (a, b) = self.parse_nth_arg("nth-of-type")?;
                Pseudo::NthOfType(a, b)
            }
            "nth-last-of-type" => {
                let (a, b) = self.parse_nth_arg("nth-last-of-type")?;
                Pseudo::NthLastOfType(a, b)
            }
            "not" => Pseudo::Not(self.selector_list_arg("not")?),
            "is" | "where" => {
                let list = self.forgiving_selector_list_arg(&name)?;
                if list.is_empty() {
                    Pseudo::Never
                } else {
                    Pseudo::Is(list)
                }
            }
            "has" | "haschild" => {
                let default_lead = if name == "haschild" { Comb::Child } else { Comb::Descendant };
                if !self.eat(b'(') {
                    return self.err("expected '('");
                }
                self.depth += 1;
                if self.depth > MAX_NEST {
                    return self.err(format!(":{name}(...) is nested too deeply").as_str());
                }
                let mut rels = Vec::new();
                loop {
                    rels.push(self.relative_with_lead(default_lead)?);
                    self.skip_ws();
                    if self.eat(b',') {
                        continue;
                    }
                    if !self.eat(b')') {
                        return self.err("expected ')'");
                    }
                    break;
                }
                self.depth -= 1;
                Pseudo::Has(rels)
            }
            "contains" | "-soup-contains" => Pseudo::Contains(self.text_or_ident_arg()?),
            "containsown" => Pseudo::ContainsOwn(self.text_or_ident_arg()?),
            "matches" | "matchesown" => {
                if !self.eat(b'(') {
                    return self.err("expected '('");
                }
                let raw = self.paren_arg_raw()?;
                let trimmed = raw.trim();
                let inner = if trimmed.len() >= 2
                    && ((trimmed.starts_with('"') && trimmed.ends_with('"'))
                        || (trimmed.starts_with('\'') && trimmed.ends_with('\'')))
                {
                    &trimmed[1..trimmed.len() - 1]
                } else {
                    trimmed
                };
                let pat = normalize_css_regex(inner);
                let re = regex::Regex::new(&pat)
                    .map_err(|e| format!("invalid regex in :{name}: {e}"))?;
                if name == "matches" {
                    Pseudo::Matches(re)
                } else {
                    Pseudo::MatchesOwn(re)
                }
            }
            other => return Err(format!("unsupported pseudo-class :{other}")),
        })
    }

    fn compound(&mut self) -> Result<Compound, String> {
        let mut c = Compound::default();
        let mut any = false;
        if self.eat(b'*') {
            if self.eat(b'|') {
                if self.eat(b'*') {
                    // `* | *` matches any element
                } else if self.peek().map_or(false, is_ident_start) {
                    c.tag = Some(TagSel::AnyNs(self.ident()?.to_ascii_lowercase()));
                } else {
                    return self.err("expected tag name or '*' after '*|'");
                }
            }
            any = true;
        } else if self.eat(b'|') {
            if self.eat(b'*') {
                c.tag = Some(TagSel::AnyNoNs);
            } else if self.peek().map_or(false, is_ident_start) {
                c.tag = Some(TagSel::NoNs(self.ident()?.to_ascii_lowercase()));
            } else {
                return self.err("expected tag name after '|'");
            }
            any = true;
        } else if self.peek().map_or(false, is_ident_start) {
            let first = self.ident()?.to_ascii_lowercase();
            if self.eat(b'|') {
                if self.eat(b'*') {
                    c.tag = Some(TagSel::AnyPrefix(first));
                } else if self.peek().map_or(false, is_ident_start) {
                    c.tag = Some(TagSel::Exact(
                        None,
                        format!("{first}:{}", self.ident()?.to_ascii_lowercase()),
                    ));
                } else {
                    return self.err("expected tag name or '*' after '|'");
                }
            } else {
                let tid = TagId::from_name(&first);
                let opt = if tid == TagId::UNKNOWN { None } else { Some(tid) };
                c.tag = Some(TagSel::Exact(opt, first));
            }
            any = true;
        }
        loop {
            match self.peek() {
                Some(b'#') => {
                    self.i += 1;
                    c.id = Some(self.ident()?);
                }
                Some(b'.') => {
                    self.i += 1;
                    c.classes.push(self.ident()?);
                }
                Some(b'[') => {
                    self.i += 1;
                    let a = self.attr()?;
                    c.attrs.push(a);
                }
                Some(b':') => {
                    self.i += 1;
                    let p = self.pseudo()?;
                    c.pseudos.push(p);
                }
                _ => break,
            }
            any = true;
        }
        if !any {
            return self.err("expected a selector");
        }
        Ok(c)
    }

    /// One relative selector inside `:has(...)` / `:haschild(...)`: optional leading combinator, then a chain of compounds.
    fn relative_with_lead(&mut self, default_lead: Comb) -> Result<Rel, String> {
        self.skip_ws();
        let lead = if self.eat(b'>') {
            Comb::Child
        } else if self.eat(b'+') {
            Comb::Adjacent
        } else if self.eat(b'~') {
            Comb::General
        } else {
            default_lead
        };
        self.skip_ws();
        let mut compounds = vec![self.compound()?];
        let mut combs: Vec<Comb> = Vec::new();
        loop {
            let ws = self.skip_ws();
            if matches!(self.peek(), None | Some(b',') | Some(b')')) {
                break;
            }
            let comb = if self.eat(b'>') {
                Comb::Child
            } else if self.eat(b'+') {
                Comb::Adjacent
            } else if self.eat(b'~') {
                Comb::General
            } else if ws {
                Comb::Descendant
            } else {
                return self.err("unexpected character");
            };
            self.skip_ws();
            combs.push(comb);
            compounds.push(self.compound()?);
        }
        Ok(Rel {
            lead,
            compounds,
            combs,
        })
    }

    fn complex(&mut self, in_parens: bool) -> Result<Complex, String> {
        let mut compounds = vec![self.compound()?];
        let mut combs: Vec<Comb> = Vec::new();
        loop {
            let ws = self.skip_ws();
            if matches!(self.peek(), None | Some(b',')) || (in_parens && self.peek() == Some(b')')) {
                break;
            }
            let comb = if self.eat(b'>') {
                Comb::Child
            } else if self.eat(b'+') {
                Comb::Adjacent
            } else if self.eat(b'~') {
                Comb::General
            } else if ws {
                Comb::Descendant
            } else {
                return self.err("unexpected character");
            };
            self.skip_ws();
            combs.push(comb);
            compounds.push(self.compound()?);
        }
        let n = compounds.len();
        let mut parts = Vec::with_capacity(n);
        for (k, compound) in compounds.into_iter().rev().enumerate() {
            let comb = if k + 1 < n {
                combs[n - 2 - k]
            } else {
                Comb::Descendant
            };
            parts.push(Part { compound, comb });
        }
        Ok(Complex { parts })
    }
}

fn split_top_level_commas(raw: &str) -> Vec<&str> {
    let b = raw.as_bytes();
    let mut out = Vec::new();
    let mut start = 0usize;
    let mut i = 0usize;
    let mut pdepth = 0usize;
    let mut bdepth = 0usize;
    let mut quote: Option<u8> = None;
    while i < b.len() {
        let c = b[i];
        if c == b'\\' && i + 1 < b.len() {
            i += 2;
            continue;
        }
        if let Some(q) = quote {
            if c == q {
                quote = None;
            }
            i += 1;
            continue;
        }
        if c == b'"' || c == b'\'' {
            quote = Some(c);
            i += 1;
            continue;
        }
        match c {
            b'(' => pdepth += 1,
            b')' => pdepth = pdepth.saturating_sub(1),
            b'[' => bdepth += 1,
            b']' => bdepth = bdepth.saturating_sub(1),
            b',' if pdepth == 0 && bdepth == 0 => {
                out.push(&raw[start..i]);
                start = i + 1;
            }
            _ => {}
        }
        i += 1;
    }
    out.push(&raw[start..]);
    out
}

fn parse_complex_list_strict(src: &str, depth: usize) -> Result<Vec<Complex>, String> {
    let mut p = P { b: src.as_bytes(), s: src, i: 0, depth };
    let mut list = Vec::new();
    loop {
        p.skip_ws();
        list.push(p.complex(false)?);
        p.skip_ws();
        if p.eat(b',') {
            continue;
        }
        if p.eof() {
            break;
        }
        return p.err("unexpected character");
    }
    Ok(list)
}

/// `an+b`, `odd`, `even`, `n`, `3`
fn parse_nth(arg: &str) -> Option<(i32, i32)> {
    let t: String = arg
        .chars()
        .filter(|c| !c.is_whitespace())
        .collect::<String>()
        .to_ascii_lowercase();
    match t.as_str() {
        "odd" => return Some((2, 1)),
        "even" => return Some((2, 0)),
        _ => {}
    }
    if let Some(npos) = t.find('n') {
        let (a_s, rest) = (&t[..npos], &t[npos + 1..]);
        let a = match a_s {
            "" | "+" => 1,
            "-" => -1,
            s => s.parse::<i32>().ok()?,
        };
        let b = if rest.is_empty() {
            0
        } else {
            rest.parse::<i32>().ok()?
        };
        Some((a, b))
    } else {
        Some((0, t.parse::<i32>().ok()?))
    }
}

fn nth_matches(a: i32, b: i32, idx: usize) -> bool {
    // i64: `idx - b` and `d % a` cannot overflow for any i32 `a`/`b` (i32::MIN % -1 panics in i32)
    let Ok(idx) = i64::try_from(idx) else {
        return false;
    };
    let (a, b) = (i64::from(a), i64::from(b));
    if a == 0 {
        idx == b
    } else {
        let d = idx - b;
        d % a == 0 && d / a >= 0
    }
}

impl Selector {
    pub fn parse(src: &str) -> Result<Selector, String> {
        let mut p = P {
            b: src.as_bytes(),
            s: src,
            i: 0,
            depth: 0,
        };
        let mut alts = Vec::new();
        loop {
            p.skip_ws();
            alts.push(p.complex(false)?);
            p.skip_ws();
            if p.eat(b',') {
                continue;
            }
            if p.eof() {
                break;
            }
            return p.err("unexpected character");
        }
        let all_have_tag = alts.iter().all(|c| c.parts[0].compound.tag.is_some());
        let needs_id = alts.iter().any(|c| c.parts[0].compound.id.is_some());
        let needs_class = alts
            .iter()
            .any(|c| !c.parts[0].compound.classes.is_empty());
        let uses_disabled = alts.iter().any(complex_uses_disabled);
        let mut single_tag: Option<TagId> = None;
        for (idx, c) in alts.iter().enumerate() {
            match c.parts[0].compound.tag {
                Some(TagSel::Exact(Some(tid), _)) => {
                    if idx == 0 {
                        single_tag = Some(tid);
                    } else if single_tag != Some(tid) {
                        single_tag = None;
                        break;
                    }
                }
                _ => {
                    single_tag = None;
                    break;
                }
            }
        }
        let tag_bloom = if alts
            .iter()
            .all(|c| matches!(c.parts[0].compound.tag, Some(TagSel::Exact(Some(_), _))))
        {
            let mut mask = 0u64;
            for c in &alts {
                if let Some(TagSel::Exact(Some(tid), _)) = c.parts[0].compound.tag {
                    mask |= tid.bloom_bit();
                }
            }
            Some(mask)
        } else {
            None
        };
        let requires_attrs = alts.iter().all(|c| compound_requires_attrs(&c.parts[0].compound));
        let mut req_anc = u64::MAX;
        for c in &alts {
            let mut alt_req = 0u64;
            let mut k = 0;
            while k + 1 < c.parts.len() && matches!(c.parts[k].comb, Comb::Descendant | Comb::Child)
            {
                if let Some(TagSel::Exact(Some(tid), _)) = c.parts[k + 1].compound.tag {
                    alt_req |= tid.bloom_bit();
                }
                k += 1;
            }
            req_anc &= alt_req;
        }
        let required_anc_bloom = if alts.is_empty() { 0 } else { req_anc };
        let pure_anc_tag = if alts.len() == 1
            && alts[0].parts.len() == 2
            && alts[0].parts[0].comb == Comb::Descendant
        {
            let anc = &alts[0].parts[1].compound;
            if anc.id.is_none()
                && anc.classes.is_empty()
                && anc.attrs.is_empty()
                && anc.pseudos.is_empty()
            {
                match anc.tag {
                    Some(TagSel::Exact(Some(tid), _)) if tid.has_exact_bloom_bit() => Some(tid),
                    _ => None,
                }
            } else {
                None
            }
        } else {
            None
        };
        let pure_class = if alts.len() == 1 && alts[0].parts.len() == 1 {
            let c = &alts[0].parts[0].compound;
            if c.tag.is_none()
                && c.id.is_none()
                && c.classes.len() == 1
                && c.attrs.is_empty()
                && c.pseudos.is_empty()
            {
                Some(c.classes[0].as_str().into())
            } else {
                None
            }
        } else {
            None
        };
        let pure_tag = if let (Some(tid), true) = (single_tag, alts.len() == 1 && alts[0].parts.len() == 1) {
            let c = &alts[0].parts[0].compound;
            if c.id.is_none() && c.classes.is_empty() && c.attrs.is_empty() && c.pseudos.is_empty() {
                Some(tid)
            } else {
                None
            }
        } else {
            None
        };
        Ok(Selector {
            alts,
            src: src.to_string(),
            all_have_tag,
            needs_id,
            needs_class,
            uses_disabled,
            single_tag,
            tag_bloom,
            requires_attrs,
            required_anc_bloom,
            pure_anc_tag,
            pure_class,
            pure_tag,
        })
    }

    pub fn source(&self) -> &str {
        &self.src
    }

    pub fn matches<E: ElemView>(&self, e: &E) -> bool {
        self.alts.iter().any(|c| match_complex(c, 0, e))
    }

    /// Single-pass match using pre-extracted raw `id` and `class` attributes for the rightmost compound.
    #[inline]
    pub fn matches_with_raw_id_class<E: ElemView>(
        &self,
        e: &E,
        name: &str,
        raw_id: Option<&str>,
        raw_class: Option<&str>,
    ) -> bool {
        if let Some(want_cls) = self.pure_class.as_deref() {
            return match raw_class {
                Some(cls) if !cls.contains('&') => class_has_token(cls, want_cls),
                Some(_) => match e.attr("class") {
                    Some(cls) => class_has_token(&cls, want_cls),
                    None => false,
                },
                None => false,
            };
        }
        if let Some(want_tid) = self.pure_tag {
            if let Some(ht) = e.tag_id() {
                return want_tid.0 == ht;
            }
        }
        self.alts
            .iter()
            .any(|c| match_complex_fast(c, e, name, raw_id, raw_class))
    }

    /// Single-pass match of only the rightmost compound when the ancestor combinator is proven by `pure_anc_tag`.
    #[cfg_attr(not(feature = "engine-stream"), allow(dead_code))]
    #[inline]
    pub(crate) fn matches_compound0_with_raw_id_class<E: ElemView>(
        &self,
        e: &E,
        name: &str,
        raw_id: Option<&str>,
        raw_class: Option<&str>,
    ) -> bool {
        match_compound_fast(&self.alts[0].parts[0].compound, e, name, raw_id, raw_class)
    }

    #[cfg_attr(not(feature = "engine-stream"), allow(dead_code))]
    #[inline]
    pub(crate) fn pure_class(&self) -> Option<&str> {
        self.pure_class.as_deref()
    }

    #[cfg_attr(not(feature = "engine-stream"), allow(dead_code))]
    #[inline]
    pub(crate) fn pure_tag(&self) -> Option<TagId> {
        self.pure_tag
    }

    #[inline]
    pub(crate) fn single_tag(&self) -> Option<TagId> {
        self.single_tag
    }

    #[inline]
    pub(crate) fn tag_bloom(&self) -> Option<u64> {
        self.tag_bloom
    }

    #[inline]
    pub(crate) fn requires_attrs(&self) -> bool {
        self.requires_attrs
    }

    #[cfg_attr(not(feature = "engine-stream"), allow(dead_code))]
    #[inline]
    pub(crate) fn required_anc_bloom(&self) -> u64 {
        self.required_anc_bloom
    }

    #[cfg_attr(not(feature = "engine-stream"), allow(dead_code))]
    #[inline]
    pub(crate) fn pure_anc_tag(&self) -> Option<TagId> {
        self.pure_anc_tag
    }

    /// Cheap tag-only pre-filter from the rightmost compound of every alternative.
    #[inline]
    pub fn may_match_tag(&self, name: &str) -> bool {
        if !self.all_have_tag {
            return true;
        }
        self.alts
            .iter()
            .any(|c| c.parts[0].compound.tag.as_ref().map_or(true, |t| t.matches(name)))
    }

    #[inline]
    pub(crate) fn may_match_tag_with_id(&self, tid: Option<TagId>, name: &str) -> bool {
        if !self.all_have_tag {
            return true;
        }
        if let (Some(mask), Some(t)) = (self.tag_bloom, tid) {
            return (mask & t.bloom_bit()) != 0;
        }
        let tid_u8 = tid.map(|t| t.0);
        self.alts.iter().any(|c| {
            c.parts[0]
                .compound
                .tag
                .as_ref()
                .map_or(true, |t| t.matches_with_id(tid_u8, name))
        })
    }

    /// Whether any rightmost alternative inspects `id` or `class`.
    #[inline]
    pub fn hint_needs(&self) -> (bool, bool) {
        (self.needs_id, self.needs_class)
    }

    /// Cheap *necessary* condition, from the rightmost compound of each alternative, using only values the
    /// caller already has (tag name, raw `id` and `class` attribute). `false` => `matches` would be `false`.
    /// Lets a fused matcher skip most selectors without touching the ancestor chain or re-parsing attributes.
    pub fn may_match(&self, name: &str, id: Option<&str>, class: Option<&str>) -> bool {
        self.alts
            .iter()
            .any(|c| hint_ok(&c.parts[0].compound, name, id, class))
    }

    /// Does the selector use `:scope`?
    pub fn uses_scope(&self) -> bool {
        self.src.to_ascii_lowercase().contains(":scope")
    }

    /// Why this selector cannot run on a forward-only stream (`None` = it can).
    pub fn stream_unsupported(&self) -> Option<&'static str> {
        for c in &self.alts {
            if let Some(why) = complex_stream_unsupported(c) {
                return Some(why);
            }
        }
        None
    }

    /// True if matching this selector may call [`ElemView::type_index`] (`:first-of-type` / `:nth-of-type`).
    pub fn uses_type_index(&self) -> bool {
        self.alts.iter().any(complex_uses_type_index)
    }

    /// True if matching this selector may check `:disabled` / `:enabled` (`<legend>` state matters).
    #[inline]
    pub fn uses_disabled(&self) -> bool {
        self.uses_disabled
    }
}

#[inline]
fn compound_requires_attrs(c: &Compound) -> bool {
    c.id.is_some()
        || !c.classes.is_empty()
        || c.attrs.iter().any(|a| a.op != AttrOp::NotEq)
        || c.pseudos.iter().any(|p| {
            matches!(
                p,
                Pseudo::AnyLink
                    | Pseudo::Link
                    | Pseudo::Selected
                    | Pseudo::Checked
                    | Pseudo::Required
                    | Pseudo::PlaceholderShown
            )
        })
}

#[inline]
pub(crate) fn class_has_token(cls: &str, want: &str) -> bool {
    let cb = cls.as_bytes();
    let wb = want.as_bytes();
    let wlen = wb.len();
    if cb.len() < wlen || wlen == 0 {
        return false;
    }
    if cb.len() == wlen {
        return cb == wb;
    }
    let mut i = 0;
    let n = cb.len();
    while i < n {
        while i < n && cb[i].is_ascii_whitespace() {
            i += 1;
        }
        let start = i;
        while i < n && !cb[i].is_ascii_whitespace() {
            i += 1;
        }
        if i - start == wlen && &cb[start..i] == wb {
            return true;
        }
    }
    false
}

fn hint_ok(c: &Compound, name: &str, id: Option<&str>, class: Option<&str>) -> bool {
    if let Some(t) = &c.tag {
        if !t.matches(name) {
            return false;
        }
    }
    if let Some(want) = &c.id {
        match id {
            None => return false,
            Some(v) if !v.contains('&') && v != want.as_str() => return false,
            _ => {}
        }
    }
    if !c.classes.is_empty() {
        match class {
            None => return false,
            Some(cls) if !cls.contains('&') => {
                for w in &c.classes {
                    if !class_has_token(cls, w.as_str()) {
                        return false;
                    }
                }
            }
            _ => {}
        }
    }
    true
}

fn complex_stream_unsupported(c: &Complex) -> Option<&'static str> {
    for p in &c.parts {
        if matches!(p.comb, Comb::Adjacent | Comb::General) {
            return Some("sibling combinators (+, ~)");
        }
        if let Some(why) = compound_stream_unsupported(&p.compound) {
            return Some(why);
        }
    }
    None
}

fn compound_stream_unsupported(c: &Compound) -> Option<&'static str> {
    for p in &c.pseudos {
        match p {
            Pseudo::LastChild
            | Pseudo::LastOfType
            | Pseudo::OnlyChild
            | Pseudo::OnlyOfType
            | Pseudo::NthOf(..)
            | Pseudo::NthLastOf(..)
            | Pseudo::NthLastChild(..)
            | Pseudo::NthLastOfType(..)
            | Pseudo::Empty
            | Pseudo::Parent
            | Pseudo::Has(_)
            | Pseudo::Contains(_)
            | Pseudo::ContainsOwn(_)
            | Pseudo::Matches(_)
            | Pseudo::MatchesOwn(_) => {
                return Some(":has / :contains / :last-child / :only-child / :empty");
            }
            Pseudo::Not(list) | Pseudo::Is(list) => {
                for cx in list {
                    if let Some(why) = complex_stream_unsupported(cx) {
                        return Some(why);
                    }
                }
            }
            _ => {}
        }
    }
    None
}

fn complex_uses_type_index(c: &Complex) -> bool {
    c.parts.iter().any(|p| compound_uses_type_index(&p.compound))
}

fn compound_uses_type_index(c: &Compound) -> bool {
    c.pseudos.iter().any(|p| match p {
        Pseudo::FirstOfType | Pseudo::NthOfType(..) => true,
        Pseudo::Not(list) | Pseudo::Is(list) | Pseudo::NthOf(_, _, list) | Pseudo::NthLastOf(_, _, list) => {
            list.iter().any(complex_uses_type_index)
        }
        Pseudo::Has(rels) => rels.iter().any(|r| r.compounds.iter().any(compound_uses_type_index)),
        _ => false,
    })
}

fn complex_uses_disabled(c: &Complex) -> bool {
    c.parts.iter().any(|p| compound_uses_disabled(&p.compound))
}

fn compound_uses_disabled(c: &Compound) -> bool {
    c.pseudos.iter().any(|p| match p {
        Pseudo::Disabled | Pseudo::Enabled | Pseudo::ReadOnly | Pseudo::ReadWrite => true,
        Pseudo::Not(list) | Pseudo::Is(list) | Pseudo::NthOf(_, _, list) | Pseudo::NthLastOf(_, _, list) => {
            list.iter().any(complex_uses_disabled)
        }
        Pseudo::Has(rels) => rels.iter().any(|r| r.compounds.iter().any(compound_uses_disabled)),
        _ => false,
    })
}

// ---------------------------------------------------------------------------------------------
// matching (right-to-left)
// ---------------------------------------------------------------------------------------------

fn match_combinator<E: ElemView>(c: &Complex, k: usize, e: &E) -> bool {
    if k + 1 == c.parts.len() {
        return true;
    }
    match c.parts[k].comb {
        Comb::Child => e.parent().map_or(false, |p| match_complex(c, k + 1, &p)),
        Comb::Descendant => {
            let mut cur = e.parent();
            while let Some(p) = cur {
                if match_complex(c, k + 1, &p) {
                    return true;
                }
                cur = p.parent();
            }
            false
        }
        Comb::Adjacent => e
            .prev_sibling()
            .map_or(false, |s| match_complex(c, k + 1, &s)),
        Comb::General => {
            let mut cur = e.prev_sibling();
            while let Some(s) = cur {
                if match_complex(c, k + 1, &s) {
                    return true;
                }
                cur = s.prev_sibling();
            }
            false
        }
    }
}

fn match_complex<E: ElemView>(c: &Complex, k: usize, e: &E) -> bool {
    if !match_compound(&c.parts[k].compound, e) {
        return false;
    }
    match_combinator(c, k, e)
}

fn match_complex_fast<E: ElemView>(
    c: &Complex,
    e: &E,
    name: &str,
    raw_id: Option<&str>,
    raw_class: Option<&str>,
) -> bool {
    if !match_compound_fast(&c.parts[0].compound, e, name, raw_id, raw_class) {
        return false;
    }
    match_combinator(c, 0, e)
}

/// The elements related to `e` by `comb` (children, descendants in document order, next sibling, later siblings).
fn relatives<E: ElemView>(e: &E, comb: Comb, out: &mut Vec<E>) {
    match comb {
        Comb::Child => e.children(out),
        Comb::Descendant => {
            let mut kids: Vec<E> = Vec::new();
            e.children(&mut kids);
            let mut stack: Vec<E> = kids.into_iter().rev().collect();
            while let Some(x) = stack.pop() {
                let mut ch: Vec<E> = Vec::new();
                x.children(&mut ch);
                out.push(x);
                stack.extend(ch.into_iter().rev());
            }
        }
        Comb::Adjacent => {
            if let Some(n) = e.next_sibling() {
                out.push(n);
            }
        }
        Comb::General => {
            let mut cur = e.next_sibling();
            while let Some(n) = cur {
                cur = n.next_sibling();
                out.push(n);
            }
        }
    }
}

/// Left-to-right matching of a `:has` chain starting at `cur` (which must match `rel.compounds[k]`).
fn match_fwd<E: ElemView>(rel: &Rel, k: usize, cur: &E) -> bool {
    if !match_compound(&rel.compounds[k], cur) {
        return false;
    }
    if k + 1 == rel.compounds.len() {
        return true;
    }
    let mut next: Vec<E> = Vec::new();
    relatives(cur, rel.combs[k], &mut next);
    next.iter().any(|n| match_fwd(rel, k + 1, n))
}

fn match_has<E: ElemView>(rel: &Rel, e: &E) -> bool {
    let mut first: Vec<E> = Vec::new();
    relatives(e, rel.lead, &mut first);
    first.iter().any(|c| match_fwd(rel, 0, c))
}

fn normalize_css_regex(pat: &str) -> String {
    let mut out = String::with_capacity(pat.len());
    let mut chars = pat.chars();
    while let Some(c) = chars.next() {
        if c == '\\' {
            match chars.next() {
                Some('/') => out.push('/'),
                Some(next) => {
                    out.push('\\');
                    out.push(next);
                }
                None => out.push('\\'),
            }
        } else {
            out.push(c);
        }
    }
    out
}

fn attr_matches(a: &AttrSel, v: &str) -> bool {
    if a.op == AttrOp::Regex {
        return a.re.as_ref().map_or(false, |r| r.is_match(v));
    }
    let (v, want): (Cow<str>, Cow<str>) = if a.ci {
        (
            Cow::Owned(v.to_ascii_lowercase()),
            Cow::Owned(a.value.to_ascii_lowercase()),
        )
    } else {
        (Cow::Borrowed(v), Cow::Borrowed(a.value.as_str()))
    };
    let (v, want): (&str, &str) = (&v, &want);
    match a.op {
        AttrOp::Exists => true,
        AttrOp::Eq => v == want,
        AttrOp::NotEq => v != want,
        AttrOp::Includes => v.split_ascii_whitespace().any(|x| x == want),
        AttrOp::Dash => {
            v == want || (v.starts_with(want) && v.as_bytes().get(want.len()) == Some(&b'-'))
        }
        AttrOp::Prefix => !want.is_empty() && v.starts_with(want),
        AttrOp::Suffix => !want.is_empty() && v.ends_with(want),
        AttrOp::Substr => !want.is_empty() && v.contains(want),
        AttrOp::Regex => false,
    }
}

fn is_disableable(name: &str) -> bool {
    name.eq_ignore_ascii_case("button")
        || name.eq_ignore_ascii_case("input")
        || name.eq_ignore_ascii_case("select")
        || name.eq_ignore_ascii_case("textarea")
        || name.eq_ignore_ascii_case("optgroup")
        || name.eq_ignore_ascii_case("option")
        || name.eq_ignore_ascii_case("fieldset")
}

/// `Some(true)` = `:disabled`, `Some(false)` = `:enabled`, `None` = element cannot be disabled/enabled.
fn elem_disabled<E: ElemView>(e: &E) -> Option<bool> {
    let name = e.name();
    if !is_disableable(name) {
        return None;
    }
    if e.attr("disabled").is_some() {
        return Some(true);
    }
    if name.eq_ignore_ascii_case("option") {
        let mut cur = e.parent();
        while let Some(p) = cur {
            if p.name().eq_ignore_ascii_case("optgroup") && p.attr("disabled").is_some() {
                return Some(true);
            }
            if p.name().eq_ignore_ascii_case("select") {
                break;
            }
            cur = p.parent();
        }
        return Some(false);
    }
    if name.eq_ignore_ascii_case("optgroup") || name.eq_ignore_ascii_case("fieldset") {
        return Some(false);
    }
    let mut child = e.clone();
    while let Some(p) = child.parent() {
        if p.name().eq_ignore_ascii_case("fieldset")
            && p.attr("disabled").is_some()
            && !child.is_first_legend_of_parent()
        {
            return Some(true);
        }
        child = p;
    }
    Some(false)
}

fn is_checked_elem<E: ElemView>(e: &E) -> bool {
    if e.name().eq_ignore_ascii_case("input") {
        e.attr("checked").is_some()
            && e.attr("type").map_or(false, |t| {
                t.eq_ignore_ascii_case("checkbox") || t.eq_ignore_ascii_case("radio")
            })
    } else if e.name().eq_ignore_ascii_case("option") {
        e.attr("selected").is_some()
    } else {
        false
    }
}

fn is_requireable<E: ElemView>(e: &E) -> bool {
    let n = e.name();
    if n.eq_ignore_ascii_case("select") || n.eq_ignore_ascii_case("textarea") {
        return true;
    }
    if n.eq_ignore_ascii_case("input") {
        let non_req = e.attr("type").map_or(false, |t| {
            matches!(
                t.trim().to_ascii_lowercase().as_str(),
                "hidden" | "button" | "submit" | "reset" | "image"
            )
        });
        return !non_req;
    }
    false
}

fn is_read_write<E: ElemView>(e: &E) -> bool {
    let n = e.name();
    if n.eq_ignore_ascii_case("textarea") {
        return !e.has_attr("readonly") && elem_disabled(e) != Some(true);
    }
    if n.eq_ignore_ascii_case("input") {
        let non_editable = e.attr("type").map_or(false, |t| {
            matches!(
                t.trim().to_ascii_lowercase().as_str(),
                "hidden" | "range" | "color" | "checkbox" | "radio" | "file" | "submit" | "image" | "reset" | "button"
            )
        });
        return !non_editable && !e.has_attr("readonly") && elem_disabled(e) != Some(true);
    }
    e.attr("contenteditable").map_or(false, |v| {
        let lv = v.trim().to_ascii_lowercase();
        lv.is_empty() || lv == "true" || lv == "plaintext-only"
    })
}

fn is_placeholder_shown<E: ElemView>(e: &E) -> bool {
    let n = e.name();
    let Some(ph) = e.attr("placeholder") else { return false };
    if ph.is_empty() {
        return false;
    }
    if n.eq_ignore_ascii_case("input") {
        return e.attr("value").map_or(true, |v| v.is_empty());
    }
    if n.eq_ignore_ascii_case("textarea") {
        return e.full_text().is_empty();
    }
    false
}

fn is_default_elem<E: ElemView>(e: &E) -> bool {
    let n = e.name();
    if n.eq_ignore_ascii_case("button") {
        return e.attr("type").map_or(true, |t| t.trim().eq_ignore_ascii_case("submit"));
    }
    if n.eq_ignore_ascii_case("input") {
        return e.attr("type").map_or(false, |t| {
            let lt = t.trim().to_ascii_lowercase();
            lt == "submit"
                || lt == "image"
                || ((lt == "checkbox" || lt == "radio") && e.has_attr("checked"))
        });
    }
    if n.eq_ignore_ascii_case("option") {
        return e.has_attr("selected");
    }
    false
}

fn is_indeterminate_elem<E: ElemView>(e: &E) -> bool {
    let n = e.name();
    if n.eq_ignore_ascii_case("input") {
        return e.has_attr("indeterminate")
            && e.attr("type").map_or(false, |t| t.trim().eq_ignore_ascii_case("checkbox"));
    }
    if n.eq_ignore_ascii_case("progress") {
        return !e.has_attr("value");
    }
    false
}

fn nth_of_list_matches<E: ElemView>(a: i32, b: i32, list: &[Complex], e: &E, from_end: bool) -> bool {
    if e.parent().is_none() || !list.iter().any(|cx| match_complex(cx, 0, e)) {
        return false;
    }
    let mut idx = 1usize;
    let mut cur = if from_end { e.next_sibling() } else { e.prev_sibling() };
    while let Some(sib) = cur {
        if list.iter().any(|cx| match_complex(cx, 0, &sib)) {
            idx += 1;
        }
        cur = if from_end { sib.next_sibling() } else { sib.prev_sibling() };
    }
    nth_matches(a, b, idx)
}

fn elem_lang_matches<E: ElemView>(e: &E, want: &str) -> bool {
    let mut cur = Some(e.clone());
    while let Some(el) = cur {
        if let Some(raw) = el.attr("xml:lang").or_else(|| el.attr("lang")) {
            let have = raw.trim().to_ascii_lowercase();
            return !have.is_empty()
                && (have == want
                    || (have.starts_with(want) && have.as_bytes().get(want.len()) == Some(&b'-')));
        }
        cur = el.parent();
    }
    false
}

fn match_compound_tail<E: ElemView>(c: &Compound, e: &E) -> bool {
    for a in &c.attrs {
        if matches!(a.op, AttrOp::Exists) {
            if !e.has_attr(&a.name) {
                return false;
            }
            continue;
        }
        match e.attr(&a.name) {
            Some(v) => {
                if !attr_matches(a, &v) {
                    return false;
                }
            }
            None => {
                if a.op != AttrOp::NotEq {
                    return false;
                }
            }
        }
    }
    for p in &c.pseudos {
        let ok = match p {
            Pseudo::FirstChild => e.child_index() == 1,
            Pseudo::LastChild => e.is_last_child(),
            Pseudo::OnlyChild => e.child_index() == 1 && e.is_last_child(),
            Pseudo::FirstOfType => e.type_index() == 1,
            Pseudo::LastOfType => e.type_index_from_end() == 1,
            Pseudo::OnlyOfType => e.type_index() == 1 && e.type_index_from_end() == 1,
            Pseudo::Empty => e.has_no_children(),
            Pseudo::Parent => !e.has_no_children(),
            Pseudo::Root => e.parent().is_none(),
            Pseudo::Scope => e.is_scope(),
            Pseudo::Nth(a, b) => nth_matches(*a, *b, e.child_index()),
            Pseudo::NthLastChild(a, b) => nth_matches(*a, *b, e.child_index_from_end()),
            Pseudo::NthOf(a, b, list) => nth_of_list_matches(*a, *b, list, e, false),
            Pseudo::NthLastOf(a, b, list) => nth_of_list_matches(*a, *b, list, e, true),
            Pseudo::NthOfType(a, b) => nth_matches(*a, *b, e.type_index()),
            Pseudo::NthLastOfType(a, b) => nth_matches(*a, *b, e.type_index_from_end()),
            Pseudo::Not(list) => !list.iter().any(|cx| match_complex(cx, 0, e)),
            Pseudo::Is(list) => list.iter().any(|cx| match_complex(cx, 0, e)),
            Pseudo::Never => false,
            Pseudo::Has(rels) => rels.iter().any(|r| match_has(r, e)),
            Pseudo::Contains(t) => e.contains_text(t),
            Pseudo::ContainsOwn(t) => e.own_text().contains(t.as_str()),
            Pseudo::Matches(re) => re.is_match(&e.full_text()),
            Pseudo::MatchesOwn(re) => re.is_match(&e.own_text()),
            Pseudo::Input => {
                let n = e.name();
                n.eq_ignore_ascii_case("input")
                    || n.eq_ignore_ascii_case("button")
                    || n.eq_ignore_ascii_case("select")
                    || n.eq_ignore_ascii_case("textarea")
            }
            Pseudo::Header => {
                let b = e.name().as_bytes();
                b.len() == 2 && (b[0] == b'h' || b[0] == b'H') && (b'1'..=b'6').contains(&b[1])
            }
            Pseudo::Button => {
                e.name().eq_ignore_ascii_case("button")
                    || (e.name().eq_ignore_ascii_case("input")
                        && e.attr("type").map_or(false, |t| t.eq_ignore_ascii_case("button")))
            }
            Pseudo::TextInput => {
                e.name().eq_ignore_ascii_case("input")
                    && e.attr("type").map_or(true, |t| t.eq_ignore_ascii_case("text"))
            }
            Pseudo::Selected => {
                e.name().eq_ignore_ascii_case("option") && e.has_attr("selected")
            }
            Pseudo::AnyLink | Pseudo::Link => {
                (e.name().eq_ignore_ascii_case("a")
                    || e.name().eq_ignore_ascii_case("area")
                    || e.name().eq_ignore_ascii_case("link"))
                    && e.has_attr("href")
            }
            Pseudo::Lang(want) => elem_lang_matches(e, want),
            Pseudo::Checked => is_checked_elem(e),
            Pseudo::Disabled => elem_disabled(e) == Some(true),
            Pseudo::Enabled => elem_disabled(e) == Some(false),
            Pseudo::Required => is_requireable(e) && e.has_attr("required"),
            Pseudo::Optional => is_requireable(e) && !e.has_attr("required"),
            Pseudo::ReadWrite => is_read_write(e),
            Pseudo::ReadOnly => !is_read_write(e),
            Pseudo::PlaceholderShown => is_placeholder_shown(e),
            Pseudo::DefaultPseudo => is_default_elem(e),
            Pseudo::Indeterminate => is_indeterminate_elem(e),
        };
        if !ok {
            return false;
        }
    }
    true
}

fn match_compound<E: ElemView>(c: &Compound, e: &E) -> bool {
    if let Some(t) = &c.tag {
        if !t.matches_with_id(e.tag_id(), e.name()) {
            return false;
        }
    }
    if let Some(id) = &c.id {
        match e.attr("id") {
            Some(v) if &*v == id.as_str() => {}
            _ => return false,
        }
    }
    if !c.classes.is_empty() {
        let cls = match e.attr("class") {
            Some(v) => v,
            None => return false,
        };
        for want in &c.classes {
            if !class_has_token(&cls, want.as_str()) {
                return false;
            }
        }
    }
    match_compound_tail(c, e)
}

fn match_compound_fast<E: ElemView>(
    c: &Compound,
    e: &E,
    name: &str,
    raw_id: Option<&str>,
    raw_class: Option<&str>,
) -> bool {
    if let Some(t) = &c.tag {
        if !t.matches_with_id(e.tag_id(), name) {
            return false;
        }
    }
    if let Some(id) = &c.id {
        match raw_id {
            Some(v) if !v.contains('&') => {
                if v != id.as_str() {
                    return false;
                }
            }
            Some(_) => match e.attr("id") {
                Some(v) if &*v == id.as_str() => {}
                _ => return false,
            },
            None => return false,
        }
    }
    if !c.classes.is_empty() {
        match raw_class {
            Some(cls) if !cls.contains('&') => {
                for want in &c.classes {
                    if !class_has_token(cls, want.as_str()) {
                        return false;
                    }
                }
            }
            Some(_) => {
                let Some(cls) = e.attr("class") else {
                    return false;
                };
                for want in &c.classes {
                    if !class_has_token(&cls, want.as_str()) {
                        return false;
                    }
                }
            }
            None => return false,
        }
    }
    match_compound_tail(c, e)
}

/// Decode helper shared by element views.
pub fn decoded(raw: &str) -> Cow<'_, str> {
    entities::decode(raw)
}
