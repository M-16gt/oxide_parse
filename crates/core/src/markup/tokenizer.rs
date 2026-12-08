//! Zero-copy HTML tokenizer. Not a spec state machine: it is lenient and built for speed.
use memchr::{memchr, memchr3, memmem};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Token<'a> {
    /// `attrs` is the raw text between the tag name and `>` (parse it lazily with [`attrs`]).
    Start {
        name: &'a str,
        attrs: &'a str,
        self_closing: bool,
    },
    End {
        name: &'a str,
    },
    /// `decode`: whether character references should be decoded (false inside `<script>`/`<style>`).
    Text {
        text: &'a str,
        decode: bool,
    },
}

pub struct Tokenizer<'a> {
    src: &'a str,
    pos: usize,
    raw_until: Option<&'a str>,
    /// open `<svg>` / `<math>` elements: only there does `<x/>` really close itself (HTML5)
    foreign: usize,
    xml_mode: bool,
    scripting_enabled: bool,
}

const C_WS: u8 = 1;
const C_TAG_END: u8 = 2;
const C_ATTR_END: u8 = 4;
const C_MARKUP_START: u8 = 8;

const BYTE_CLASS: [u8; 256] = {
    let mut t = [0u8; 256];
    let mut i = 0;
    while i < 256 {
        let b = i as u8;
        let ws = matches!(b, b' ' | b'\t' | b'\n' | b'\r' | 0x0c);
        let mut flags = 0u8;
        if ws {
            flags |= C_WS | C_TAG_END | C_ATTR_END;
        }
        if b == b'>' || b == b'/' {
            flags |= C_TAG_END;
        }
        if b == b'=' || b == b'/' {
            flags |= C_ATTR_END;
        }
        if b.is_ascii_alphabetic() || b == b'/' || b == b'!' || b == b'?' {
            flags |= C_MARKUP_START;
        }
        t[i] = flags;
        i += 1;
    }
    t
};

#[inline(always)]
fn is_ws(c: u8) -> bool {
    BYTE_CLASS[c as usize] & C_WS != 0
}

#[inline]
fn is_raw_text(name: &str) -> bool {
    match name.len() {
        5 => name.eq_ignore_ascii_case("style") || name.eq_ignore_ascii_case("title"),
        6 => name.eq_ignore_ascii_case("script"),
        8 => name.eq_ignore_ascii_case("textarea"),
        9 => name.eq_ignore_ascii_case("plaintext"),
        _ => false,
    }
}

#[inline]
fn is_foreign_name(name: &str) -> bool {
    (name.len() == 3 && name.eq_ignore_ascii_case("svg"))
        || (name.len() == 4 && name.eq_ignore_ascii_case("math"))
}

fn is_rcdata(name: &str) -> bool {
    name.eq_ignore_ascii_case("textarea") || name.eq_ignore_ascii_case("title")
}

/// Index of the `<` of the next `</name` (case-insensitive), or `b.len()`.
fn find_end_tag(b: &[u8], from: usize, name: &[u8]) -> usize {
    if name.eq_ignore_ascii_case(b"plaintext") {
        return b.len();
    }
    #[derive(Clone, Copy, PartialEq, Eq)]
    enum ScriptEscapeState {
        Normal,
        Escaped,
        DoubleEscaped,
    }
    let mut i = from;
    let is_script = name.eq_ignore_ascii_case(b"script");
    let mut state = ScriptEscapeState::Normal;
    while i < b.len() {
        // Jump with SIMD to the next byte that can change anything: in the normal state (and for every raw-text
        // element but `<script>`) only `<` starts a transition; in the escaped states `-->` starts with `-`.
        let hop = if is_script && state != ScriptEscapeState::Normal {
            memchr::memchr2(b'<', b'-', &b[i..])
        } else {
            memchr(b'<', &b[i..])
        };
        match hop {
            Some(off) => i += off,
            None => return b.len(),
        }
        if is_script {
            if state == ScriptEscapeState::Normal && b[i..].starts_with(b"<!--") {
                state = ScriptEscapeState::Escaped;
                i += 4;
                continue;
            }
            if state != ScriptEscapeState::Normal && b[i..].starts_with(b"-->") {
                state = ScriptEscapeState::Normal;
                i += 3;
                continue;
            }
            if state == ScriptEscapeState::Escaped
                && b[i] == b'<'
                && b.len() >= i + 7
                && b[i + 1..i + 7].eq_ignore_ascii_case(b"script")
                && b.get(i + 7)
                    .map_or(true, |c| is_ws(*c) || *c == b'/' || *c == b'>')
            {
                state = ScriptEscapeState::DoubleEscaped;
                i += 7;
                continue;
            }
        }
        let j = i;
        if b[j] == b'<' && b.get(j + 1) == Some(&b'/') {
            let k = j + 2;
            if b.len() >= k + name.len() && b[k..k + name.len()].eq_ignore_ascii_case(name) {
                match b.get(k + name.len()) {
                    Some(&c) if is_ws(c) || c == b'>' || c == b'/' => {
                        if is_script && state == ScriptEscapeState::DoubleEscaped {
                            state = ScriptEscapeState::Escaped;
                            i = k + name.len();
                            continue;
                        }
                        return j;
                    }
                    _ => {}
                }
            }
        }
        i = j + 1;
    }
    b.len()
}

impl<'a> Tokenizer<'a> {
    pub fn new(src: &'a str) -> Self {
        Tokenizer {
            src,
            pos: 0,
            raw_until: None,
            foreign: 0,
            xml_mode: false,
            scripting_enabled: false,
        }
    }

    pub fn new_xml(src: &'a str) -> Self {
        Tokenizer {
            src,
            pos: 0,
            raw_until: None,
            foreign: 0,
            xml_mode: true,
            scripting_enabled: false,
        }
    }

    pub fn set_scripting_enabled(&mut self, enabled: bool) {
        self.scripting_enabled = enabled;
    }

    pub fn pos(&self) -> usize {
        self.pos
    }

    pub fn next_token(&mut self) -> Option<Token<'a>> {
        loop {
            let b = self.src.as_bytes();
            let len = b.len();
            if self.pos >= len {
                return None;
            }
            if !self.xml_mode {
                if let Some(name) = self.raw_until.take() {
                    let end = find_end_tag(b, self.pos, name.as_bytes());
                    if end > self.pos {
                        let text = &self.src[self.pos..end];
                        self.pos = end;
                        return Some(Token::Text {
                            text,
                            decode: is_rcdata(name),
                        });
                    }
                }
            }
            if b[self.pos] == b'<' && self.pos + 1 < len {
                let c = b[self.pos + 1];
                if self.xml_mode && b[self.pos..].starts_with(b"<![CDATA[") {
                    let start = self.pos + 9;
                    let end = match memmem::find(&b[start..], b"]]>") {
                        Some(off) => {
                            self.pos = start + off + 3;
                            start + off
                        }
                        None => {
                            self.pos = len;
                            len
                        }
                    };
                    if end > start {
                        return Some(Token::Text {
                            text: &self.src[start..end],
                            decode: false,
                        });
                    }
                    continue;
                }
                let is_tag_start = c.is_ascii_alphabetic() || (self.xml_mode && c == b'_');
                if is_tag_start {
                    return Some(self.start_tag());
                }
                if c == b'/' && self.pos + 2 < len {
                    let next_c = b[self.pos + 2];
                    if next_c.is_ascii_alphabetic() || (self.xml_mode && next_c == b'_') {
                        return Some(self.end_tag());
                    }
                    self.pos = memchr(b'>', &b[self.pos + 2..])
                        .map(|o| self.pos + 2 + o + 1)
                        .unwrap_or(len);
                    continue;
                }
                if c == b'!' || c == b'?' {
                    self.skip_declaration();
                    continue;
                }
            }
            return Some(self.text());
        }
    }

    fn text(&mut self) -> Token<'a> {
        let b = self.src.as_bytes();
        let start = self.pos;
        let mut i = start;
        if b[i] == b'<' {
            i += 1; // a literal '<' that does not start markup
        }
        loop {
            match memchr(b'<', &b[i..]) {
                None => {
                    i = b.len();
                    break;
                }
                Some(off) => {
                    let j = i + off;
                    let starts_markup = b
                        .get(j + 1)
                        .is_some_and(|&c| BYTE_CLASS[c as usize] & C_MARKUP_START != 0);
                    if starts_markup {
                        i = j;
                        break;
                    }
                    i = j + 1;
                }
            }
        }
        self.pos = i;
        Token::Text {
            text: &self.src[start..i],
            decode: true,
        }
    }

    fn skip_declaration(&mut self) {
        let b = self.src.as_bytes();
        let p = self.pos;
        if b[p..].starts_with(b"<!--") {
            let rest = &b[p + 4..];
            // `<!-->` and `<!--->` are complete (abruptly closed) comments in HTML5
            if rest.starts_with(b">") {
                self.pos = p + 5;
            } else if rest.starts_with(b"->") {
                self.pos = p + 6;
            } else {
                self.pos = match memmem::find(rest, b"-->") {
                    Some(o) => p + 4 + o + 3,
                    None => b.len(),
                };
            }
        } else if self.xml_mode && b[p..].starts_with(b"<?") {
            let rest = &b[p + 2..];
            self.pos = match memmem::find(rest, b"?>") {
                Some(o) => p + 2 + o + 2,
                None => b.len(),
            };
        } else {
            self.pos = match memchr(b'>', &b[p..]) {
                Some(o) => p + o + 1,
                None => b.len(),
            };
        }
    }

    fn start_tag(&mut self) -> Token<'a> {
        let b = self.src.as_bytes();
        let len = b.len();
        let name_start = self.pos + 1;
        let mut i = name_start;
        while i < len && BYTE_CLASS[b[i] as usize] & C_TAG_END == 0 {
            i += 1;
        }
        let name = &self.src[name_start..i];
        let attrs_start = i;
        if i < len && b[i] != b'>' {
            let mut prev_sig = 0u8;
            loop {
                match memchr3(b'>', b'"', b'\'', &b[i..]) {
                    None => {
                        i = len;
                        break;
                    }
                    Some(off) => {
                        let hit = i + off;
                        let c = b[hit];
                        if c == b'>' {
                            i = hit;
                            break;
                        }
                        if hit > i {
                            let prev = b[hit - 1];
                            if prev == b'=' {
                                prev_sig = b'=';
                            } else if !is_ws(prev) {
                                prev_sig = prev;
                            } else {
                                let mut k = hit - 1;
                                while k > i {
                                    k -= 1;
                                    if !is_ws(b[k]) {
                                        prev_sig = b[k];
                                        break;
                                    }
                                }
                            }
                        }
                        if prev_sig == b'=' {
                            match memchr(c, &b[hit + 1..]) {
                                Some(qoff) => {
                                    prev_sig = c;
                                    i = hit + 1 + qoff + 1;
                                }
                                None => {
                                    i = len;
                                    break;
                                }
                            }
                        } else {
                            prev_sig = c;
                            i = hit + 1;
                        }
                    }
                }
            }
        }
        let attrs = &self.src[attrs_start..i];
        self.pos = if i < len { i + 1 } else { len };
        let self_closing = if attrs.is_empty() {
            false
        } else {
            let ab = attrs.as_bytes();
            let mut tend = ab.len();
            while tend > 0 && is_ws(ab[tend - 1]) {
                tend -= 1;
            }
            tend > 0
                && ab[tend - 1] == b'/'
                && (self.xml_mode
                    || tend == 1
                    || is_ws(ab[tend - 2])
                    || ab[tend - 2] == b'"'
                    || ab[tend - 2] == b'\'')
        };
        if !self.xml_mode && name.len() >= 3 {
            if !self_closing && is_foreign_name(name) {
                self.foreign += 1;
            }
            // In HTML the slash of `<script src=x />` is ignored: the element stays open and its content is raw
            // text up to `</script>` (the tree rules in events.rs agree). Only inside svg/math is it self-closing.
            let raw_noscript = self.scripting_enabled && name.eq_ignore_ascii_case("noscript");
            if (is_raw_text(name) || raw_noscript) && !(self_closing && self.foreign > 0) {
                self.raw_until = Some(name);
            }
        }
        Token::Start {
            name,
            attrs,
            self_closing,
        }
    }

    fn end_tag(&mut self) -> Token<'a> {
        let b = self.src.as_bytes();
        let name_start = self.pos + 2;
        let mut i = name_start;
        while i < b.len() && BYTE_CLASS[b[i] as usize] & C_TAG_END == 0 {
            i += 1;
        }
        let name = &self.src[name_start..i];
        if self.foreign > 0 && name.len() >= 3 && is_foreign_name(name) {
            self.foreign -= 1;
        }
        if i < b.len() && b[i] == b'>' {
            self.pos = i + 1;
            return Token::End { name };
        }
        let mut quote = None;
        while i < b.len() {
            let c = b[i];
            i += 1;
            match quote {
                Some(q) if c == q => quote = None,
                Some(_) => {}
                None if c == b'\'' || c == b'"' => quote = Some(c),
                None if c == b'>' => break,
                None => {}
            }
        }
        self.pos = i;
        Token::End { name }
    }
}

/// Iterator over the attributes of a raw attribute string: `(name, raw value)`.
/// A valueless attribute yields `None`. Values are *not* entity-decoded.
pub struct Attrs<'a> {
    src: &'a str,
    i: usize,
}

pub fn attrs(raw: &str) -> Attrs<'_> {
    Attrs { src: raw, i: 0 }
}

impl<'a> Iterator for Attrs<'a> {
    type Item = (&'a str, Option<&'a str>);

    fn next(&mut self) -> Option<Self::Item> {
        let b = self.src.as_bytes();
        let len = b.len();
        loop {
            while self.i < len && (is_ws(b[self.i]) || b[self.i] == b'/') {
                self.i += 1;
            }
            if self.i >= len {
                return None;
            }
            let start = self.i;
            while self.i < len && BYTE_CLASS[b[self.i] as usize] & C_ATTR_END == 0 {
                self.i += 1;
            }
            if self.i == start {
                self.i += 1; // stray '=' or similar: skip it
                continue;
            }
            let name = &self.src[start..self.i];
            if self.i + 1 < len && b[self.i] == b'=' {
                let q = b[self.i + 1];
                if q == b'"' || q == b'\'' {
                    let vs = self.i + 2;
                    let ve = memchr(q, &b[vs..]).map(|o| vs + o).unwrap_or(len);
                    self.i = if ve < len { ve + 1 } else { len };
                    return Some((name, Some(&self.src[vs..ve])));
                }
            }
            let mut j = self.i;
            while j < len && is_ws(b[j]) {
                j += 1;
            }
            if j < len && b[j] == b'=' {
                j += 1;
                while j < len && is_ws(b[j]) {
                    j += 1;
                }
                let value;
                if j < len && (b[j] == b'"' || b[j] == b'\'') {
                    let q = b[j];
                    let vs = j + 1;
                    let ve = memchr(q, &b[vs..]).map(|o| vs + o).unwrap_or(len);
                    value = &self.src[vs..ve];
                    self.i = if ve < len { ve + 1 } else { len };
                } else {
                    let vs = j;
                    let mut ve = vs;
                    while ve < len && !is_ws(b[ve]) {
                        ve += 1;
                    }
                    value = &self.src[vs..ve];
                    self.i = ve;
                }
                return Some((name, Some(value)));
            }
            return Some((name, None));
        }
    }
}

/// Raw value of attribute `key` (case-insensitive). A valueless attribute is `Some("")`.
pub fn find_attr<'a>(raw: &'a str, key: &str) -> Option<&'a str> {
    if raw.len() < key.len() {
        return None;
    }
    attrs(raw)
        .find(|(n, _)| n.len() == key.len() && n.eq_ignore_ascii_case(key))
        .map(|(_, v)| v.unwrap_or(""))
}

/// Raw value of attribute `key` (case-sensitive for XML mode). A valueless attribute is `Some("")`.
pub fn find_attr_exact<'a>(raw: &'a str, key: &str) -> Option<&'a str> {
    if raw.len() < key.len() {
        return None;
    }
    attrs(raw)
        .find(|(n, _)| *n == key)
        .map(|(_, v)| v.unwrap_or(""))
}

/// Parse a `<!DOCTYPE ...>` declaration outside raw-text / comment blocks into `"name"`,
/// `"name PUBLIC \"...\" \"...\""`, or `"name SYSTEM \"...\""` matching html5ever's doctype fields.
pub fn extract_doctype(src: &str) -> Option<String> {
    let mut tok = Tokenizer::new(src);
    loop {
        let b = src.as_bytes();
        let len = b.len();
        if tok.pos >= len {
            return None;
        }
        if b[tok.pos] == b'<' && tok.pos + 1 < len {
            let c = b[tok.pos + 1];
            if c == b'!' {
                let p = tok.pos;
                if b.len() >= p + 9 && b[p..p + 9].eq_ignore_ascii_case(b"<!doctype") {
                    let end = memchr(b'>', &b[p..]).map(|o| p + o).unwrap_or(len);
                    let body = src[p + 9..end].trim();
                    let mut parts = body.split_whitespace();
                    let name = parts.next().unwrap_or("").to_ascii_lowercase();
                    if name.is_empty() {
                        return Some(String::new());
                    }
                    let rest = body[body.find(|ch: char| ch.is_ascii_whitespace()).unwrap_or(body.len())..].trim();
                    if let Some((pub_id, sys_id)) = parse_doctype_ids(rest) {
                        if !pub_id.is_empty() {
                            return Some(format!("{name} PUBLIC \"{pub_id}\" \"{sys_id}\""));
                        }
                        if !sys_id.is_empty() {
                            return Some(format!("{name} SYSTEM \"{sys_id}\""));
                        }
                    }
                    return Some(name);
                }
                tok.skip_declaration();
                continue;
            }
            if c == b'?' {
                tok.skip_declaration();
                continue;
            }
        }
        match tok.next_token()? {
            Token::Start { .. } | Token::End { .. } => return None,
            Token::Text { text, .. } => {
                if !text.trim().is_empty() {
                    return None;
                }
            }
        }
    }
}

fn parse_doctype_ids(rest: &str) -> Option<(String, String)> {
    let b = rest.as_bytes();
    if b.len() >= 6 && b[..6].eq_ignore_ascii_case(b"public") {
        let after = rest[6..].trim_start();
        let (pub_id, rem) = parse_doctype_quoted(after)?;
        let sys_id = parse_doctype_quoted(rem.trim_start()).map(|(s, _)| s).unwrap_or_default();
        return Some((pub_id, sys_id));
    }
    if b.len() >= 6 && b[..6].eq_ignore_ascii_case(b"system") {
        let after = rest[6..].trim_start();
        let (sys_id, _) = parse_doctype_quoted(after)?;
        return Some((String::new(), sys_id));
    }
    None
}

fn parse_doctype_quoted(s: &str) -> Option<(String, &str)> {
    let q = *s.as_bytes().first()?;
    if q != b'"' && q != b'\'' {
        return None;
    }
    let inner = &s[1..];
    let end = inner.find(q as char)?;
    Some((inner[..end].to_string(), &inner[end + 1..]))
}

/// Collect all `(byte_pos, comment_body)` pairs across `src`, honoring raw-text elements, script escape states,
/// and abrupt HTML5 comments (`<!-->`, `<!--->`). Never runs during normal parsing.
pub fn collect_comment_spans<'a>(src: &'a str, xml_mode: bool) -> Vec<(usize, &'a str)> {
    let mut tok = if xml_mode { Tokenizer::new_xml(src) } else { Tokenizer::new(src) };
    let mut out: Vec<(usize, &'a str)> = Vec::new();
    let b = src.as_bytes();
    let len = b.len();
    loop {
        if tok.pos >= len {
            break;
        }
        if !xml_mode {
            if let Some(name) = tok.raw_until.take() {
                let end = find_end_tag(b, tok.pos, name.as_bytes());
                if end > tok.pos {
                    tok.pos = end;
                }
                continue;
            }
        }
        if b[tok.pos] == b'<' && tok.pos + 1 < len {
            let p = tok.pos;
            let c = b[p + 1];
            if b[p..].starts_with(b"<!--") {
                let rest = &b[p + 4..];
                let body: &'a str = if rest.starts_with(b">") {
                    tok.pos = p + 5;
                    ""
                } else if rest.starts_with(b"->") {
                    tok.pos = p + 6;
                    ""
                } else {
                    match memmem::find(rest, b"-->") {
                        Some(o) => {
                            tok.pos = p + 4 + o + 3;
                            &src[p + 4..p + 4 + o]
                        }
                        None => {
                            tok.pos = len;
                            &src[p + 4..]
                        }
                    }
                };
                out.push((p, body));
                continue;
            }
            if (c == b'!' && !(xml_mode && b[p..].starts_with(b"<![CDATA["))) || c == b'?' {
                tok.skip_declaration();
                continue;
            }
        }
        if tok.next_token().is_none() {
            break;
        }
    }
    out
}

/// Collect comment bodies from a markup slice (optionally stopping when `stop_tag` closes depth 0).
pub fn scan_comments_in(src: &str, xml_mode: bool, deep: bool, stop_tag: Option<&str>) -> Vec<String> {
    let mut tok = if xml_mode { Tokenizer::new_xml(src) } else { Tokenizer::new(src) };
    let mut out: Vec<String> = Vec::new();
    let mut depth = 0usize;
    let b = src.as_bytes();
    let len = b.len();
    loop {
        if tok.pos >= len {
            break;
        }
        if !xml_mode {
            if let Some(name) = tok.raw_until.take() {
                let end = find_end_tag(b, tok.pos, name.as_bytes());
                if end > tok.pos {
                    tok.pos = end;
                }
                continue;
            }
        }
        if b[tok.pos] == b'<' && tok.pos + 1 < len {
            let p = tok.pos;
            let c = b[p + 1];
            if b[p..].starts_with(b"<!--") {
                let rest = &b[p + 4..];
                let body = if rest.starts_with(b">") {
                    tok.pos = p + 5;
                    ""
                } else if rest.starts_with(b"->") {
                    tok.pos = p + 6;
                    ""
                } else {
                    match memmem::find(rest, b"-->") {
                        Some(o) => {
                            tok.pos = p + 4 + o + 3;
                            &src[p + 4..p + 4 + o]
                        }
                        None => {
                            tok.pos = len;
                            &src[p + 4..]
                        }
                    }
                };
                if deep || depth == 0 {
                    out.push(body.to_string());
                }
                continue;
            }
            if (c == b'!' && !(xml_mode && b[p..].starts_with(b"<![CDATA["))) || c == b'?' {
                tok.skip_declaration();
                continue;
            }
        }
        match tok.next_token() {
            None => break,
            Some(Token::Start { name, self_closing, .. }) => {
                if !self_closing && (xml_mode || !super::events::is_void(name)) {
                    depth += 1;
                }
            }
            Some(Token::End { name }) => {
                if depth == 0 {
                    if stop_tag.map_or(false, |s| name.eq_ignore_ascii_case(s)) {
                        break;
                    }
                } else {
                    depth -= 1;
                }
            }
            Some(Token::Text { .. }) => {}
        }
    }
    out
}

#[cfg(test)]
mod find_end_tag_tests {
    use super::find_end_tag;

    fn last(s: &str, pat: &str) -> usize {
        s.rfind(pat).unwrap()
    }

    #[test]
    fn script_escape_states_with_memchr_jumps() {
        let s = "var a = 1 < 2; <!-- <script> </script> --> x </script>tail";
        assert_eq!(find_end_tag(s.as_bytes(), 0, b"script"), last(s, "</script>"));
        let plain = "if (a<b && c-->d) {} </SCRIPT >";
        assert_eq!(find_end_tag(plain.as_bytes(), 0, b"script"), last(plain, "</SCRIPT"));
        let none = "no end tag here <b> -->";
        assert_eq!(find_end_tag(none.as_bytes(), 0, b"script"), none.len());
    }

    #[test]
    fn style_and_title_only_look_for_their_end_tag() {
        let s = "a { b: '<!--' } </style><p>";
        assert_eq!(find_end_tag(s.as_bytes(), 0, b"style"), s.find("</style>").unwrap());
        assert_eq!(find_end_tag(b"x </ title> </title>", 0, b"title"), 12 + 0);
    }
}
