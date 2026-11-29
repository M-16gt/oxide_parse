//! Tree-construction rules on top of the tokenizer: void elements, implied end tags, scoped end tags,
//! active formatting elements, and inline adoption-agency reconstruction.
//! Both `lite` and `stream` consume this one event stream, so they always agree on document structure.
//!
//! When cross-block adoption agency (`furthest_block`) or table foster parenting would require DOM tree
//! reparenting, `Events` sets [`Events::needs_dom_reparent`] so `auto` can escalate to `scraper`.
use super::tokenizer::{self, Token, Tokenizer};
use std::collections::VecDeque;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Event<'a> {
    Open { name: &'a str, attrs: &'a str },
    Close { name: &'a str },
    Text { text: &'a str, decode: bool },
}

// ---- tag classification ---------------------------------------------------------------------

const F_CLOSES_P: u32 = 1;
const F_LI: u32 = 1 << 1;
const F_DT_DD: u32 = 1 << 2;
const F_TR: u32 = 1 << 3;
const F_TD_TH: u32 = 1 << 4;
const F_TSECTION: u32 = 1 << 5;
const F_OPTION: u32 = 1 << 6;
const F_OPTGROUP: u32 = 1 << 7;
const F_HEADING: u32 = 1 << 8;
const F_VOID: u32 = 1 << 9;
/// "special" elements of the HTML5 spec: a stray end tag never reaches past them
const F_SPECIAL: u32 = 1 << 10;
const F_FOREIGN: u32 = 1 << 11;
const F_TCAP_COLG: u32 = 1 << 12;
const F_COL: u32 = 1 << 13;
/// HTML5 formatting elements tracked in the list of active formatting elements
const F_FORMAT: u32 = 1 << 14;
/// HTML5 active-formatting marker boundary elements
const F_MARKER: u32 = 1 << 15;
/// start tags that trigger active formatting element reconstruction in body mode
const F_RECONSTRUCT: u32 = 1 << 16;
const F_TABLE_CONTEXT: u32 = 1 << 17;
const F_SELECT: u32 = 1 << 18;
const F_P: u32 = 1 << 19;
const F_HEAD: u32 = 1 << 20;
const F_HEAD_CONTENT: u32 = 1 << 21;
const F_HEAD_TEXT: u32 = 1 << 22;
const F_IMAGE: u32 = 1 << 23;
const F_FRAME_TAG: u32 = 1 << 24;
const F_HTML_TAG: u32 = 1 << 25;
const F_BODY_OR_HTML: u32 = 1 << 26;
const F_STRIP_NL: u32 = 1 << 27;
const F_A_OR_NOBR: u32 = 1 << 28;

/// One lookup per tag instead of dozens of string comparisons.
#[inline]
fn classify(name: &str) -> u32 {
    let bytes = name.as_bytes();
    let flags = classify_lowercase(bytes);
    if flags != F_RECONSTRUCT || bytes.len() > 12 || !bytes.iter().any(u8::is_ascii_uppercase) {
        return flags;
    }
    let mut buf = [0u8; 12];
    let lower = &mut buf[..bytes.len()];
    lower.copy_from_slice(bytes);
    lower.make_ascii_lowercase();
    classify_lowercase(lower)
}

#[inline]
fn classify_lowercase(name: &[u8]) -> u32 {
    match name {
        b"dd" | b"dt" => F_CLOSES_P | F_SPECIAL | F_DT_DD,
        b"li" => F_CLOSES_P | F_SPECIAL | F_LI,
        b"h1" | b"h2" | b"h3" | b"h4" | b"h5" | b"h6" => F_CLOSES_P | F_SPECIAL | F_HEADING,
        b"hr" => F_CLOSES_P | F_SPECIAL | F_VOID,
        b"table" => F_CLOSES_P | F_SPECIAL | F_MARKER | F_TABLE_CONTEXT,
        b"p" => F_CLOSES_P | F_SPECIAL | F_P,
        b"address" | b"article" | b"aside" | b"blockquote" | b"center" | b"details" | b"dialog"
        | b"dir" | b"div" | b"dl" | b"fieldset" | b"figcaption" | b"figure" | b"footer" | b"form"
        | b"header" | b"hgroup" | b"main" | b"menu" | b"nav" | b"ol" | b"plaintext"
        | b"search" | b"section" | b"summary" | b"ul" | b"xmp" => F_CLOSES_P | F_SPECIAL,
        b"pre" | b"listing" => F_CLOSES_P | F_SPECIAL | F_STRIP_NL,
        b"col" => F_VOID | F_SPECIAL | F_COL,
        b"area" | b"br" | b"embed" | b"img" | b"input" | b"keygen" | b"wbr" => {
            F_VOID | F_SPECIAL | F_RECONSTRUCT
        }
        b"image" => F_VOID | F_SPECIAL | F_RECONSTRUCT | F_IMAGE,
        b"base" | b"basefont" | b"bgsound" | b"link" | b"meta" => F_VOID | F_SPECIAL | F_HEAD_CONTENT,
        b"param" | b"source" | b"track" => F_VOID | F_SPECIAL,
        b"frame" => F_VOID | F_SPECIAL | F_FRAME_TAG,
        b"tr" => F_SPECIAL | F_TR | F_TABLE_CONTEXT,
        b"td" | b"th" => F_SPECIAL | F_TD_TH | F_MARKER,
        b"thead" | b"tbody" | b"tfoot" => F_SPECIAL | F_TSECTION | F_TABLE_CONTEXT,
        b"caption" => F_SPECIAL | F_TCAP_COLG | F_MARKER,
        b"colgroup" => F_SPECIAL | F_TCAP_COLG | F_TABLE_CONTEXT,
        b"option" => F_OPTION | F_RECONSTRUCT,
        b"optgroup" => F_OPTGROUP | F_RECONSTRUCT,
        b"svg" | b"math" => F_FOREIGN | F_RECONSTRUCT,
        b"applet" | b"marquee" | b"object" => F_SPECIAL | F_MARKER | F_RECONSTRUCT,
        b"template" => F_SPECIAL | F_MARKER | F_HEAD_CONTENT,
        b"button" => F_SPECIAL | F_RECONSTRUCT,
        b"select" => F_SPECIAL | F_RECONSTRUCT | F_SELECT,
        b"head" => F_SPECIAL | F_HEAD | F_HEAD_CONTENT,
        b"html" => F_SPECIAL | F_HEAD_CONTENT | F_HTML_TAG | F_BODY_OR_HTML,
        b"body" => F_SPECIAL | F_BODY_OR_HTML,
        b"frameset" => F_SPECIAL | F_FRAME_TAG,
        b"noframes" | b"noscript" | b"script" | b"style" | b"title" => {
            F_SPECIAL | F_HEAD_CONTENT | F_HEAD_TEXT
        }
        b"textarea" => F_SPECIAL | F_STRIP_NL,
        b"iframe" | b"noembed" => F_SPECIAL,
        b"a" | b"nobr" => F_FORMAT | F_RECONSTRUCT | F_A_OR_NOBR,
        b"b" | b"big" | b"code" | b"em" | b"font" | b"i" | b"s" | b"small" | b"strike"
        | b"strong" | b"tt" | b"u" => F_FORMAT | F_RECONSTRUCT,
        _ => F_RECONSTRUCT,
    }
}

pub fn is_void(name: &str) -> bool {
    classify(name) & F_VOID != 0
}

const HEADINGS: &[&str] = &["h1", "h2", "h3", "h4", "h5", "h6"];
/// default "has an element in scope" boundaries
const SCOPE: &[&str] = &[
    "applet", "caption", "html", "table", "td", "th", "marquee", "object", "template",
];
/// "button scope" (used for `p`)
const P_SCOPE: &[&str] = &[
    "applet", "caption", "html", "table", "td", "th", "marquee", "object", "template", "button",
];
const LI_SCOPE: &[&str] = &[
    "applet", "caption", "html", "table", "td", "th", "marquee", "object", "template", "ol", "ul",
];
const TABLE_SCOPE: &[&str] = &["html", "table", "template"];

fn is_one_of(name: &str, set: &[&str]) -> bool {
    set.iter().any(|s| name.eq_ignore_ascii_case(s))
}

fn same_attrs(a: &str, b: &str) -> bool {
    if a == b {
        return true;
    }
    let collect = |raw: &str| {
        let mut pairs: Vec<(String, String)> = Vec::new();
        for (k, v) in tokenizer::attrs(raw) {
            let key = k.to_ascii_lowercase();
            if !pairs.iter().any(|(existing, _)| existing == &key) {
                pairs.push((key, v.unwrap_or("").to_string()));
            }
        }
        pairs.sort_by(|x, y| x.0.cmp(&y.0));
        pairs
    };
    collect(a) == collect(b)
}

/// Safe inline-first buffer that avoids heap allocations for typical HTML nesting depths.
struct TinyVec<T: Copy, const N: usize> {
    inline: [T; N],
    len: usize,
    spill: Vec<T>,
    spilled: bool,
}

impl<T: Copy, const N: usize> TinyVec<T, N> {
    #[inline]
    fn new(fill: T) -> Self {
        TinyVec {
            inline: [fill; N],
            len: 0,
            spill: Vec::new(),
            spilled: false,
        }
    }

    #[inline]
    fn as_slice(&self) -> &[T] {
        if self.spilled {
            &self.spill
        } else {
            &self.inline[..self.len]
        }
    }

    #[inline]
    fn len(&self) -> usize {
        if self.spilled {
            self.spill.len()
        } else {
            self.len
        }
    }

    #[inline]
    fn is_empty(&self) -> bool {
        self.len() == 0
    }

    #[inline]
    fn last(&self) -> Option<&T> {
        if self.spilled {
            self.spill.last()
        } else if self.len > 0 {
            self.inline.get(self.len - 1)
        } else {
            None
        }
    }

    #[inline]
    fn get(&self, idx: usize) -> Option<&T> {
        self.as_slice().get(idx)
    }

    #[inline]
    fn get_mut(&mut self, idx: usize) -> Option<&mut T> {
        if self.spilled {
            self.spill.get_mut(idx)
        } else if idx < self.len {
            self.inline.get_mut(idx)
        } else {
            None
        }
    }

    #[inline]
    fn push(&mut self, value: T) {
        if self.spilled {
            self.spill.push(value);
        } else if self.len < N {
            self.inline[self.len] = value;
            self.len += 1;
        } else {
            self.spill.reserve(N * 2);
            self.spill.extend_from_slice(&self.inline);
            self.spill.push(value);
            self.spilled = true;
        }
    }

    #[inline]
    fn pop(&mut self) -> Option<T> {
        if self.spilled {
            self.spill.pop()
        } else if self.len > 0 {
            self.len -= 1;
            Some(self.inline[self.len])
        } else {
            None
        }
    }

    fn remove(&mut self, idx: usize) {
        if self.spilled {
            if idx < self.spill.len() {
                self.spill.remove(idx);
            }
        } else if idx < self.len {
            self.inline.copy_within(idx + 1..self.len, idx);
            self.len -= 1;
        }
    }
}

/// An open element with its tag flags and unique instance id for active-formatting tracking.
#[derive(Clone, Copy)]
struct OpenElem<'a> {
    name: &'a str,
    flags: u32,
    uid: u32,
}

#[derive(Clone, Copy)]
enum AfeEntry<'a> {
    Marker,
    Elem {
        name: &'a str,
        attrs: &'a str,
        flags: u32,
        uid: u32,
        stack_pos: u32,
    },
}

pub struct Events<'a> {
    tok: Tokenizer<'a>,
    stack: TinyVec<OpenElem<'a>, 16>,
    afe: TinyVec<AfeEntry<'a>, 4>,
    next_uid: u32,
    pending: Option<Event<'a>>,
    pending2: Option<Event<'a>>,
    /// Overflow for tokens that generate three or more events.
    queue: VecDeque<Event<'a>>,
    /// number of open `<p>` elements: lets the (very common) `<div>` start tag skip the scope search
    open_p: usize,
    open_head: usize,
    /// number of open `<svg>` / `<math>` elements: `in_foreign()` is a comparison instead of a stack scan
    open_foreign: usize,
    open_select: usize,
    open_table_ctx: usize,
    /// true until the first element (other than `<html>`) or non-whitespace text is seen
    before_content: bool,
    body_started: bool,
    /// true when a formatting element was popped while staying in AFE
    afe_dirty: bool,
    /// true once a `<frameset>` start tag has been seen in the document
    frameset_mode: bool,
    /// true right after `<pre>`, `<textarea>` or `<listing>` start tag (strips one leading newline)
    strip_leading_nl: bool,
    /// true when table foster parenting or cross-block adoption agency would reparent existing nodes
    needs_dom_reparent: bool,
}

impl<'a> Events<'a> {
    pub fn new(src: &'a str) -> Self {
        Events {
            tok: Tokenizer::new(src),
            stack: TinyVec::new(OpenElem {
                name: "",
                flags: 0,
                uid: 0,
            }),
            afe: TinyVec::new(AfeEntry::Marker),
            next_uid: 1,
            pending: None,
            pending2: None,
            queue: VecDeque::new(),
            open_p: 0,
            open_head: 0,
            open_foreign: 0,
            open_select: 0,
            open_table_ctx: 0,
            before_content: true,
            body_started: false,
            afe_dirty: false,
            frameset_mode: false,
            strip_leading_nl: false,
            needs_dom_reparent: false,
        }
    }

    /// Current tokenizer byte offset in the input document.
    #[inline]
    pub fn pos(&self) -> usize {
        self.tok.pos()
    }

    /// True when the document triggered cross-block formatting misnesting or stray table content
    /// ("garbage in tables") that requires DOM tree surgery (adoption agency / foster parenting).
    #[inline]
    pub fn needs_dom_reparent(&self) -> bool {
        self.needs_dom_reparent
    }

    #[inline]
    fn emit(&mut self, event: Event<'a>) {
        if self.pending.is_none() {
            self.pending = Some(event);
        } else if self.pending2.is_none() {
            self.pending2 = Some(event);
        } else {
            self.queue.push_back(event);
        }
    }

    #[inline]
    fn take_pending(&mut self) -> Option<Event<'a>> {
        let e = self.pending.take()?;
        self.pending = self.pending2.take();
        if self.pending.is_none() && !self.queue.is_empty() {
            self.pending = self.queue.pop_front();
        }
        Some(e)
    }

    #[inline]
    fn alloc_uid(&mut self) -> u32 {
        let id = self.next_uid;
        self.next_uid = self.next_uid.wrapping_add(1).max(1);
        id
    }

    #[inline]
    fn push_open_with_uid(&mut self, name: &'a str, flags: u32, uid: u32) {
        if flags & F_P != 0 {
            self.open_p += 1;
        }
        if flags & F_HEAD != 0 {
            self.open_head += 1;
        }
        if flags & F_FOREIGN != 0 {
            self.open_foreign += 1;
        }
        if flags & F_SELECT != 0 {
            self.open_select += 1;
        }
        if flags & F_TABLE_CONTEXT != 0 {
            self.open_table_ctx += 1;
        }
        if flags & F_MARKER != 0 {
            self.afe.push(AfeEntry::Marker);
        }
        self.stack.push(OpenElem { name, flags, uid });
    }

    #[inline]
    fn push_open(&mut self, name: &'a str, flags: u32) -> u32 {
        let uid = if flags & F_FORMAT != 0 {
            self.alloc_uid()
        } else {
            0
        };
        self.push_open_with_uid(name, flags, uid);
        uid
    }

    #[inline]
    fn pop_counters(&mut self, el: OpenElem<'a>) {
        if el.flags & F_P != 0 {
            self.open_p = self.open_p.saturating_sub(1);
        }
        if el.flags & F_HEAD != 0 {
            self.open_head -= 1;
        }
        if el.flags & F_FOREIGN != 0 {
            self.open_foreign = self.open_foreign.saturating_sub(1);
        }
        if el.flags & F_SELECT != 0 {
            self.open_select -= 1;
        }
        if el.flags & F_TABLE_CONTEXT != 0 {
            self.open_table_ctx = self.open_table_ctx.saturating_sub(1);
        }
        if el.flags & F_MARKER != 0 {
            self.clear_afe_to_last_marker();
        }
    }

    fn clear_afe_to_last_marker(&mut self) {
        while let Some(entry) = self.afe.pop() {
            if matches!(entry, AfeEntry::Marker) {
                break;
            }
        }
        if self.afe.is_empty() {
            self.afe_dirty = false;
        }
    }

    /// Push a formatting element into the AFE list, enforcing HTML5 Noah's Ark (max 3 identical entries).
    fn push_afe(&mut self, name: &'a str, attrs: &'a str, flags: u32, uid: u32) {
        let mut identical = 0;
        for (i, entry) in self.afe.as_slice().iter().enumerate().rev() {
            match entry {
                AfeEntry::Marker => break,
                AfeEntry::Elem {
                    name: existing,
                    attrs: existing_attrs,
                    ..
                } if existing.eq_ignore_ascii_case(name) && same_attrs(existing_attrs, attrs) => {
                    identical += 1;
                    if identical == 3 {
                        self.afe.remove(i);
                        break;
                    }
                }
                _ => {}
            }
        }
        self.afe.push(AfeEntry::Elem {
            name,
            attrs,
            flags,
            uid,
            stack_pos: (self.stack.len() - 1) as u32,
        });
    }

    #[cold]
    fn reconstruct_active_formatting(&mut self) {
        if self.afe.is_empty() || self.in_foreign() || self.in_select() || self.in_table_context()
        {
            return;
        }
        let Some(&last) = self.afe.last() else {
            self.afe_dirty = false;
            return;
        };
        let is_on_stack = |stack: &[OpenElem<'a>], uid: u32, pos: u32| {
            stack.get(pos as usize).is_some_and(|el| el.uid == uid)
        };
        match last {
            AfeEntry::Marker => {
                self.afe_dirty = false;
                return;
            }
            AfeEntry::Elem { uid, stack_pos, .. }
                if is_on_stack(self.stack.as_slice(), uid, stack_pos) =>
            {
                self.afe_dirty = false;
                return;
            }
            _ => {}
        }
        let mut start = self.afe.len() - 1;
        while start > 0 {
            match self.afe.as_slice()[start - 1] {
                AfeEntry::Marker => break,
                AfeEntry::Elem { uid, stack_pos, .. }
                    if is_on_stack(self.stack.as_slice(), uid, stack_pos) =>
                {
                    break;
                }
                _ => start -= 1,
            }
        }
        for i in start..self.afe.len() {
            if let Some(&AfeEntry::Elem {
                name, attrs, flags, ..
            }) = self.afe.get(i)
            {
                let uid = self.alloc_uid();
                let new_pos = self.stack.len() as u32;
                if let Some(AfeEntry::Elem {
                    uid: slot,
                    stack_pos,
                    ..
                }) = self.afe.get_mut(i)
                {
                    *slot = uid;
                    *stack_pos = new_pos;
                }
                self.push_open_with_uid(name, flags, uid);
                self.emit(Event::Open { name, attrs });
            }
        }
        self.afe_dirty = false;
    }

    /// Position of the nearest open element in `targets`, searching top-down and stopping at a barrier.
    fn find_open(&self, targets: &[&str], barriers: &[&str]) -> Option<usize> {
        for (i, el) in self.stack.as_slice().iter().enumerate().rev() {
            if is_one_of(el.name, targets) {
                return Some(i);
            }
            if is_one_of(el.name, barriers) {
                return None;
            }
        }
        None
    }

    #[inline]
    fn in_select(&self) -> bool {
        if self.open_select == 0 {
            return false;
        }
        for el in self.stack.as_slice().iter().rev() {
            if el.flags & F_SELECT != 0 {
                return true;
            }
            if el.flags & F_FOREIGN != 0 || el.name.eq_ignore_ascii_case("template") {
                return false;
            }
        }
        false
    }

    #[inline]
    fn in_table_context(&self) -> bool {
        self.open_table_ctx > 0
            && self
                .stack
                .last()
                .is_some_and(|el| el.flags & F_TABLE_CONTEXT != 0)
    }

    /// Close every open element from the top down to (and including) stack index `idx`.
    fn close_to(&mut self, idx: usize) {
        while self.stack.len() > idx {
            if let Some(el) = self.stack.pop() {
                if el.flags & F_FORMAT != 0 {
                    self.afe_dirty = true;
                }
                self.pop_counters(el);
                self.emit(Event::Close { name: el.name });
            }
        }
    }

    fn close_all_in_scope(&mut self, targets: &[&str], barriers: &[&str]) {
        while let Some(i) = self.find_open(targets, barriers) {
            self.close_to(i);
        }
    }

    #[inline]
    fn in_foreign(&self) -> bool {
        self.open_foreign > 0
    }

    /// Run inline adoption agency for formatting tag `name`:
    /// - Without a special `furthest_block`: closes elements down to `fmt` (preserving inner AFE entries so
    ///   subsequent phrasing reconstructs them) and removes `fmt` from AFE (`<b><i>1</b>2</i>`).
    /// - With a special `furthest_block`: sets `needs_dom_reparent = true` and removes `fmt` from AFE
    ///   without corrupting the open block boundary.
    /// Returns `true` if handled as an active formatting element, `false` to fall back to generic end-tag rules.
    fn adoption_agency(&mut self, name: &str) -> bool {
        let mut afe_idx = None;
        for (i, entry) in self.afe.as_slice().iter().enumerate().rev() {
            match entry {
                AfeEntry::Marker => break,
                AfeEntry::Elem { name: en, .. } if en.eq_ignore_ascii_case(name) => {
                    afe_idx = Some(i);
                    break;
                }
                _ => {}
            }
        }
        let Some(ai) = afe_idx else {
            return false;
        };
        let (target_uid, stack_pos) = match self.afe.as_slice()[ai] {
            AfeEntry::Elem { uid, stack_pos, .. } => (uid, stack_pos as usize),
            AfeEntry::Marker => return false,
        };
        if !self
            .stack
            .get(stack_pos)
            .is_some_and(|element| element.uid == target_uid)
        {
            self.afe.remove(ai);
            if self.afe.is_empty() {
                self.afe_dirty = false;
            }
            return true;
        }
        // Check that the formatting element is still "in scope" (no scope boundary above it on the stack).
        let slice = self.stack.as_slice();
        for el in &slice[stack_pos + 1..] {
            if is_one_of(el.name, SCOPE) || el.flags & F_FOREIGN != 0 {
                return true;
            }
        }
        let has_furthest_block = slice[stack_pos + 1..]
            .iter()
            .any(|el| el.flags & F_SPECIAL != 0);
        if has_furthest_block {
            self.needs_dom_reparent = true;
            self.afe.remove(ai);
            if self.afe.is_empty() {
                self.afe_dirty = false;
            }
            return true;
        }
        // HTML5 AAA step 9 (no furthest block): pop up to formatting element, remove it from AFE.
        self.close_to(stack_pos);
        self.afe.remove(ai);
        if self.afe.is_empty() {
            self.afe_dirty = false;
        }
        true
    }

    #[inline]
    fn implied_closes(&mut self, f: u32) {
        if f & F_CLOSES_P != 0 && self.open_p > 0 {
            if let Some(i) = self.find_open(&["p"], P_SCOPE) {
                self.close_to(i);
            }
        }
        if f & (F_LI | F_DT_DD | F_TR | F_TD_TH | F_TSECTION | F_TCAP_COLG | F_COL | F_OPTION
            | F_OPTGROUP | F_HEADING)
            == 0
        {
            return;
        }
        if f & F_LI != 0 {
            if let Some(i) = self.find_open(&["li"], &["ul", "ol", "menu"]) {
                self.close_to(i);
            }
        } else if f & F_DT_DD != 0 {
            if let Some(i) = self.find_open(&["dt", "dd"], &["dl"]) {
                self.close_to(i);
            }
        } else if f & F_TR != 0 {
            self.close_all_in_scope(
                &["tr", "td", "th", "colgroup", "caption"],
                &["table", "thead", "tbody", "tfoot", "template", "html"],
            );
        } else if f & F_TD_TH != 0 {
            self.close_all_in_scope(
                &["td", "th", "colgroup", "caption"],
                &["tr", "table", "tbody", "thead", "tfoot", "template", "html"],
            );
        } else if f & (F_TSECTION | F_TCAP_COLG) != 0 {
            self.close_all_in_scope(
                &[
                    "td", "th", "tr", "tbody", "thead", "tfoot", "colgroup", "caption",
                ],
                &["table", "template", "html"],
            );
        } else if f & F_COL != 0 {
            self.close_all_in_scope(
                &["td", "th", "tr", "tbody", "thead", "tfoot", "caption"],
                &["colgroup", "table", "template", "html"],
            );
        } else if f & F_OPTION != 0 {
            if let Some(i) = self.find_open(&["option"], &["select", "optgroup"]) {
                self.close_to(i);
            }
        } else if f & F_OPTGROUP != 0 {
            if let Some(i) = self.find_open(&["option"], &["select", "optgroup"]) {
                self.close_to(i);
            }
            if let Some(i) = self.find_open(&["optgroup"], &["select"]) {
                self.close_to(i);
            }
        }
        if f & F_HEADING != 0 {
            if let Some(top) = self.stack.last() {
                if is_one_of(top.name, HEADINGS) {
                    let i = self.stack.len() - 1;
                    self.close_to(i);
                }
            }
        }
    }

    /// End tags, following the spec's scoping rules: they close the matching element only if no
    /// "special" element (or scope boundary) sits in between; otherwise they are ignored.
    fn end_tag(&mut self, name: &str) -> Option<Event<'a>> {
        if self.open_select == 0 {
            if let Some(&top) = self.stack.last() {
                if top.name.len() == name.len() && top.name.eq_ignore_ascii_case(name) {
                    if top.flags & F_BODY_OR_HTML != 0 {
                        return None;
                    }
                    if top.flags & F_FORMAT == 0 {
                        self.stack.pop();
                        self.pop_counters(top);
                        if self.pending.is_none() {
                            return Some(Event::Close { name: top.name });
                        }
                        self.emit(Event::Close { name: top.name });
                        return self.take_pending();
                    }
                    if self.open_foreign == 0
                        && matches!(
                            self.afe.last(),
                            Some(&AfeEntry::Elem { uid, .. }) if uid == top.uid
                        )
                    {
                        self.stack.pop();
                        self.afe.pop();
                        if self.afe.is_empty() {
                            self.afe_dirty = false;
                        }
                        if self.pending.is_none() {
                            return Some(Event::Close { name: top.name });
                        }
                        self.emit(Event::Close { name: top.name });
                        return self.take_pending();
                    }
                }
            }
        }
        if self.in_select() {
            if name.eq_ignore_ascii_case("select") {
                if let Some(i) = self.find_open(&["select"], &["template", "html"]) {
                    self.close_to(i);
                }
                return self.take_pending();
            }
            if name.eq_ignore_ascii_case("option") {
                if self
                    .stack
                    .last()
                    .is_some_and(|t| t.name.eq_ignore_ascii_case("option"))
                {
                    let i = self.stack.len() - 1;
                    self.close_to(i);
                }
                return self.take_pending();
            }
            if name.eq_ignore_ascii_case("optgroup") {
                if self
                    .stack
                    .last()
                    .is_some_and(|t| t.name.eq_ignore_ascii_case("option"))
                {
                    if self.stack.len() >= 2
                        && self.stack.as_slice()[self.stack.len() - 2]
                            .name
                            .eq_ignore_ascii_case("optgroup")
                    {
                        let i = self.stack.len() - 1;
                        self.close_to(i);
                    }
                }
                if self
                    .stack
                    .last()
                    .is_some_and(|t| t.name.eq_ignore_ascii_case("optgroup"))
                {
                    let i = self.stack.len() - 1;
                    self.close_to(i);
                }
                return self.take_pending();
            }
            if name.eq_ignore_ascii_case("script") || name.eq_ignore_ascii_case("template") {
                if self
                    .stack
                    .last()
                    .is_some_and(|t| t.name.eq_ignore_ascii_case(name))
                {
                    let i = self.stack.len() - 1;
                    self.close_to(i);
                }
                return self.take_pending();
            }
            // "in select in table": closing a table structure exits <select> first
            if is_one_of(
                name,
                &[
                    "caption", "table", "tbody", "tfoot", "thead", "tr", "td", "th",
                ],
            ) && self.find_open(&["table"], &["template", "html"]).is_some()
            {
                if self.find_open(&[name], TABLE_SCOPE).is_some() {
                    if let Some(si) = self.find_open(&["select"], &["template", "html"]) {
                        self.close_to(si);
                    }
                } else {
                    return None;
                }
            } else {
                // ignore stray end tags (like </b> or </div>) while inside <select>
                return None;
            }
        }
        let f = classify(name);
        if f & F_BODY_OR_HTML != 0 {
            return None; // the spec keeps body/html open until the end of the document
        }
        if self.in_table_context()
            && !(f & (F_TR | F_TD_TH | F_TSECTION | F_TCAP_COLG | F_COL | F_TABLE_CONTEXT) != 0)
        {
            if is_one_of(
                name,
                &[
                    "body", "caption", "col", "colgroup", "html", "tbody", "td", "tfoot", "th",
                    "thead", "tr",
                ],
            ) {
                return None;
            }
            // Stray non-table end tags directly inside a table container are parse errors.
            if f & F_FORMAT != 0 {
                self.needs_dom_reparent = true;
            }
            return None;
        }
        if name.eq_ignore_ascii_case("br") {
            self.before_content = false;
            self.body_started = true;
            if self.afe_dirty {
                self.reconstruct_active_formatting();
            }
            self.emit(Event::Open {
                name: "br",
                attrs: "",
            });
            self.emit(Event::Close { name: "br" });
            return self.take_pending();
        }
        // Before body content starts (or inside <head>), a stray </p> is ignored rather than
        // synthesizing a body-mode empty <p></p>.
        if f & F_P != 0
            && (!self.body_started
                || (self.open_head > 0
                    && self.find_open(&["head"], &["body", "template"]).is_some()))
        {
            return None;
        }
        if f & F_FORMAT != 0 && !self.in_foreign() && self.adoption_agency(name) {
            return self.take_pending();
        }
        if let Some(top) = self.stack.last() {
            if top.name.eq_ignore_ascii_case(name) {
                let i = self.stack.len() - 1;
                self.close_to(i);
                return self.take_pending();
            }
        }
        let target = if f & F_HEADING != 0 {
            self.find_open(HEADINGS, SCOPE)
        } else if f & F_P != 0 {
            if let Some(i) = self.find_open(&["p"], P_SCOPE) {
                Some(i)
            } else {
                self.before_content = false;
                self.emit(Event::Open {
                    name: "p",
                    attrs: "",
                });
                self.emit(Event::Close { name: "p" });
                None
            }
        } else if f & F_LI != 0 {
            self.find_open(&["li"], LI_SCOPE)
        } else if f & F_DT_DD != 0 {
            self.find_open(&[name], SCOPE)
        } else if f & (F_TR | F_TD_TH | F_TSECTION | F_TCAP_COLG) != 0
            || name.eq_ignore_ascii_case("table")
        {
            self.find_open(&[name], TABLE_SCOPE)
        } else if f & F_CLOSES_P != 0 {
            // `</div>`, `</ul>`, `</section>`, ...: closes the element if it is *in scope* (everything above it,
            // e.g. an unclosed <li>, is popped too); a table cell / caption / template boundary stops the search
            self.find_open(&[name], SCOPE)
        } else {
            // generic end tag: walk down the stack, a "special" element blocks it
            let mut found = None;
            for (i, el) in self.stack.as_slice().iter().enumerate().rev() {
                if el.name.eq_ignore_ascii_case(name) {
                    found = Some(i);
                    break;
                }
                if el.flags & F_SPECIAL != 0 {
                    break;
                }
            }
            found
        };
        if let Some(i) = target {
            self.close_to(i);
        } else if self.pending.is_none() {
            // The DOM may merge text on either side of an ignored end tag.
            self.needs_dom_reparent = true;
        }
        self.take_pending()
    }

    fn start_tag(
        &mut self,
        raw_name: &'a str,
        attrs: &'a str,
        self_closing: bool,
    ) -> Option<Event<'a>> {
        self.strip_leading_nl = false;
        let mut f = classify(raw_name);
        let name = if f & F_IMAGE != 0 && !self.in_foreign() {
            f = classify_lowercase(b"img");
            "img"
        } else {
            raw_name
        };
        if f & F_FRAME_TAG != 0 {
            if name.eq_ignore_ascii_case("frame") && self.find_open(&["frameset"], &[]).is_none() {
                return None;
            }
            if name.eq_ignore_ascii_case("frameset") {
                self.frameset_mode = true;
            }
        }
        if f & F_HTML_TAG == 0 {
            self.before_content = false;
        }
        if self.open_select > 0 && self.in_select() {
            if f & F_SELECT != 0 {
                if let Some(i) = self.find_open(&["select"], &["template", "html"]) {
                    self.close_to(i);
                }
                return self.take_pending();
            }
            if is_one_of(name, &["input", "keygen", "textarea"]) {
                if let Some(i) = self.find_open(&["select"], &["template", "html"]) {
                    self.close_to(i);
                }
            } else if is_one_of(
                name,
                &[
                    "caption", "table", "tbody", "tfoot", "thead", "tr", "td", "th",
                ],
            ) && self.find_open(&["table"], &["template", "html"]).is_some()
            {
                if let Some(i) = self.find_open(&["select"], &["template", "html"]) {
                    self.close_to(i);
                }
            } else if !is_one_of(name, &["option", "optgroup", "hr", "script", "template"]) {
                if is_one_of(name, &["style", "title", "plaintext"]) {
                    self.needs_dom_reparent = true;
                }
                return None;
            }
        }
        if f & (F_TR | F_TD_TH | F_TSECTION | F_TCAP_COLG | F_COL) != 0
            && self.find_open(&["table"], TABLE_SCOPE).is_none()
        {
            // Dropping a stray table tag in body mode can coalesce adjacent DOM text nodes.
            self.needs_dom_reparent = true;
            return None;
        }
        if f & F_HEAD_CONTENT == 0 {
            self.body_started = true;
        }
        if self.open_table_ctx > 0 && !self.in_foreign() && self.in_table_context() {
            let allowed_in_table = f & (F_TR | F_TD_TH | F_TSECTION | F_TCAP_COLG | F_COL) != 0
                || is_one_of(name, &["style", "script", "template"])
                || (name.eq_ignore_ascii_case("input")
                    && tokenizer::find_attr(attrs, "type")
                        .is_some_and(|v| v.trim().eq_ignore_ascii_case("hidden")));
            if !allowed_in_table {
                self.needs_dom_reparent = true;
            }
        }
        self.implied_closes(f);
        if f & (F_COL | F_TR | F_TD_TH) != 0 {
            if f & F_COL != 0 {
                if let Some(i) = self.find_open(&["colgroup", "table"], TABLE_SCOPE) {
                    if self.stack.as_slice()[i].name.eq_ignore_ascii_case("table") {
                        self.emit(Event::Open {
                            name: "colgroup",
                            attrs: "",
                        });
                        self.push_open("colgroup", classify_lowercase(b"colgroup"));
                    }
                }
            } else if f & F_TR != 0 {
                if let Some(i) = self.find_open(&["table", "tbody", "thead", "tfoot"], &[]) {
                    if self.stack.as_slice()[i].name.eq_ignore_ascii_case("table") {
                        self.emit(Event::Open {
                            name: "tbody",
                            attrs: "",
                        });
                        self.push_open("tbody", classify_lowercase(b"tbody"));
                    }
                }
            } else if f & F_TD_TH != 0 {
                if let Some(i) = self.find_open(&["tr", "tbody", "thead", "tfoot", "table"], &[]) {
                    let context = self.stack.as_slice()[i].name;
                    if context.eq_ignore_ascii_case("table") {
                        self.emit(Event::Open {
                            name: "tbody",
                            attrs: "",
                        });
                        self.push_open("tbody", classify_lowercase(b"tbody"));
                    }
                    if is_one_of(context, &["table", "tbody", "thead", "tfoot"]) {
                        self.emit(Event::Open {
                            name: "tr",
                            attrs: "",
                        });
                        self.push_open("tr", classify_lowercase(b"tr"));
                    }
                }
            }
        }
        if (self.afe_dirty || (f & F_A_OR_NOBR != 0 && !self.afe.is_empty()))
            && !self.in_foreign()
            && !self.in_select()
            && !self.in_table_context()
        {
            if f & F_A_OR_NOBR != 0 {
                if name.len() == 1 {
                    // HTML5: an active `<a>` in formatting elements after the last marker closes first
                    self.adoption_agency("a");
                    if self.afe_dirty {
                        self.reconstruct_active_formatting();
                    }
                } else {
                    if self.afe_dirty {
                        self.reconstruct_active_formatting();
                    }
                    self.adoption_agency("nobr");
                    if self.afe_dirty {
                        self.reconstruct_active_formatting();
                    }
                }
            } else if f & F_RECONSTRUCT != 0 && self.afe_dirty {
                self.reconstruct_active_formatting();
            }
        }
        let ev_open = Event::Open { name, attrs };
        // `<x/>` is honoured only for void and foreign (svg/math) elements; on ordinary HTML
        // elements the spec ignores the slash, so `<div/>` stays open exactly like in a browser
        let closes_itself = f & F_VOID != 0
            || (self_closing && (f & F_FOREIGN != 0 || self.in_foreign()));
        if closes_itself {
            if self.pending.is_none() {
                self.pending = Some(Event::Close { name });
                return Some(ev_open);
            }
            self.emit(ev_open);
            self.emit(Event::Close { name });
            return self.take_pending();
        }
        let uid = self.push_open(name, f);
        if f & F_FORMAT != 0 && !self.in_foreign() && !self.in_select() {
            self.push_afe(name, attrs, f, uid);
        }
        if f & F_STRIP_NL != 0 {
            self.strip_leading_nl = true;
        }
        if self.pending.is_none() {
            return Some(ev_open);
        }
        self.emit(ev_open);
        self.take_pending()
    }
}

/// Fast detector for HTML inputs that trigger cross-block adoption agency or table foster parenting.
pub fn has_dom_reparenting_quirk(src: &str) -> bool {
    let mut events = Events::new(src);
    while events.next().is_some() {
        if events.needs_dom_reparent() {
            return true;
        }
    }
    events.needs_dom_reparent()
}

impl<'a> Iterator for Events<'a> {
    type Item = Event<'a>;

    fn next(&mut self) -> Option<Event<'a>> {
        loop {
            if let Some(e) = self.take_pending() {
                return Some(e);
            }
            match self.tok.next_token() {
                None => {
                    // end of input: close everything still open
                    let el = self.stack.pop()?;
                    return Some(Event::Close { name: el.name });
                }
                Some(Token::Text { mut text, decode }) => {
                    if self.body_started
                        && !self.strip_leading_nl
                        && self.open_table_ctx == 0
                        && !self.frameset_mode
                    {
                        if decode && self.afe_dirty {
                            self.reconstruct_active_formatting();
                        }
                        if self.pending.is_none() {
                            return Some(Event::Text { text, decode });
                        }
                        self.emit(Event::Text { text, decode });
                        continue;
                    }
                    if self.strip_leading_nl {
                        self.strip_leading_nl = false;
                        text = text
                            .strip_prefix("\r\n")
                            .or_else(|| text.strip_prefix('\n'))
                            .unwrap_or(text);
                        if text.is_empty() {
                            continue;
                        }
                    }
                    let in_table = self.in_table_context();
                    let starts_body = !self.body_started
                        && !self
                            .stack
                            .last()
                            .is_some_and(|el| el.flags & F_HEAD_TEXT != 0);
                    let all_ws = (self.before_content || in_table || starts_body)
                        && text
                            .bytes()
                            .all(|b| matches!(b, b' ' | b'\t' | b'\n' | b'\r' | 0x0c));
                    if self.before_content {
                        if all_ws {
                            continue;
                        }
                        self.before_content = false;
                    }
                    if starts_body && !all_ws {
                        self.body_started = true;
                    }
                    if !all_ws && in_table {
                        self.needs_dom_reparent = true;
                    }
                    if self.frameset_mode && self.find_open(&["noframes"], &[]).is_none() {
                        let bytes = text.as_bytes();
                        let mut i = 0;
                        while i < bytes.len() {
                            while i < bytes.len()
                                && !matches!(bytes[i], b' ' | b'\t' | b'\n' | b'\r' | 0x0c)
                            {
                                i += 1;
                            }
                            let start = i;
                            while i < bytes.len()
                                && matches!(bytes[i], b' ' | b'\t' | b'\n' | b'\r' | 0x0c)
                            {
                                i += 1;
                            }
                            if start < i {
                                self.emit(Event::Text {
                                    text: &text[start..i],
                                    decode,
                                });
                            }
                        }
                        continue;
                    }
                    if decode && !in_table && self.afe_dirty {
                        self.reconstruct_active_formatting();
                    }
                    if self.pending.is_none() {
                        return Some(Event::Text { text, decode });
                    }
                    self.emit(Event::Text { text, decode });
                }
                Some(Token::Start {
                    name,
                    attrs,
                    self_closing,
                }) => {
                    if let Some(e) = self.start_tag(name, attrs, self_closing) {
                        return Some(e);
                    }
                }
                Some(Token::End { name }) => {
                    self.strip_leading_nl = false;
                    if let Some(e) = self.end_tag(name) {
                        return Some(e);
                    }
                }
            }
        }
    }
}
