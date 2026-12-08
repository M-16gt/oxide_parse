//! Tree-construction rules on top of the tokenizer: void elements, implied end tags, scoped end tags,
//! active formatting elements, and inline adoption-agency reconstruction.
//! Both `lite` and `stream` consume this one event stream, so they always agree on document structure.
//!
//! When cross-block adoption agency (`furthest_block`) or table foster parenting would require DOM tree
//! reparenting, `Events` sets [`Events::needs_dom_reparent`] so `auto` can escalate to `scraper`.
use super::tag::*;
use super::tokenizer::{self, Token, Tokenizer};
use std::collections::VecDeque;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Event<'a> {
    Open { name: &'a str, attrs: &'a str },
    Close { name: &'a str },
    Text { text: &'a str, decode: bool },
}

pub fn is_void(name: &str) -> bool {
    TagId::from_name(name).flags() & F_VOID != 0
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

/// An open element with its tag flags, interned `TagId`, and unique instance id packed into `tag_uid`.
#[derive(Clone, Copy)]
struct OpenElem<'a> {
    name: &'a str,
    flags: u32,
    /// `(uid << 8) | (tag.0 as u32)` keeps `OpenElem` at 24 bytes.
    tag_uid: u32,
}

impl<'a> OpenElem<'a> {
    #[inline(always)]
    fn tag(self) -> TagId {
        TagId(self.tag_uid as u8)
    }

    #[inline(always)]
    fn uid(self) -> u32 {
        self.tag_uid >> 8
    }
}

#[derive(Clone, Copy)]
enum AfeEntry<'a> {
    Marker,
    Elem {
        name: &'a str,
        attrs: &'a str,
        flags: u32,
        tag: TagId,
        uid: u32,
        stack_pos: u32,
    },
}

pub struct Events<'a> {
    tok: Tokenizer<'a>,
    stack: Vec<OpenElem<'a>>,
    afe: Vec<AfeEntry<'a>>,
    next_uid: u32,
    pending: Option<(Event<'a>, TagId)>,
    pending2: Option<(Event<'a>, TagId)>,
    /// Overflow for tokens that generate three or more events.
    queue: VecDeque<(Event<'a>, TagId)>,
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
        Self::with_stack_capacity(src, 24)
    }

    pub fn with_scripting(src: &'a str, scripting_enabled: bool) -> Self {
        let mut ev = Self::with_stack_capacity(src, 24);
        ev.tok.set_scripting_enabled(scripting_enabled);
        ev
    }

    pub fn with_stack_capacity(src: &'a str, cap: usize) -> Self {
        Events {
            tok: Tokenizer::new(src),
            stack: Vec::with_capacity(cap),
            afe: Vec::new(),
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
    pub fn set_scripting_enabled(&mut self, on: bool) {
        self.tok.set_scripting_enabled(on);
    }

    #[inline]
    fn emit(&mut self, event: Event<'a>, tag: TagId) {
        if self.pending.is_none() {
            self.pending = Some((event, tag));
        } else if self.pending2.is_none() {
            self.pending2 = Some((event, tag));
        } else {
            self.queue.push_back((event, tag));
        }
    }

    #[inline]
    fn take_pending(&mut self) -> Option<(Event<'a>, TagId)> {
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
        let next = (id + 1) & 0x00FF_FFFF;
        self.next_uid = if next == 0 { 1 } else { next };
        id
    }

    #[inline]
    fn push_open_with_uid(&mut self, name: &'a str, tag: TagId, flags: u32, uid: u32) {
        if flags & F_TRACKED != 0 {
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
        }
        self.stack.push(OpenElem {
            name,
            flags,
            tag_uid: (uid << 8) | (tag.0 as u32),
        });
    }

    #[inline]
    fn push_open(&mut self, name: &'a str, tag: TagId, flags: u32) -> u32 {
        let uid = if flags & F_FORMAT != 0 {
            self.alloc_uid()
        } else {
            0
        };
        self.push_open_with_uid(name, tag, flags, uid);
        uid
    }

    #[inline]
    fn pop_counters(&mut self, el: OpenElem<'a>) {
        if el.flags & F_TRACKED != 0 {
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
    fn push_afe(&mut self, name: &'a str, attrs: &'a str, flags: u32, tag: TagId, uid: u32) {
        let mut identical = 0;
        for (i, entry) in self.afe.iter().enumerate().rev() {
            match entry {
                AfeEntry::Marker => break,
                AfeEntry::Elem {
                    tag: existing_tag,
                    attrs: existing_attrs,
                    ..
                } if *existing_tag == tag && same_attrs(existing_attrs, attrs) => {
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
            tag,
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
            stack.get(pos as usize).is_some_and(|el| el.uid() == uid)
        };
        match last {
            AfeEntry::Marker => {
                self.afe_dirty = false;
                return;
            }
            AfeEntry::Elem { uid, stack_pos, .. }
                if is_on_stack(&self.stack, uid, stack_pos) =>
            {
                self.afe_dirty = false;
                return;
            }
            _ => {}
        }
        let mut start = self.afe.len() - 1;
        while start > 0 {
            match self.afe[start - 1] {
                AfeEntry::Marker => break,
                AfeEntry::Elem { uid, stack_pos, .. }
                    if is_on_stack(&self.stack, uid, stack_pos) =>
                {
                    break;
                }
                _ => start -= 1,
            }
        }
        for i in start..self.afe.len() {
            if let Some(&AfeEntry::Elem {
                name,
                attrs,
                flags,
                tag,
                ..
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
                self.push_open_with_uid(name, tag, flags, uid);
                self.emit(Event::Open { name, attrs }, tag);
            }
        }
        self.afe_dirty = false;
    }

    /// Position of the nearest open element matching `pred`, stopping at `barrier`.
    #[inline]
    fn find_open_by(
        &self,
        pred: impl Fn(OpenElem<'a>) -> bool,
        barrier: impl Fn(OpenElem<'a>) -> bool,
    ) -> Option<usize> {
        for (i, &el) in self.stack.iter().enumerate().rev() {
            if pred(el) {
                return Some(i);
            }
            if barrier(el) {
                return None;
            }
        }
        None
    }

    #[inline]
    fn find_open_tag(&self, target: TagId, barrier_flags: u32) -> Option<usize> {
        self.find_open_by(|el| el.tag() == target, |el| el.flags & barrier_flags != 0)
    }

    #[inline]
    fn in_select(&self) -> bool {
        if self.open_select == 0 {
            return false;
        }
        for el in self.stack.iter().rev() {
            if el.flags & F_SELECT != 0 {
                return true;
            }
            if el.flags & F_FOREIGN != 0 || el.tag() == TagId::TEMPLATE {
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
                self.emit(Event::Close { name: el.name }, TagId::DOC);
            }
        }
    }

    fn close_all_by(
        &mut self,
        pred: impl Fn(OpenElem<'a>) -> bool,
        barrier: impl Fn(OpenElem<'a>) -> bool,
    ) {
        while let Some(i) = self.find_open_by(&pred, &barrier) {
            self.close_to(i);
        }
    }

    #[inline]
    fn in_foreign(&self) -> bool {
        self.open_foreign > 0
    }

    /// Run inline adoption agency for formatting tag `tag`:
    /// - Without a special `furthest_block`: closes elements down to `fmt` (preserving inner AFE entries so
    ///   subsequent phrasing reconstructs them) and removes `fmt` from AFE (`<b><i>1</b>2</i>`).
    /// - With a special `furthest_block`: sets `needs_dom_reparent = true` and removes `fmt` from AFE
    ///   without corrupting the open block boundary.
    /// Returns `true` if handled as an active formatting element, `false` to fall back to generic end-tag rules.
    fn adoption_agency(&mut self, tag: TagId) -> bool {
        let mut afe_idx = None;
        for (i, entry) in self.afe.iter().enumerate().rev() {
            match entry {
                AfeEntry::Marker => break,
                AfeEntry::Elem { tag: en_tag, .. } if *en_tag == tag => {
                    afe_idx = Some(i);
                    break;
                }
                _ => {}
            }
        }
        let Some(ai) = afe_idx else {
            return false;
        };
        let (target_uid, stack_pos) = match self.afe[ai] {
            AfeEntry::Elem { uid, stack_pos, .. } => (uid, stack_pos as usize),
            AfeEntry::Marker => return false,
        };
        if !self
            .stack
            .get(stack_pos)
            .is_some_and(|element| element.uid() == target_uid)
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
            if el.flags & (F_SCOPE | F_FOREIGN) != 0 {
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
            if let Some(i) = self.find_open_by(
                |el| el.tag() == TagId::P,
                |el| el.flags & F_SCOPE != 0 || el.tag() == TagId::BUTTON,
            ) {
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
            if let Some(i) = self.find_open_by(
                |el| el.tag() == TagId::LI,
                |el| matches!(el.tag(), TagId::UL | TagId::OL | TagId::MENU),
            ) {
                self.close_to(i);
            }
        } else if f & F_DT_DD != 0 {
            if let Some(i) =
                self.find_open_by(|el| el.flags & F_DT_DD != 0, |el| el.tag() == TagId::DL)
            {
                self.close_to(i);
            }
        } else if f & F_TR != 0 {
            self.close_all_by(
                |el| {
                    matches!(
                        el.tag(),
                        TagId::TR | TagId::TD | TagId::TH | TagId::COLGROUP | TagId::CAPTION
                    )
                },
                |el| el.flags & (F_TSECTION | F_TABLE_SCOPE) != 0,
            );
        } else if f & F_TD_TH != 0 {
            self.close_all_by(
                |el| {
                    matches!(
                        el.tag(),
                        TagId::TD | TagId::TH | TagId::COLGROUP | TagId::CAPTION
                    )
                },
                |el| el.flags & (F_TR | F_TSECTION | F_TABLE_SCOPE) != 0,
            );
        } else if f & (F_TSECTION | F_TCAP_COLG) != 0 {
            self.close_all_by(
                |el| el.flags & (F_TD_TH | F_TR | F_TSECTION | F_TCAP_COLG) != 0,
                |el| el.flags & F_TABLE_SCOPE != 0,
            );
        } else if f & F_COL != 0 {
            self.close_all_by(
                |el| el.flags & (F_TD_TH | F_TR | F_TSECTION) != 0 || el.tag() == TagId::CAPTION,
                |el| el.flags & F_TABLE_SCOPE != 0 || el.tag() == TagId::COLGROUP,
            );
        } else if f & (F_OPTION | F_OPTGROUP) != 0 && !self.in_select() {
            if self.stack.last().is_some_and(|el| el.tag() == TagId::OPTION) {
                self.close_to(self.stack.len() - 1);
            }
        } else if f & F_OPTION != 0 {
            if let Some(i) = self.find_open_by(
                |el| el.tag() == TagId::OPTION,
                |el| matches!(el.tag(), TagId::SELECT | TagId::OPTGROUP),
            ) {
                self.close_to(i);
            }
        } else if f & F_OPTGROUP != 0 {
            if let Some(i) = self.find_open_by(
                |el| el.tag() == TagId::OPTION,
                |el| matches!(el.tag(), TagId::SELECT | TagId::OPTGROUP),
            ) {
                self.close_to(i);
            }
            if let Some(i) =
                self.find_open_by(|el| el.tag() == TagId::OPTGROUP, |el| el.tag() == TagId::SELECT)
            {
                self.close_to(i);
            }
        }
        if f & F_HEADING != 0 {
            if let Some(top) = self.stack.last() {
                if top.flags & F_HEADING != 0 {
                    let i = self.stack.len() - 1;
                    self.close_to(i);
                }
            }
        }
    }

    /// End tags, following the spec's scoping rules: they close the matching element only if no
    /// "special" element (or scope boundary) sits in between; otherwise they are ignored.
    fn end_tag(&mut self, name: &str) -> Option<(Event<'a>, TagId)> {
        let tag = TagId::from_name(name);
        if self.open_select == 0 {
            if let Some(&top) = self.stack.last() {
                if top.tag() == tag
                    && (tag != TagId::UNKNOWN || top.name.eq_ignore_ascii_case(name))
                {
                    if top.flags & F_BODY_OR_HTML != 0 {
                        return None;
                    }
                    if top.flags & F_FORMAT == 0 {
                        self.stack.pop();
                        self.pop_counters(top);
                        if self.pending.is_none() {
                            return Some((Event::Close { name: top.name }, TagId::DOC));
                        }
                        self.emit(Event::Close { name: top.name }, TagId::DOC);
                        return self.take_pending();
                    }
                    if self.open_foreign == 0
                        && matches!(
                            self.afe.last(),
                            Some(&AfeEntry::Elem { uid, .. }) if uid == top.uid()
                        )
                    {
                        self.stack.pop();
                        self.afe.pop();
                        if self.afe.is_empty() {
                            self.afe_dirty = false;
                        }
                        if self.pending.is_none() {
                            return Some((Event::Close { name: top.name }, TagId::DOC));
                        }
                        self.emit(Event::Close { name: top.name }, TagId::DOC);
                        return self.take_pending();
                    }
                }
            }
        }
        if self.in_select() {
            if tag == TagId::SELECT {
                if let Some(i) = self.find_open_tag(TagId::SELECT, F_TABLE_SCOPE) {
                    self.close_to(i);
                }
                return self.take_pending();
            }
            if tag == TagId::OPTION {
                if self.stack.last().is_some_and(|t| t.tag() == TagId::OPTION) {
                    let i = self.stack.len() - 1;
                    self.close_to(i);
                }
                return self.take_pending();
            }
            if tag == TagId::OPTGROUP {
                if self.stack.last().is_some_and(|t| t.tag() == TagId::OPTION)
                    && self.stack.len() >= 2
                    && self.stack[self.stack.len() - 2].tag() == TagId::OPTGROUP
                {
                    let i = self.stack.len() - 1;
                    self.close_to(i);
                }
                if self
                    .stack
                    .last()
                    .is_some_and(|t| t.tag() == TagId::OPTGROUP)
                {
                    let i = self.stack.len() - 1;
                    self.close_to(i);
                }
                return self.take_pending();
            }
            if matches!(tag, TagId::SCRIPT | TagId::TEMPLATE) {
                if self.stack.last().is_some_and(|t| t.tag() == tag) {
                    let i = self.stack.len() - 1;
                    self.close_to(i);
                }
                return self.take_pending();
            }
            // "in select in table": closing a table structure exits <select> first
            if matches!(
                tag,
                TagId::CAPTION
                    | TagId::TABLE
                    | TagId::TBODY
                    | TagId::TFOOT
                    | TagId::THEAD
                    | TagId::TR
                    | TagId::TD
                    | TagId::TH
            ) && self
                .find_open_tag(TagId::TABLE, F_TABLE_SCOPE)
                .is_some()
            {
                if self.find_open_tag(tag, F_TABLE_SCOPE).is_some() {
                    if let Some(si) = self.find_open_tag(TagId::SELECT, F_TABLE_SCOPE) {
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
        let f = tag.flags();
        if f & F_BODY_OR_HTML != 0 {
            return None; // the spec keeps body/html open until the end of the document
        }
        if self.in_table_context()
            && !(f & (F_TR | F_TD_TH | F_TSECTION | F_TCAP_COLG | F_COL | F_TABLE_CONTEXT) != 0)
        {
            if matches!(
                tag,
                TagId::BODY
                    | TagId::CAPTION
                    | TagId::COL
                    | TagId::COLGROUP
                    | TagId::HTML
                    | TagId::TBODY
                    | TagId::TD
                    | TagId::TFOOT
                    | TagId::TH
                    | TagId::THEAD
                    | TagId::TR
            ) {
                return None;
            }
            // Stray non-table end tags directly inside a table container are parse errors.
            if f & F_FORMAT != 0 {
                self.needs_dom_reparent = true;
            }
            return None;
        }
        if tag == TagId::BR {
            self.before_content = false;
            self.body_started = true;
            if self.afe_dirty {
                self.reconstruct_active_formatting();
            }
            self.emit(Event::Open { name: "br", attrs: "" }, TagId::BR);
            self.emit(Event::Close { name: "br" }, TagId::DOC);
            return self.take_pending();
        }
        // Before body content starts (or inside <head>), a stray </p> is ignored rather than
        // synthesizing a body-mode empty <p></p>.
        if f & F_P != 0
            && (!self.body_started
                || (self.open_head > 0
                    && self
                        .find_open_by(
                            |el| el.tag() == TagId::HEAD,
                            |el| matches!(el.tag(), TagId::BODY | TagId::TEMPLATE),
                        )
                        .is_some()))
        {
            return None;
        }
        if f & F_FORMAT != 0 && !self.in_foreign() && self.adoption_agency(tag) {
            return self.take_pending();
        }
        if let Some(top) = self.stack.last() {
            if top.tag() == tag && (tag != TagId::UNKNOWN || top.name.eq_ignore_ascii_case(name)) {
                let i = self.stack.len() - 1;
                self.close_to(i);
                return self.take_pending();
            }
        }
        let target = if f & F_HEADING != 0 {
            self.find_open_by(|el| el.flags & F_HEADING != 0, |el| el.flags & F_SCOPE != 0)
        } else if f & F_P != 0 {
            if let Some(i) = self.find_open_by(
                |el| el.tag() == TagId::P,
                |el| el.flags & F_SCOPE != 0 || el.tag() == TagId::BUTTON,
            ) {
                Some(i)
            } else {
                self.before_content = false;
                self.emit(Event::Open { name: "p", attrs: "" }, TagId::P);
                self.emit(Event::Close { name: "p" }, TagId::DOC);
                None
            }
        } else if f & F_LI != 0 {
            self.find_open_by(
                |el| el.tag() == TagId::LI,
                |el| el.flags & F_SCOPE != 0 || matches!(el.tag(), TagId::OL | TagId::UL),
            )
        } else if f & F_DT_DD != 0 {
            self.find_open_tag(tag, F_SCOPE)
        } else if f & (F_TR | F_TD_TH | F_TSECTION | F_TCAP_COLG) != 0 || tag == TagId::TABLE {
            self.find_open_tag(tag, F_TABLE_SCOPE)
        } else if f & F_CLOSES_P != 0 {
            // `</div>`, `</ul>`, `</section>`, ...: closes the element if it is *in scope* (everything above it,
            // e.g. an unclosed <li>, is popped too); a table cell / caption / template boundary stops the search
            self.find_open_tag(tag, F_SCOPE)
        } else {
            // generic end tag: walk down the stack, a "special" element blocks it
            let mut found = None;
            for (i, el) in self.stack.iter().enumerate().rev() {
                if el.tag() == tag
                    && (tag != TagId::UNKNOWN || el.name.eq_ignore_ascii_case(name))
                {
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
    ) -> Option<(Event<'a>, TagId)> {
        self.strip_leading_nl = false;
        let mut tag = TagId::from_name(raw_name);
        let mut f = tag.flags();
        let name = if f & F_IMAGE != 0 && !self.in_foreign() {
            tag = TagId::IMG;
            f = tag.flags();
            "img"
        } else {
            raw_name
        };
        if f & F_FRAME_TAG != 0 {
            if tag == TagId::FRAME && self.find_open_tag(TagId::FRAMESET, 0).is_none() {
                return None;
            }
            if tag == TagId::FRAMESET {
                self.frameset_mode = true;
            }
        }
        if f & F_HTML_TAG == 0 {
            self.before_content = false;
        }
        if self.open_select > 0 && self.in_select() {
            if f & F_SELECT != 0 {
                if let Some(i) = self.find_open_tag(TagId::SELECT, F_TABLE_SCOPE) {
                    self.close_to(i);
                }
                return self.take_pending();
            }
            if matches!(tag, TagId::INPUT | TagId::KEYGEN | TagId::TEXTAREA) {
                if let Some(i) = self.find_open_tag(TagId::SELECT, F_TABLE_SCOPE) {
                    self.close_to(i);
                }
            } else if matches!(
                tag,
                TagId::CAPTION
                    | TagId::TABLE
                    | TagId::TBODY
                    | TagId::TFOOT
                    | TagId::THEAD
                    | TagId::TR
                    | TagId::TD
                    | TagId::TH
            ) && self
                .find_open_tag(TagId::TABLE, F_TABLE_SCOPE)
                .is_some()
            {
                if let Some(i) = self.find_open_tag(TagId::SELECT, F_TABLE_SCOPE) {
                    self.close_to(i);
                }
            } else if !matches!(
                tag,
                TagId::OPTION | TagId::OPTGROUP | TagId::HR | TagId::SCRIPT | TagId::TEMPLATE
            ) {
                if matches!(tag, TagId::STYLE | TagId::TITLE | TagId::PLAINTEXT) {
                    self.needs_dom_reparent = true;
                }
                return None;
            }
        }
        if f & (F_TR | F_TD_TH | F_TSECTION | F_TCAP_COLG | F_COL) != 0
            && self
                .find_open_tag(TagId::TABLE, F_TABLE_SCOPE)
                .is_none()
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
                || matches!(tag, TagId::STYLE | TagId::SCRIPT | TagId::TEMPLATE)
                || (tag == TagId::INPUT
                    && tokenizer::find_attr(attrs, "type")
                        .is_some_and(|v| v.trim().eq_ignore_ascii_case("hidden")));
            if !allowed_in_table {
                self.needs_dom_reparent = true;
            }
        }
        self.implied_closes(f);
        if f & (F_COL | F_TR | F_TD_TH) != 0 {
            if f & F_COL != 0 {
                if let Some(i) = self.find_open_by(
                    |el| matches!(el.tag(), TagId::COLGROUP | TagId::TABLE),
                    |el| el.flags & F_TABLE_SCOPE != 0,
                ) {
                    if self.stack[i].tag() == TagId::TABLE {
                        self.emit(
                            Event::Open {
                                name: "colgroup",
                                attrs: "",
                            },
                            TagId::COLGROUP,
                        );
                        self.push_open("colgroup", TagId::COLGROUP, TagId::COLGROUP.flags());
                    }
                }
            } else if f & F_TR != 0 {
                if let Some(i) = self.find_open_by(
                    |el| {
                        matches!(
                            el.tag(),
                            TagId::TABLE | TagId::TBODY | TagId::THEAD | TagId::TFOOT
                        )
                    },
                    |_| false,
                ) {
                    if self.stack[i].tag() == TagId::TABLE {
                        self.emit(
                            Event::Open {
                                name: "tbody",
                                attrs: "",
                            },
                            TagId::TBODY,
                        );
                        self.push_open("tbody", TagId::TBODY, TagId::TBODY.flags());
                    }
                }
            } else if f & F_TD_TH != 0 {
                if let Some(i) = self.find_open_by(
                    |el| {
                        matches!(
                            el.tag(),
                            TagId::TR | TagId::TBODY | TagId::THEAD | TagId::TFOOT | TagId::TABLE
                        )
                    },
                    |_| false,
                ) {
                    let ctag = self.stack[i].tag();
                    if ctag == TagId::TABLE {
                        self.emit(
                            Event::Open {
                                name: "tbody",
                                attrs: "",
                            },
                            TagId::TBODY,
                        );
                        self.push_open("tbody", TagId::TBODY, TagId::TBODY.flags());
                    }
                    if matches!(
                        ctag,
                        TagId::TABLE | TagId::TBODY | TagId::THEAD | TagId::TFOOT
                    ) {
                        self.emit(
                            Event::Open {
                                name: "tr",
                                attrs: "",
                            },
                            TagId::TR,
                        );
                        self.push_open("tr", TagId::TR, TagId::TR.flags());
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
                if tag == TagId::A {
                    // HTML5: an active `<a>` in formatting elements after the last marker closes first
                    self.adoption_agency(TagId::A);
                    if self.afe_dirty {
                        self.reconstruct_active_formatting();
                    }
                } else {
                    if self.afe_dirty {
                        self.reconstruct_active_formatting();
                    }
                    self.adoption_agency(TagId::NOBR);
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
                self.pending = Some((Event::Close { name }, TagId::DOC));
                return Some((ev_open, tag));
            }
            self.emit(ev_open, tag);
            self.emit(Event::Close { name }, TagId::DOC);
            return self.take_pending();
        }
        let uid = self.push_open(name, tag, f);
        if f & F_FORMAT != 0 && !self.in_foreign() && !self.in_select() {
            self.push_afe(name, attrs, f, tag, uid);
        }
        if f & F_STRIP_NL != 0 {
            self.strip_leading_nl = true;
        }
        if self.pending.is_none() {
            return Some((ev_open, tag));
        }
        self.emit(ev_open, tag);
        self.take_pending()
    }

    #[inline]
    pub(crate) fn next_tagged(&mut self) -> Option<(Event<'a>, TagId)> {
        loop {
            if let Some(e) = self.take_pending() {
                return Some(e);
            }
            match self.tok.next_token() {
                None => {
                    // end of input: close everything still open
                    let el = self.stack.pop()?;
                    return Some((Event::Close { name: el.name }, TagId::DOC));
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
                            return Some((Event::Text { text, decode }, TagId::TEXT));
                        }
                        self.emit(Event::Text { text, decode }, TagId::TEXT);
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
                    if self.frameset_mode && self.find_open_tag(TagId::NOFRAMES, 0).is_none() {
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
                                self.emit(
                                    Event::Text {
                                        text: &text[start..i],
                                        decode,
                                    },
                                    TagId::TEXT,
                                );
                            }
                        }
                        continue;
                    }
                    if decode && !in_table && self.afe_dirty {
                        self.reconstruct_active_formatting();
                    }
                    if self.pending.is_none() {
                        return Some((Event::Text { text, decode }, TagId::TEXT));
                    }
                    self.emit(Event::Text { text, decode }, TagId::TEXT);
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

/// Fast detector for HTML inputs that trigger cross-block adoption agency or table foster parenting.
pub fn has_dom_reparenting_quirk(src: &str) -> bool {
    let mut events = Events::new(src);
    while events.next_tagged().is_some() {
        if events.needs_dom_reparent() {
            return true;
        }
    }
    events.needs_dom_reparent()
}

impl<'a> Iterator for Events<'a> {
    type Item = Event<'a>;

    #[inline]
    fn next(&mut self) -> Option<Event<'a>> {
        self.next_tagged().map(|(ev, _)| ev)
    }
}
