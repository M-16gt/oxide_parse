//! Adaptive element relocation. When a selector stops matching after a redesign, find the element that is
//! *most similar* to the one it used to match, instead of failing.
//!
//! It is a recovery path, not the hot path:
//!
//! * selector matches  -> use the match (the first time, remember a fingerprint of it);
//! * selector is empty -> compare candidates with the remembered fingerprint, take the best one above the
//!   threshold and remember its (new) fingerprint ("heal").
//!
//! Everything is generic over [`Dom`] (needs the introspection group: `name`, `attrs`, `parent`, `children`).
use crate::dom::Dom;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;

/// Current structural version of [`Fingerprint`].
pub const FINGERPRINT_VERSION: u32 = 1;
/// Current schema version of serialized persisted adaptive stores.
pub const STORE_FORMAT_VERSION: u32 = 1;

fn default_fp_version() -> u32 {
    FINGERPRINT_VERSION
}

/// An adaptive selector that found nothing and could not be relocated: input for a (human or LLM) repair.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct AdaptiveMiss {
    pub key: String,
    pub css: String,
    /// what the element used to look like (`None`: nothing was ever learned for this key)
    pub fingerprint: Option<Fingerprint>,
}

/// A structural description of one element.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Fingerprint {
    #[serde(default = "default_fp_version")]
    pub version: u32,
    pub tag: String,
    /// attributes sorted by name (values clipped)
    pub attrs: Vec<(String, String)>,
    /// normalised, clipped text (empty in the "light" fingerprint)
    pub text: String,
    /// tag names from the top-level element down to the parent
    pub path: Vec<String>,
    pub parent: Option<ParentFp>,
    pub prev: Option<String>,
    pub next: Option<String>,
    /// tag names of the element children (first 16)
    pub children: Vec<String>,
    /// up to three distinct values the selector produced when the fingerprint was taken (clipped): shown to a
    /// (human or LLM) repair next to the old element description
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub samples: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ParentFp {
    pub tag: String,
    pub classes: Vec<String>,
    pub id: Option<String>,
}

fn clip(s: &str, max: usize) -> String {
    s.chars().take(max).collect()
}

fn classes_of(attrs: &[(String, String)]) -> impl Iterator<Item = &str> {
    attrs
        .iter()
        .find(|(k, _)| k == "class")
        .into_iter()
        .flat_map(|(_, v)| v.split_whitespace())
}

fn tag_of<D: Dom>(dom: &D, n: &D::Node) -> String {
    dom.name(n).map(|c| c.to_ascii_lowercase()).unwrap_or_default()
}

fn fingerprint_text<D: Dom>(dom: &D, node: &D::Node) -> String {
    dom.with_text(node, |text| {
        text.split_whitespace()
            .enumerate()
            .flat_map(|(i, word)| (i != 0).then_some(' ').into_iter().chain(word.chars()))
            .take(200)
            .collect()
    })
}

/// Describe `n`. `with_text = false` skips the (potentially large) text: used for the cheap first pass.
pub fn fingerprint<D: Dom>(dom: &D, n: &D::Node, with_text: bool) -> Fingerprint {
    let mut attrs: Vec<(String, String)> = Vec::new();
    dom.attrs(n, &mut attrs);
    attrs.sort();
    for (_, value) in &mut attrs {
        if let Some((end, _)) = value.char_indices().nth(120) {
            value.truncate(end);
        }
    }

    let text = if with_text { fingerprint_text(dom, n) } else { String::new() };

    let mut path: Vec<String> = Vec::new();
    let mut cur = dom.parent(n);
    while let Some(p) = cur {
        path.push(tag_of(dom, &p));
        cur = dom.parent(&p);
    }
    path.reverse();

    let parent = dom.parent(n).map(|p| {
        let mut pa: Vec<(String, String)> = Vec::new();
        dom.attrs(&p, &mut pa);
        let id = pa.iter().find(|(k, _)| k == "id").map(|(_, v)| clip(v, 60));
        ParentFp { tag: tag_of(dom, &p), classes: classes_of(&pa).map(str::to_owned).collect(), id }
    });

    let prev = dom.prev_sibling(n).map(|s| tag_of(dom, &s));
    let next = dom.next_sibling(n).map(|s| tag_of(dom, &s));

    let mut ch: Vec<D::Node> = Vec::new();
    dom.children(n, &mut ch);
    let children = ch.iter().take(16).map(|c| tag_of(dom, c)).collect();

    Fingerprint { version: FINGERPRINT_VERSION, tag: tag_of(dom, n), attrs, text, path, parent, prev, next, children, samples: Vec::new() }
}

// ---------------------------------------------------------------------------------------------
// similarity
// ---------------------------------------------------------------------------------------------

fn jaccard<T: Eq + std::hash::Hash>(a: &HashSet<T>, b: &HashSet<T>) -> f64 {
    if a.is_empty() && b.is_empty() {
        return 1.0;
    }
    let inter = a.intersection(b).count();
    inter as f64 / (a.len() + b.len() - inter) as f64
}

fn set_score<T: Eq + std::hash::Hash>(a: &[T], b: &[T]) -> f64 {
    if a == b {
        return 1.0;
    }
    if a.is_empty() || b.is_empty() || (a.len() == 1 && b.len() == 1) {
        return 0.0;
    }
    jaccard(&a.iter().collect(), &b.iter().collect())
}

fn lcs(a: &[String], b: &[String]) -> usize {
    // DOM paths usually share most of their ancestors. Only compare the differing tails.
    let prefix = a.iter().zip(b).take_while(|(x, y)| x == y).count();
    let (a, b) = if a.len() < b.len() { (b, a) } else { (a, b) };
    if prefix == b.len() {
        return prefix;
    }
    let mut row = vec![0usize; b.len() - prefix + 1];
    for x in &a[prefix..] {
        let mut diagonal = 0;
        for (j, y) in b[prefix..].iter().enumerate() {
            let above = row[j + 1];
            row[j + 1] = if x == y { diagonal + 1 } else { above.max(row[j]) };
            diagonal = above;
        }
    }
    prefix + row[b.len() - prefix]
}

const W_TAG: f64 = 0.15;
const W_ATTRS: f64 = 0.25;
const W_TEXT: f64 = 0.20;
const W_PATH: f64 = 0.15;
const W_PARENT: f64 = 0.10;
const W_SIBLINGS: f64 = 0.05;
const W_CHILDREN: f64 = 0.10;

fn attrs_score(a: &Fingerprint, b: &Fingerprint) -> f64 {
    if a.attrs == b.attrs {
        return 1.0;
    }
    let pairs = set_score(&a.attrs, &b.attrs);
    let ca: HashSet<&str> = classes_of(&a.attrs).collect();
    let cb: HashSet<&str> = classes_of(&b.attrs).collect();
    if ca.is_empty() && cb.is_empty() {
        pairs
    } else {
        0.5 * pairs + 0.5 * jaccard(&ca, &cb)
    }
}

fn text_score(a: &Fingerprint, b: &Fingerprint) -> f64 {
    if a.text == b.text {
        return 1.0;
    }
    if !a.text.contains(char::is_whitespace) && !b.text.contains(char::is_whitespace) {
        return 0.0;
    }
    let wa: HashSet<&str> = a.text.split_whitespace().collect();
    let wb: HashSet<&str> = b.text.split_whitespace().collect();
    if wa.is_empty() && wb.is_empty() {
        return 1.0;
    }
    if wa.is_empty() || wb.is_empty() {
        return 0.0;
    }
    2.0 * wa.intersection(&wb).count() as f64 / (wa.len() + wb.len()) as f64
}

fn path_score(a: &Fingerprint, b: &Fingerprint) -> f64 {
    let m = a.path.len().max(b.path.len());
    if m == 0 {
        1.0
    } else {
        lcs(&a.path, &b.path) as f64 / m as f64
    }
}

fn parent_score(a: &Fingerprint, b: &Fingerprint) -> f64 {
    match (&a.parent, &b.parent) {
        (None, None) => 1.0,
        (Some(x), Some(y)) => {
            let tag_m = (x.tag == y.tag) as u8 as f64;
            let cls_m = set_score(&x.classes, &y.classes);
            if x.id.is_some() || y.id.is_some() {
                let id_m = (x.id == y.id) as u8 as f64;
                0.4 * tag_m + 0.35 * cls_m + 0.25 * id_m
            } else {
                0.5 * tag_m + 0.5 * cls_m
            }
        }
        _ => 0.0,
    }
}

fn value_shape(s: &str) -> Vec<u8> {
    let mut out = Vec::new();
    let mut last_cat = 0u8;
    for c in s.trim().chars() {
        let cat = if c.is_ascii_digit() {
            b'#'
        } else if c.is_alphabetic() {
            b'a'
        } else if matches!(c, '$' | '€' | '£' | '₽' | '¥' | '₩' | '₹') {
            b'$'
        } else if c.is_whitespace() {
            b' '
        } else {
            b'.'
        };
        if cat != last_cat || cat == b'$' {
            out.push(cat);
            last_cat = cat;
        }
    }
    out
}

/// Break ties between structurally identical candidates using previously extracted `samples`.
fn sample_tiebreak(fps: &[&Fingerprint], cand: &Fingerprint) -> f64 {
    let cand_t = cand.text.trim();
    if cand_t.is_empty() {
        return 0.0;
    }
    let cand_low = cand_t.to_ascii_lowercase();
    let cand_shape = value_shape(cand_t);
    let mut best = 0.0f64;
    for r in fps {
        for s in &r.samples {
            let st = s.trim();
            if st.is_empty() {
                continue;
            }
            if st == cand_t {
                return 1.0;
            }
            let st_low = st.to_ascii_lowercase();
            if st_low == cand_low {
                best = best.max(0.95);
            } else if (!cand_low.is_empty() && st_low.contains(&cand_low))
                || (!st_low.is_empty() && cand_low.contains(&st_low))
            {
                best = best.max(0.75);
            } else if !cand_shape.is_empty() && value_shape(st) == cand_shape {
                best = best.max(0.5);
            }
        }
    }
    best
}

fn siblings_score(a: &Fingerprint, b: &Fingerprint) -> f64 {
    0.5 * (a.prev == b.prev) as u8 as f64 + 0.5 * (a.next == b.next) as u8 as f64
}

fn children_score(a: &Fingerprint, b: &Fingerprint) -> f64 {
    set_score(&a.children, &b.children)
}

/// Reuse the same structural comparison for pruning and final scoring. Preserve the
/// addition order of `similarity` so exact thresholds keep their previous meaning.
struct Structure {
    tag_attrs: f64,
    path: f64,
    parent: f64,
    siblings: f64,
    children: f64,
}

impl Structure {
    fn compare(a: &Fingerprint, b: &Fingerprint) -> Self {
        Self {
            tag_attrs: W_TAG * (a.tag == b.tag) as u8 as f64 + W_ATTRS * attrs_score(a, b),
            path: W_PATH * path_score(a, b),
            parent: W_PARENT * parent_score(a, b),
            siblings: W_SIBLINGS * siblings_score(a, b),
            children: W_CHILDREN * children_score(a, b),
        }
    }

    fn with_text(&self, text: f64) -> f64 {
        self.tag_attrs + W_TEXT * text + self.path + self.parent + self.siblings + self.children
    }
}

/// Everything except the text, rescaled to 0..1.
fn light_similarity(a: &Fingerprint, b: &Fingerprint) -> f64 {
    Structure::compare(a, b).with_text(0.0) / (1.0 - W_TEXT)
}

/// Weighted similarity in 0..=1 (1 = identical description).
pub fn similarity(a: &Fingerprint, b: &Fingerprint) -> f64 {
    Structure::compare(a, b).with_text(text_score(a, b))
}

/// Store key of the last healed fingerprint of `key` (the baseline stays under `key`).
pub fn healed_key(key: &str) -> String {
    format!("{key}#healed")
}

/// Find the element most similar to any of the reference fingerprints `fps` (the first one is the
/// baseline) below any of `roots`. `all_sel` must be a compiled `*` selector.
/// Returns the node and its fresh fingerprint if the best score reaches `threshold`.
pub fn relocate<D: Dom>(dom: &D, roots: &[D::Node], all_sel: &D::Sel, fps: &[&Fingerprint], threshold: f64) -> Option<(D::Node, Fingerprint)> {
    best_candidate(dom, roots, all_sel, fps, threshold, None, |_, _| true)
}

/// Rank every candidate that can still win, retaining only the winner and the strongest
/// different text. An arbitrary top-k structural cutoff loses late matches and hides rivals.
fn best_candidate<D: Dom>(
    dom: &D,
    roots: &[D::Node],
    all_sel: &D::Sel,
    fps: &[&Fingerprint],
    threshold: f64,
    min_margin: Option<f64>,
    eligible: impl Fn(&D::Node, &Fingerprint) -> bool,
) -> Option<(D::Node, Fingerprint)> {
    let mut candidates = Vec::new();
    for root in roots {
        dom.select(root, all_sel, false, &mut candidates);
    }
    // In missing mode, keep the original tag preference unless a replacement has
    // actual matching content. Empty attributes and an old position alone are weak evidence.
    let prefer_tag = min_margin.is_none() && candidates.iter().any(|n| {
        dom.name(n).is_some_and(|tag| fps.iter().any(|r| tag.eq_ignore_ascii_case(&r.tag)))
    });
    let mut structures = Vec::with_capacity(fps.len());
    let mut seen = HashSet::new();
    let mut best: Option<(f64, D::Node, Fingerprint)> = None;
    let mut rival = f64::NEG_INFINITY;
    let rival_floor = threshold * 0.85;
    for node in candidates {
        if roots.len() > 1 && !seen.insert(dom.node_key(&node)) {
            continue;
        }
        let mut fp = fingerprint(dom, &node, false);
        let winning_score = best.as_ref().map_or(threshold, |b| b.0.max(threshold));
        let floor = match min_margin {
            Some(margin) => (winning_score - margin).max(rival_floor),
            None => winning_score - 1e-6,
        };
        // Changing the tag costs W_TAG, but a strong text and attribute match can still win.
        structures.clear();
        structures.extend(fps.iter().map(|r| Structure::compare(r, &fp)));
        if !structures.iter().any(|s| s.with_text(1.0) >= floor) || !eligible(&node, &fp) {
            continue;
        }
        fp.text = fingerprint_text(dom, &node);
        if prefer_tag && !fps.iter().any(|r| {
            r.tag == fp.tag
                || (!fp.text.is_empty() && r.text == fp.text)
                || r.attrs.iter().any(|attr| !attr.1.is_empty() && fp.attrs.binary_search(attr).is_ok())
        }) {
            continue;
        }
        let score = structures.iter().zip(fps).map(|(s, r)| {
            let ts = if min_margin.is_some() { verified_text_score(r, &fp) } else { text_score(r, &fp) };
            s.with_text(ts)
        }).fold(0.0, f64::max);
        if min_margin.is_none() && score < threshold {
            continue;
        }
        if let Some((current_score, _, current)) = &best {
            let different = fp.text != current.text;
            let tied = if min_margin.is_some() {
                score == *current_score
            } else {
                (score - *current_score).abs() <= 1e-6
            };
            let better = if tied {
                different && sample_tiebreak(fps, &fp) > sample_tiebreak(fps, current)
            } else {
                score > *current_score
            };
            if !better {
                if different {
                    rival = rival.max(score);
                }
                continue;
            }
            if different {
                rival = *current_score;
            }
        }
        best = Some((score, node, fp));
    }

    let (score, node, fp) = best?;
    if score < threshold || min_margin.is_some_and(|margin| rival >= rival_floor && score - rival < margin) {
        return None;
    }
    Some((node, fp))
}

/// Relocation of a *list* of records (`adaptive` before `map`/`filter`/`count`/etc.): finds the best match plus
/// peer elements (under the same parent, or if wrapped in grid columns/rows, under the nearest common container)
/// that have the same tag, depth, and look at least `0.85 * threshold` like the reference, in document order.
pub fn relocate_list<D: Dom>(dom: &D, roots: &[D::Node], all_sel: &D::Sel, fps: &[&Fingerprint], threshold: f64) -> Option<(Vec<D::Node>, Fingerprint)> {
    let (best, fresh) = relocate(dom, roots, all_sel, fps, threshold)?;
    let parent = match dom.parent(&best) {
        Some(p) => p,
        None => return Some((vec![best], fresh)),
    };
    let me = dom.node_key(&best);
    let tag = tag_of(dom, &best);
    let floor = threshold * 0.85;
    let matches_ref = |dom: &D, k: &D::Node| -> bool {
        if dom.node_key(k) == me {
            return true;
        }
        if tag_of(dom, k) != tag {
            return false;
        }
        let f = fingerprint(dom, k, true);
        fps.iter().map(|r| similarity(r, &f)).fold(0.0, f64::max) >= floor
    };

    let mut kids: Vec<D::Node> = Vec::new();
    dom.children(&parent, &mut kids);
    let mut out: Vec<D::Node> = Vec::new();
    for k in kids {
        if matches_ref(dom, &k) {
            out.push(k);
        }
    }
    if out.len() >= 2 {
        return Some((out, fresh));
    }

    // Items wrapped in column/row containers (e.g. `<div class="col"><article>...</article></div>`):
    // walk up up to 3 ancestors (without leaving `roots`) to find sibling wrappers at the same path depth.
    let root_keys: HashSet<usize> = roots.iter().map(|r| dom.node_key(r)).collect();
    let target_depth = fresh.path.len();
    let mut anc_opt = Some(parent);
    for _ in 0..3 {
        let Some(anc) = anc_opt else { break };
        if !root_keys.contains(&dom.node_key(&anc)) {
            if let Some(up) = dom.parent(&anc) {
                let mut desc: Vec<D::Node> = Vec::new();
                dom.select(&up, all_sel, false, &mut desc);
                let mut seen: HashSet<usize> = HashSet::new();
                let mut peer_out: Vec<D::Node> = Vec::new();
                for cand in desc {
                    if !seen.insert(dom.node_key(&cand)) {
                        continue;
                    }
                    if dom.node_key(&cand) == me {
                        peer_out.push(cand);
                        continue;
                    }
                    if tag_of(dom, &cand) != tag {
                        continue;
                    }
                    let f = fingerprint(dom, &cand, true);
                    if f.path.len() == target_depth
                        && fps.iter().map(|r| similarity(r, &f)).fold(0.0, f64::max) >= floor
                    {
                        peer_out.push(cand);
                    }
                }
                if peer_out.len() >= 2 {
                    return Some((peer_out, fresh));
                }
                anc_opt = Some(up);
                continue;
            }
        }
        break;
    }

    if out.is_empty() {
        return Some((vec![best], fresh));
    }
    Some((out, fresh))
}

// ---------------------------------------------------------------------------------------------
// Adaptive v3 (direct-match verification, role/struck-through guards) & structural discovery
// ---------------------------------------------------------------------------------------------

pub fn is_struck_tag(tag: &str) -> bool {
    matches!(tag, "del" | "s" | "strike")
}

pub fn fp_was_struck(fp: &Fingerprint) -> bool {
    is_struck_tag(&fp.tag) || fp.path.iter().any(|t| is_struck_tag(t))
}

pub fn is_price_field(key: &str, role: Option<&str>, base: &Fingerprint) -> bool {
    if let Some(r) = role {
        return matches!(
            r.to_ascii_lowercase().as_str(),
            "price" | "current_price" | "current_purchase_price"
        );
    }
    let low_key = key.to_ascii_lowercase();
    if low_key.contains("old_price") || low_key.contains("oldprice") {
        return false;
    }
    if low_key.contains("price") {
        return true;
    }
    base.samples.iter().any(|s| {
        s.chars()
            .any(|c| matches!(c, '$' | '€' | '£' | '₽' | '¥' | '₩' | '₹'))
    })
}

fn contains_any_ascii_ci(haystack: &str, needles: &[&str]) -> bool {
    let low = haystack.to_ascii_lowercase();
    needles.iter().any(|n| low.contains(n))
}

const NON_CURRENT_PRICE_ATTR_TOKENS: &[&str] = &[
    "old-price",
    "old_price",
    "was-price",
    "was_price",
    "original-price",
    "orig-price",
    "list-price",
    "compare-at",
    "strikethrough",
    "line-through",
    "installment",
    "per-month",
    "per_month",
    "monthly",
];

const NON_CURRENT_PRICE_TEXT_TOKENS: &[&str] = &["/мес", "в месяц", "/mo", "per month"];

pub fn node_is_non_current_price<D: Dom>(
    dom: &D,
    n: &D::Node,
    stop_roots: &HashSet<usize>,
    check_price_tokens: bool,
) -> bool {
    let mut attrs: Vec<(String, String)> = Vec::new();
    let mut cur = Some(n.clone());
    let mut depth = 0usize;
    while let Some(el) = cur {
        let key = dom.node_key(&el);
        let tag = tag_of(dom, &el);
        if is_struck_tag(&tag) {
            return true;
        }
        attrs.clear();
        dom.attrs(&el, &mut attrs);
        for (k, v) in &attrs {
            if k.eq_ignore_ascii_case("style") && v.to_ascii_lowercase().contains("line-through") {
                return true;
            }
            if check_price_tokens
                && matches!(
                    k.to_ascii_lowercase().as_str(),
                    "class" | "id" | "data-testid" | "data-role" | "aria-label"
                )
                && contains_any_ascii_ci(v, NON_CURRENT_PRICE_ATTR_TOKENS)
            {
                return true;
            }
        }
        if stop_roots.contains(&key) || depth >= 16 {
            break;
        }
        cur = dom.parent(&el);
        depth += 1;
    }
    if check_price_tokens {
        let txt = dom.text(n).to_ascii_lowercase();
        if NON_CURRENT_PRICE_TEXT_TOKENS.iter().any(|t| txt.contains(t)) {
            return true;
        }
    }
    false
}

fn descendant_is_non_current_price<D: Dom>(
    dom: &D,
    n: &D::Node,
    container_key: usize,
    check_price_tokens: bool,
) -> bool {
    let mut attrs: Vec<(String, String)> = Vec::new();
    let mut cur = Some(n.clone());
    let mut depth = 0usize;
    while let Some(el) = cur {
        let key = dom.node_key(&el);
        if key == container_key {
            break;
        }
        let tag = tag_of(dom, &el);
        if is_struck_tag(&tag) {
            return true;
        }
        attrs.clear();
        dom.attrs(&el, &mut attrs);
        for (k, v) in &attrs {
            if k.eq_ignore_ascii_case("style") && v.to_ascii_lowercase().contains("line-through") {
                return true;
            }
            if check_price_tokens
                && matches!(
                    k.to_ascii_lowercase().as_str(),
                    "class" | "id" | "data-testid" | "data-role" | "aria-label"
                )
                && contains_any_ascii_ci(v, NON_CURRENT_PRICE_ATTR_TOKENS)
            {
                return true;
            }
        }
        if depth >= 16 {
            break;
        }
        cur = dom.parent(&el);
        depth += 1;
    }
    if check_price_tokens {
        let txt = dom.text(n).to_ascii_lowercase();
        if NON_CURRENT_PRICE_TEXT_TOKENS.iter().any(|t| txt.contains(t)) {
            return true;
        }
    }
    false
}

/// Outcome of inspecting descendants of a candidate price node for struck or competing prices.
pub enum PriceContainerCheck<N> {
    Clean,
    NarrowTo(N),
    FilterSubtrees(HashSet<usize>),
    Ambiguous,
}

fn is_thousands_space(ch: char) -> bool {
    matches!(ch, ' ' | '\u{00a0}' | '\u{202f}')
}

/// Extract distinct formatted numeric amounts from text while keeping valid thousands/decimal groups intact.
pub fn extract_price_numbers_from_text(s: &str, out: &mut Vec<String>) {
    let chars: Vec<char> = s.chars().collect();
    let n = chars.len();
    let mut i = 0usize;
    while i < n {
        if !chars[i].is_ascii_digit() {
            i += 1;
            continue;
        }
        let start = i;
        let mut group_len = 0usize;
        let mut seen_decimal = false;
        let mut seen_thousands_sep: Option<char> = None;
        while i < n {
            if chars[i].is_ascii_digit() {
                group_len += 1;
                i += 1;
                continue;
            }
            let sep = chars[i];
            if !seen_decimal && (sep == '.' || sep == ',') {
                let mut dcount = 0usize;
                while i + 1 + dcount < n && chars[i + 1 + dcount].is_ascii_digit() {
                    dcount += 1;
                }
                if dcount == 3 && (1..=3).contains(&group_len) && seen_thousands_sep.map_or(true, |p| p == sep) {
                    seen_thousands_sep = Some(sep);
                    group_len = 0;
                    i += 1;
                    continue;
                }
                if dcount >= 1 && seen_thousands_sep != Some(sep) {
                    seen_decimal = true;
                    group_len = 0;
                    i += 1;
                    continue;
                }
                break;
            }
            if !seen_decimal && (sep == '\'' || is_thousands_space(sep)) {
                let mut dcount = 0usize;
                while i + 1 + dcount < n && chars[i + 1 + dcount].is_ascii_digit() {
                    dcount += 1;
                }
                let ok_group = (seen_thousands_sep.is_none() && (1..=3).contains(&group_len))
                    || (seen_thousands_sep == Some(' ') && group_len == 3);
                if dcount == 3 && ok_group {
                    seen_thousands_sep = Some(if sep == '\'' { '\'' } else { ' ' });
                    group_len = 0;
                    i += 1;
                    continue;
                }
                break;
            }
            break;
        }
        let tok: String = chars[start..i].iter().collect();
        if !tok.is_empty() && !out.contains(&tok) {
            out.push(tok);
        }
    }
}

fn is_fractional_price_suffix<D: Dom>(dom: &D, n: &D::Node) -> bool {
    let t = dom.text(n);
    let tr = t.trim();
    if tr.is_empty() || !tr.chars().any(|c| c.is_ascii_digit()) {
        return false;
    }
    let tag = tag_of(dom, n);
    if (tag == "sup" || tag == "sub") && tr.len() <= 4 {
        return true;
    }
    if (tr.starts_with('.') || tr.starts_with(',')) && tr.len() <= 3 && tr[1..].chars().all(|c| c.is_ascii_digit()) {
        return true;
    }
    false
}

fn collect_minimal_price_texts<D: Dom>(
    dom: &D,
    n: &D::Node,
    struck_keys: &HashSet<usize>,
    out: &mut Vec<String>,
) {
    if struck_keys.contains(&dom.node_key(n)) {
        return;
    }
    let mut kids: Vec<D::Node> = Vec::new();
    dom.children(n, &mut kids);
    let digit_kids: Vec<usize> = kids
        .iter()
        .enumerate()
        .filter(|(_, ch)| {
            !struck_keys.contains(&dom.node_key(ch))
                && dom.text(ch).chars().any(|c| c.is_ascii_digit())
        })
        .map(|(i, _)| i)
        .collect();

    if digit_kids.is_empty() {
        let t = dom.text(n).trim().to_string();
        if t.chars().any(|c| c.is_ascii_digit()) {
            out.push(t);
        }
        return;
    }

    // Two adjacent sibling pieces like <span>70</span><sup>99</sup> or <span>70</span><span>.99</span>
    // represent one composite price rather than competing prices.
    if digit_kids.len() == 2 && is_fractional_price_suffix(dom, &kids[digit_kids[1]]) {
        let mut combined = dom.text(&kids[digit_kids[0]]).trim().to_string();
        combined.push_str(dom.text(&kids[digit_kids[1]]).trim());
        out.push(combined);
        return;
    }

    let has_loose_direct = dom
        .direct_texts(n)
        .iter()
        .any(|dt| dt.trim().chars().any(|c| c.is_ascii_digit()));
    if has_loose_direct {
        for dt in dom.direct_texts(n) {
            let t = dt.trim();
            if t.chars().any(|c| c.is_ascii_digit()) {
                out.push(t.to_string());
            }
        }
    }
    for i in digit_kids {
        collect_minimal_price_texts(dom, &kids[i], struck_keys, out);
    }
}

/// Inspect a matched price container for struck-out prices (e.g. `<del>100</del><strong>70</strong>`)
/// or multiple competing non-struck price values.
pub fn inspect_price_container<D: Dom>(
    dom: &D,
    node: &D::Node,
    all_sel: &D::Sel,
    reject_struck: bool,
) -> PriceContainerCheck<D::Node> {
    let container_key = dom.node_key(node);
    let mut desc: Vec<D::Node> = Vec::new();
    dom.select(node, all_sel, false, &mut desc);
    desc.retain(|d| dom.node_key(d) != container_key);
    if desc.is_empty() {
        let mut nums: Vec<String> = Vec::new();
        extract_price_numbers_from_text(&dom.text(node), &mut nums);
        return if nums.len() >= 2 {
            PriceContainerCheck::Ambiguous
        } else {
            PriceContainerCheck::Clean
        };
    }

    let mut struck_keys: HashSet<usize> = HashSet::new();
    if reject_struck {
        for d in &desc {
            if descendant_is_non_current_price(dom, d, container_key, true) {
                struck_keys.insert(dom.node_key(d));
            }
        }
    }

    let mut ancestor_of_struck: HashSet<usize> = HashSet::new();
    for d in &desc {
        let dk = dom.node_key(d);
        if !struck_keys.contains(&dk) {
            continue;
        }
        let mut cur = dom.parent(d);
        let mut depth = 0usize;
        while let Some(p) = cur {
            let pk = dom.node_key(&p);
            ancestor_of_struck.insert(pk);
            if pk == container_key || depth >= 16 {
                break;
            }
            cur = dom.parent(&p);
            depth += 1;
        }
    }

    let mut stack: Vec<D::Node> = vec![node.clone()];
    let mut visited: HashSet<usize> = HashSet::new();
    let mut clean_branches: Vec<D::Node> = Vec::new();
    let mut loose_digit_texts: Vec<String> = Vec::new();
    let mut extra_non_digit_text = false;
    while let Some(cur) = stack.pop() {
        let ck = dom.node_key(&cur);
        if !visited.insert(ck) {
            continue;
        }
        for dt in dom.direct_texts(&cur) {
            let t = dt.trim();
            if t.is_empty() {
                continue;
            }
            if t.chars().any(|c| c.is_ascii_digit()) {
                loose_digit_texts.push(t.to_string());
            } else {
                extra_non_digit_text = true;
            }
        }
        let mut kids: Vec<D::Node> = Vec::new();
        dom.children(&cur, &mut kids);
        for ch in kids {
            let chk = dom.node_key(&ch);
            if struck_keys.contains(&chk) {
                continue;
            }
            if ancestor_of_struck.contains(&chk) {
                stack.push(ch);
            } else {
                let txt = dom.text(&ch);
                if txt.chars().any(|c| c.is_ascii_digit()) {
                    clean_branches.push(ch);
                } else if !txt.trim().is_empty() {
                    extra_non_digit_text = true;
                }
            }
        }
    }

    let mut price_values: Vec<String> = loose_digit_texts.clone();
    for br in &clean_branches {
        collect_minimal_price_texts(dom, br, &struck_keys, &mut price_values);
    }
    let mut distinct_prices: Vec<String> = Vec::new();
    for p in price_values {
        if !p.is_empty() {
            extract_price_numbers_from_text(&p, &mut distinct_prices);
        }
    }

    if struck_keys.is_empty() {
        if distinct_prices.len() >= 2 {
            PriceContainerCheck::Ambiguous
        } else {
            PriceContainerCheck::Clean
        }
    } else if distinct_prices.is_empty() || distinct_prices.len() >= 2 {
        PriceContainerCheck::Ambiguous
    } else if loose_digit_texts.is_empty() && !extra_non_digit_text {
        if let [only] = clean_branches.as_slice() {
            PriceContainerCheck::NarrowTo(only.clone())
        } else {
            PriceContainerCheck::FilterSubtrees(struck_keys)
        }
    } else {
        PriceContainerCheck::FilterSubtrees(struck_keys)
    }
}

/// Similarity variant used by Adaptive v3 verification/relocation: numeric price edits keep structure+shape weight.
pub fn verified_similarity(a: &Fingerprint, b: &Fingerprint) -> f64 {
    Structure::compare(a, b).with_text(verified_text_score(a, b))
}

fn verified_text_score(a: &Fingerprint, b: &Fingerprint) -> f64 {
    let mut ts = text_score(a, b);
    if ts == 0.0 && !a.text.is_empty() && !b.text.is_empty() {
        let sa = value_shape(&a.text);
        if sa.contains(&b'#') && sa == value_shape(&b.text) {
            ts = 0.65;
        }
    }
    ts
}

pub fn verified_similarity_best(fps: &[&Fingerprint], cand: &Fingerprint) -> f64 {
    fps.iter()
        .map(|r| verified_similarity(r, cand))
        .fold(0.0, f64::max)
}

/// Relocate with semantic guards and ambiguity margin checks.
/// Returns `None` if no candidate reaches `threshold` or a distinct rival sits within `min_margin`.
#[allow(clippy::too_many_arguments)]
pub fn relocate_verified<D: Dom>(
    dom: &D,
    roots: &[D::Node],
    all_sel: &D::Sel,
    fps: &[&Fingerprint],
    threshold: f64,
    min_margin: f64,
    excluded_keys: &HashSet<usize>,
    reject_struck: bool,
    price_role: bool,
) -> Option<(D::Node, Fingerprint)> {
    let root_keys: HashSet<usize> = roots.iter().map(|r| dom.node_key(r)).collect();
    let base_is_leaf = fps.first().map_or(false, |b| b.children.is_empty());
    best_candidate(dom, roots, all_sel, fps, threshold, Some(min_margin), |n, fp| {
        if excluded_keys.contains(&dom.node_key(n)) || (base_is_leaf && fp.children.len() >= 2) {
            return false;
        }
        if reject_struck && node_is_non_current_price(dom, n, &root_keys, price_role) {
            return false;
        }
        if price_role {
            if !dom.with_text(n, |text| text.bytes().any(|c| c.is_ascii_digit())) {
                return false;
            }
            match inspect_price_container(dom, n, all_sel, reject_struck) {
                PriceContainerCheck::Ambiguous | PriceContainerCheck::NarrowTo(_) => return false,
                PriceContainerCheck::Clean | PriceContainerCheck::FilterSubtrees(_) => {}
            }
        }
        true
    })
}

fn is_chrome_container(tag: &str) -> bool {
    matches!(
        tag,
        "nav" | "header" | "footer" | "aside" | "menu" | "script" | "style" | "select" | "datalist" | "head"
    )
}

fn is_ad_outlier<D: Dom>(dom: &D, n: &D::Node, tag: &str) -> bool {
    if is_chrome_container(tag) || tag == "iframe" {
        return true;
    }
    let mut attrs: Vec<(String, String)> = Vec::new();
    dom.attrs(n, &mut attrs);
    for (k, v) in &attrs {
        let kl = k.to_ascii_lowercase();
        if kl == "data-ad" || kl == "data-ad-slot" {
            return true;
        }
        if kl == "class" || kl == "id" {
            for tok in v.split(|c: char| !c.is_ascii_alphanumeric()).filter(|t| !t.is_empty()) {
                let tl = tok.to_ascii_lowercase();
                if matches!(tl.as_str(), "ad" | "ads" | "advert" | "advertisement" | "banner" | "promo" | "sponsor" | "sponsored") {
                    return true;
                }
            }
        }
    }
    false
}

/// Structurally discover the dominant repeating group of peer sibling cards below `roots` (§5.4).
pub fn discover_repeated<D: Dom>(
    dom: &D,
    roots: &[D::Node],
    all_sel: &D::Sel,
    min_items: usize,
    min_similarity: f64,
) -> Vec<D::Node> {
    let mut containers: Vec<D::Node> = Vec::new();
    let mut seen: HashSet<usize> = HashSet::new();
    for r in roots {
        if seen.insert(dom.node_key(r)) {
            containers.push(r.clone());
        }
        let mut desc: Vec<D::Node> = Vec::new();
        dom.select(r, all_sel, false, &mut desc);
        for d in desc {
            if seen.insert(dom.node_key(&d)) {
                containers.push(d);
            }
        }
    }

    let mut best_score = 0.0f64;
    let mut best_group: Vec<D::Node> = Vec::new();
    let mut children: Vec<D::Node> = Vec::new();
    let mut grand: Vec<D::Node> = Vec::new();

    for container in &containers {
        let ctag = tag_of(dom, container);
        let mut inside_chrome = false;
        if is_chrome_container(&ctag) {
            inside_chrome = true;
        } else {
            let mut p = dom.parent(container);
            let mut hops = 0usize;
            while let Some(up) = p {
                if is_chrome_container(&tag_of(dom, &up)) {
                    inside_chrome = true;
                    break;
                }
                if hops >= 8 {
                    break;
                }
                p = dom.parent(&up);
                hops += 1;
            }
        }
        if inside_chrome {
            continue;
        }

        children.clear();
        dom.children(container, &mut children);
        if children.len() < min_items {
            continue;
        }

        let mut by_tag: BTreeMap<String, Vec<D::Node>> = BTreeMap::new();
        for ch in &children {
            let t = tag_of(dom, ch);
            if t.is_empty() || is_ad_outlier(dom, ch, &t) {
                continue;
            }
            by_tag.entry(t).or_default().push(ch.clone());
        }

        for (_tag, group) in by_tag {
            if group.len() < min_items {
                continue;
            }
            let capped_len = group.len().min(64);
            let fps: Vec<Fingerprint> = group.iter().map(|n| fingerprint(dom, n, false)).collect();
            let mut medoid_idx = 0usize;
            let mut medoid_sum = -1.0f64;
            for i in 0..capped_len {
                let mut sum = 0.0f64;
                for j in 0..capped_len {
                    sum += light_similarity(&fps[i], &fps[j]);
                }
                if sum > medoid_sum {
                    medoid_sum = sum;
                    medoid_idx = i;
                }
            }
            let medoid_fp = &fps[medoid_idx];
            let mut kept: Vec<D::Node> = Vec::new();
            for (node, fp) in group.into_iter().zip(fps.iter()) {
                if light_similarity(medoid_fp, fp) < min_similarity {
                    continue;
                }
                grand.clear();
                dom.children(&node, &mut grand);
                if grand.is_empty() && dom.text(&node).trim().is_empty() {
                    continue;
                }
                kept.push(node);
            }
            if kept.len() < min_items {
                continue;
            }
            let has_digits = kept
                .iter()
                .take(4)
                .any(|n| dom.text(n).chars().any(|c| c.is_ascii_digit()));
            let child_complexity = (medoid_fp.children.len().min(6) as f64) * 0.6;
            let nav_penalty = if matches!(ctag.as_str(), "ul" | "ol")
                && medoid_fp.children.len() <= 1
                && !has_digits
            {
                0.35
            } else {
                1.0
            };
            let score = (kept.len() as f64)
                * (1.0 + child_complexity + if has_digits { 0.5 } else { 0.0 })
                * nav_penalty;
            if score > best_score {
                best_score = score;
                best_group = kept;
            }
        }
    }

    best_group
}

// ---------------------------------------------------------------------------------------------
// stores
// ---------------------------------------------------------------------------------------------

#[derive(Serialize, Deserialize)]
struct StoreEnvelope {
    version: u32,
    fingerprints: BTreeMap<String, Fingerprint>,
}

/// Where fingerprints live between runs.
pub trait Store: Send + Sync {
    fn contains(&self, key: &str) -> bool;
    fn get(&self, key: &str) -> Option<Fingerprint>;
    fn put(&self, key: &str, fp: &Fingerprint);
    fn keys(&self) -> Vec<String>;
    /// Forget a fingerprint (a repaired selector starts a fresh reference). Stores that cannot may ignore it.
    fn remove(&self, key: &str) {
        let _ = key;
    }

    /// Replace all stored entries (used when rolling back failed post-repair validation).
    fn replace_all(&self, all: BTreeMap<String, Fingerprint>) {
        for k in self.keys() {
            self.remove(&k);
        }
        for (k, fp) in &all {
            self.put(k, fp);
        }
    }

    /// Every fingerprint as a JSON object (`{"key": {...}}`): keep it in a database / Redis / queue message.
    fn export_json(&self) -> String {
        let mut all: BTreeMap<String, Fingerprint> = BTreeMap::new();
        for k in self.keys() {
            if let Some(fp) = self.get(&k) {
                all.insert(k, fp);
            }
        }
        serde_json::to_string(&all).unwrap_or_else(|_| "{}".to_string())
    }

    /// Export all fingerprints wrapped in the versioned store envelope (`{"version": 1, "fingerprints": ...}`).
    fn export_versioned_json(&self) -> String {
        let mut fingerprints: BTreeMap<String, Fingerprint> = BTreeMap::new();
        for k in self.keys() {
            if let Some(fp) = self.get(&k) {
                fingerprints.insert(k, fp);
            }
        }
        serde_json::to_string(&StoreEnvelope { version: STORE_FORMAT_VERSION, fingerprints })
            .unwrap_or_else(|_| r#"{"version":1,"fingerprints":{}}"#.to_string())
    }

    /// Merge fingerprints exported by [`Store::export_json`] or [`Store::export_versioned_json`] into this store
    /// (same keys are overwritten). Returns how many were loaded.
    fn import_json(&self, json: &str) -> crate::error::Result<usize> {
        let all = parse_store_json(json)?;
        let n = all.len();
        for (k, fp) in &all {
            self.put(k, fp);
        }
        Ok(n)
    }
}

pub(crate) fn parse_store_json(json: &str) -> crate::error::Result<BTreeMap<String, Fingerprint>> {
    if json.trim().is_empty() {
        return Ok(BTreeMap::new());
    }
    let val: serde_json::Value = serde_json::from_str(json)
        .map_err(|e| crate::error::Error::Doc(format!("adaptive store JSON: {e}")))?;
    let map: BTreeMap<String, Fingerprint> = match val.as_object() {
        Some(obj) if obj.get("version").and_then(|v| v.as_u64()).is_some() && obj.contains_key("fingerprints") => {
            let ver = obj.get("version").and_then(|v| v.as_u64()).unwrap_or(0);
            if ver == 0 || ver > u64::from(STORE_FORMAT_VERSION) {
                return Err(crate::error::Error::Doc(format!(
                    "adaptive store: unsupported format version {ver} (supported: {STORE_FORMAT_VERSION})"
                )));
            }
            let env: StoreEnvelope = serde_json::from_value(val)
                .map_err(|e| crate::error::Error::Doc(format!("adaptive store envelope: {e}")))?;
            env.fingerprints
        }
        _ => serde_json::from_value(val)
            .map_err(|e| crate::error::Error::Doc(format!("adaptive store JSON: {e}")))?,
    };
    for (k, fp) in &map {
        if fp.version == 0 || fp.version > FINGERPRINT_VERSION {
            return Err(crate::error::Error::Doc(format!(
                "adaptive store key {k:?}: unsupported fingerprint version {} (supported: {FINGERPRINT_VERSION})",
                fp.version
            )));
        }
    }
    Ok(map)
}

/// In-process store (the default: adaptive learns for the lifetime of the plan).
#[derive(Default)]
pub struct MemoryStore {
    map: Mutex<BTreeMap<String, Fingerprint>>,
}

impl MemoryStore {
    /// All fingerprints as JSON (same as [`Store::export_json`]).
    pub fn to_json(&self) -> String {
        self.export_json()
    }

    /// A store filled from JSON made by [`MemoryStore::to_json`] (or an adaptive store file).
    pub fn from_json(json: &str) -> crate::error::Result<MemoryStore> {
        Ok(MemoryStore { map: Mutex::new(parse_store_json(json)?) })
    }
}

impl Store for MemoryStore {
    fn contains(&self, key: &str) -> bool {
        self.map.lock().unwrap_or_else(|e| e.into_inner()).contains_key(key)
    }
    fn get(&self, key: &str) -> Option<Fingerprint> {
        self.map.lock().unwrap_or_else(|e| e.into_inner()).get(key).cloned()
    }
    fn put(&self, key: &str, fp: &Fingerprint) {
        self.map.lock().unwrap_or_else(|e| e.into_inner()).insert(key.to_string(), fp.clone());
    }
    fn keys(&self) -> Vec<String> {
        self.map.lock().unwrap_or_else(|e| e.into_inner()).keys().cloned().collect()
    }
    fn remove(&self, key: &str) {
        self.map.lock().unwrap_or_else(|e| e.into_inner()).remove(key);
    }
    fn replace_all(&self, all: BTreeMap<String, Fingerprint>) {
        *self.map.lock().unwrap_or_else(|e| e.into_inner()) = all;
    }
}

static TMP_SEQ: AtomicU64 = AtomicU64::new(1);

struct LockGuard(Option<PathBuf>);

impl Drop for LockGuard {
    fn drop(&mut self) {
        if let Some(p) = self.0.take() {
            let _ = std::fs::remove_file(p);
        }
    }
}

fn lock_path_for(path: &Path) -> PathBuf {
    let mut os = path.as_os_str().to_os_string();
    os.push(".lock");
    PathBuf::from(os)
}

fn inproc_mutex_for(path: &Path) -> Arc<Mutex<()>> {
    static LOCKS: OnceLock<Mutex<HashMap<PathBuf, Arc<Mutex<()>>>>> = OnceLock::new();
    let table = LOCKS.get_or_init(|| Mutex::new(HashMap::new()));
    let key = path
        .parent()
        .and_then(|p| std::fs::canonicalize(p).ok())
        .zip(path.file_name())
        .map(|(p, f)| p.join(f))
        .unwrap_or_else(|| path.to_path_buf());
    let mut map = table.lock().unwrap_or_else(|e| e.into_inner());
    Arc::clone(map.entry(key).or_insert_with(|| Arc::new(Mutex::new(()))))
}

fn with_file_lock<R>(path: &Path, f: impl FnOnce() -> R) -> R {
    let mtx = inproc_mutex_for(path);
    let _inproc = mtx.lock().unwrap_or_else(|e| e.into_inner());
    let _fs_guard = acquire_file_lock(path);
    f()
}

fn acquire_file_lock(path: &Path) -> LockGuard {
    let lp = lock_path_for(path);
    if let Some(parent) = lp.parent() {
        if !parent.as_os_str().is_empty() {
            let _ = std::fs::create_dir_all(parent);
        }
    }
    for attempt in 0..1000 {
        match std::fs::OpenOptions::new().write(true).create_new(true).open(&lp) {
            Ok(_) => return LockGuard(Some(lp)),
            Err(e)
                if matches!(
                    e.kind(),
                    std::io::ErrorKind::AlreadyExists | std::io::ErrorKind::PermissionDenied
                ) =>
            {
                if attempt == 200 || attempt == 600 {
                    if let Ok(meta) = std::fs::metadata(&lp) {
                        if let Ok(mod_t) = meta.modified() {
                            if mod_t.elapsed().unwrap_or_default() > Duration::from_secs(10) {
                                let _ = std::fs::remove_file(&lp);
                            }
                        }
                    }
                }
                std::thread::sleep(Duration::from_millis(2));
            }
            Err(_) => return LockGuard(None),
        }
    }
    LockGuard(None)
}

/// JSON file store: survives restarts; written atomically (lockfile + unique temp file + rename) with merge-on-write.
pub struct FileStore {
    path: PathBuf,
    map: Mutex<BTreeMap<String, Fingerprint>>,
}

impl FileStore {
    pub fn open(path: impl Into<PathBuf>) -> crate::error::Result<FileStore> {
        let path = path.into();
        let map = with_file_lock(&path, || Self::read_disk(&path))?;
        Ok(FileStore { path, map: Mutex::new(map) })
    }

    fn read_disk(path: &Path) -> crate::error::Result<BTreeMap<String, Fingerprint>> {
        if !path.exists() {
            return Ok(BTreeMap::new());
        }
        let mut last_err = None;
        for _ in 0..5 {
            match std::fs::read_to_string(path) {
                Ok(text) => match parse_store_json(&text) {
                    Ok(m) => return Ok(m),
                    Err(e) => {
                        last_err = Some(e);
                        std::thread::sleep(Duration::from_millis(2));
                    }
                },
                Err(e) => {
                    last_err = Some(crate::error::Error::Doc(format!("adaptive store {}: {e}", path.display())));
                    std::thread::sleep(Duration::from_millis(2));
                }
            }
        }
        Err(last_err.unwrap_or_else(|| crate::error::Error::Doc(format!("adaptive store {}: unreadable", path.display()))))
    }

    fn flush(&self, map: &BTreeMap<String, Fingerprint>) {
        #[derive(Serialize)]
        struct RefEnvelope<'a> {
            version: u32,
            fingerprints: &'a BTreeMap<String, Fingerprint>,
        }
        let env = RefEnvelope { version: STORE_FORMAT_VERSION, fingerprints: map };
        if let Ok(text) = serde_json::to_string_pretty(&env) {
            let seq = TMP_SEQ.fetch_add(1, Ordering::Relaxed);
            let mut os = self.path.as_os_str().to_os_string();
            os.push(format!(".{}.{}.tmp", std::process::id(), seq));
            let tmp = PathBuf::from(os);
            if std::fs::write(&tmp, &text).is_ok() {
                let mut renamed = false;
                for _ in 0..16 {
                    if std::fs::rename(&tmp, &self.path).is_ok() {
                        renamed = true;
                        break;
                    }
                    std::thread::sleep(Duration::from_millis(2));
                }
                if !renamed {
                    let _ = std::fs::copy(&tmp, &self.path);
                    let _ = std::fs::remove_file(&tmp);
                }
            }
        }
    }
}

impl Store for FileStore {
    fn contains(&self, key: &str) -> bool {
        let mut m = self.map.lock().unwrap_or_else(|e| e.into_inner());
        if m.contains_key(key) {
            return true;
        }
        if let Ok(disk) = Self::read_disk(&self.path) {
            for (k, v) in disk {
                m.entry(k).or_insert(v);
            }
        }
        m.contains_key(key)
    }
    fn get(&self, key: &str) -> Option<Fingerprint> {
        let mut m = self.map.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(v) = m.get(key) {
            return Some(v.clone());
        }
        if let Ok(disk) = Self::read_disk(&self.path) {
            for (k, v) in disk {
                m.entry(k).or_insert(v);
            }
        }
        m.get(key).cloned()
    }
    fn put(&self, key: &str, fp: &Fingerprint) {
        with_file_lock(&self.path, || {
            let mut m = self.map.lock().unwrap_or_else(|e| e.into_inner());
            if let Ok(disk) = Self::read_disk(&self.path) {
                for (k, v) in disk {
                    m.entry(k).or_insert(v);
                }
            }
            m.insert(key.to_string(), fp.clone());
            self.flush(&m);
        });
    }
    fn keys(&self) -> Vec<String> {
        let mut m = self.map.lock().unwrap_or_else(|e| e.into_inner());
        if let Ok(disk) = Self::read_disk(&self.path) {
            for (k, v) in disk {
                m.entry(k).or_insert(v);
            }
        }
        m.keys().cloned().collect()
    }
    fn remove(&self, key: &str) {
        with_file_lock(&self.path, || {
            let mut m = self.map.lock().unwrap_or_else(|e| e.into_inner());
            if let Ok(disk) = Self::read_disk(&self.path) {
                for (k, v) in disk {
                    m.entry(k).or_insert(v);
                }
            }
            if m.remove(key).is_some() {
                self.flush(&m);
            }
        });
    }
    fn replace_all(&self, all: BTreeMap<String, Fingerprint>) {
        with_file_lock(&self.path, || {
            let mut m = self.map.lock().unwrap_or_else(|e| e.into_inner());
            *m = all;
            self.flush(&m);
        });
    }
}

pub(crate) fn default_store() -> Arc<dyn Store> {
    Arc::new(MemoryStore::default())
}

/// Coordinates cross-document phase rotation and temporary degradation escalation for `mode="sampled"` selectors.
#[derive(Debug, Default)]
pub struct SampleTracker {
    doc_seq: AtomicU64,
    phases: Mutex<BTreeMap<String, u64>>,
    escalated_count: AtomicU64,
    escalated: Mutex<BTreeMap<String, u32>>,
}

#[derive(Serialize, Deserialize)]
struct SampleTrackerState {
    doc_seq: u64,
    #[serde(default)]
    phases: BTreeMap<String, u64>,
    escalated: BTreeMap<String, u32>,
}

impl SampleTracker {
    /// Reserve the starting card phase for one document pass.
    pub fn next_doc_phase(&self) -> u64 {
        self.doc_seq.fetch_add(1, Ordering::Relaxed)
    }

    /// Advance only selectors actually used by this document. A follow or
    /// pagination step without this key must not shift its sampling schedule.
    pub(crate) fn next_key_phase(&self, key: &str) -> u64 {
        let mut phases = self.phases.lock().unwrap_or_else(|e| e.into_inner());
        let next = phases.entry(key.to_owned()).or_default();
        let phase = *next;
        *next = phase.wrapping_add(1);
        phase
    }

    /// Return whether `key` is temporarily escalated to `verify` after degradation.
    pub fn is_escalated(&self, key: &str) -> bool {
        if self.escalated_count.load(Ordering::Relaxed) == 0 {
            return false;
        }
        self.escalated
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .get(key)
            .copied()
            .unwrap_or(0)
            > 0
    }

    /// Escalate `key` so subsequent documents run full verification for at least `budget` clean documents.
    pub fn escalate(&self, key: &str, budget: u32) {
        let mut map = self.escalated.lock().unwrap_or_else(|e| e.into_inner());
        let entry = map.entry(key.to_string()).or_insert(0);
        *entry = (*entry).max(budget);
        self.escalated_count.store(map.len() as u64, Ordering::Relaxed);
    }

    /// Record a clean verified document for `key`, decaying any remaining escalation budget.
    pub fn note_clean(&self, key: &str) {
        if self.escalated_count.load(Ordering::Relaxed) == 0 {
            return;
        }
        let mut map = self.escalated.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(left) = map.get_mut(key) {
            if *left <= 1 {
                map.remove(key);
            } else {
                *left -= 1;
            }
            self.escalated_count.store(map.len() as u64, Ordering::Relaxed);
        }
    }

    /// Serialize phase and escalation state so isolated `Plan` copies preserve sampling continuity.
    pub fn export_json(&self) -> String {
        let map = self.escalated.lock().unwrap_or_else(|e| e.into_inner());
        let state = SampleTrackerState {
            doc_seq: self.doc_seq.load(Ordering::Relaxed),
            phases: self.phases.lock().unwrap_or_else(|e| e.into_inner()).clone(),
            escalated: map.clone(),
        };
        serde_json::to_string(&state).unwrap_or_else(|_| r#"{"doc_seq":0,"escalated":{}}"#.to_string())
    }

    /// Restore phase and escalation state exported by [`SampleTracker::export_json`].
    pub fn import_json(&self, s: &str) -> std::result::Result<(), String> {
        if s.trim().is_empty() {
            return Ok(());
        }
        let state: SampleTrackerState =
            serde_json::from_str(s).map_err(|e| format!("invalid sample tracker state: {e}"))?;
        let mut map = self.escalated.lock().unwrap_or_else(|e| e.into_inner());
        self.doc_seq.store(state.doc_seq, Ordering::Relaxed);
        *self.phases.lock().unwrap_or_else(|e| e.into_inner()) = state.phases;
        *map = state.escalated;
        self.escalated_count.store(map.len() as u64, Ordering::Relaxed);
        Ok(())
    }
}
