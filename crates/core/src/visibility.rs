//! Static and browser-assisted DOM visibility assessment (`visibility`, `visible`).
//!
//! Static evaluation checks self-contained HTML attributes (`hidden`, `disabled`, `inert`), inline `style="..."`,
//! and matching `<style>` rules (`display`, `visibility`, `opacity`) across ancestors, and explicitly reports
//! `"unknown"` whenever external stylesheets, `@media` queries, or executable `<script>` elements prevent a sound
//! static verdict.
use crate::dom::Dom;
use crate::value::Value;
use indexmap::IndexMap;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum DeclVal<T> {
    Val(T, bool),
}

#[derive(Debug, Clone, Default)]
struct StyleDecls {
    display_none: Option<DeclVal<bool>>,
    vis_state: Option<DeclVal<u8>>, // 0 = visible, 1 = hidden, 2 = collapse
    pointer_none: Option<DeclVal<bool>>,
    opacity_zero: Option<DeclVal<bool>>,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord)]
struct Specificity {
    ids: u16,
    attrs_classes_pseudos: u16,
    tags: u16,
}

pub(crate) struct CssRule<S> {
    sel: S,
    spec: Specificity,
    order: usize,
    decls: StyleDecls,
}

fn has_visibility_decls(decls: &StyleDecls) -> bool {
    decls.display_none.is_some()
        || decls.vis_state.is_some()
        || decls.opacity_zero.is_some()
        || decls.pointer_none.is_some()
}

/// Per-document compiled `<style>`, `<link rel="stylesheet">`, and executable `<script>` signals.
pub(crate) struct StaticStyleContext<S> {
    rules: Vec<CssRule<S>>,
    conditional_rules: Vec<CssRule<S>>,
    pub has_external_css: bool,
    unresolved_css: bool,
    unresolved_media: bool,
    pub has_executable_js: bool,
}

impl<S> StaticStyleContext<S> {
    pub(crate) fn build<D: Dom<Sel = S>>(
        dom: &D,
        style_sel: &S,
        link_sel: &S,
        script_sel: &S,
    ) -> Self {
        let root = dom.root();

        let mut links = Vec::new();
        dom.select(&root, link_sel, false, &mut links);
        let has_external_css = links.iter().any(|el| {
            dom.attr(el, "rel")
                .map_or(false, |r| r.split_whitespace().any(|t| t.eq_ignore_ascii_case("stylesheet")))
        });

        let mut scripts = Vec::new();
        dom.select(&root, script_sel, false, &mut scripts);
        let has_executable_js = scripts.iter().any(|el| {
            match dom.attr(el, "type") {
                None => true,
                Some(t) => {
                    let tl = t.trim().to_ascii_lowercase();
                    tl.is_empty()
                        || tl == "module"
                        || tl == "text/javascript"
                        || tl == "application/javascript"
                }
            }
        });

        let mut styles = Vec::new();
        dom.select(&root, style_sel, false, &mut styles);
        let mut rules = Vec::new();
        let mut conditional_rules = Vec::new();
        let mut unresolved_media = false;
        let mut unresolved_css = false;
        let mut order = 0usize;
        for st in &styles {
            let in_conditional = dom.attr(st, "media").map_or(false, |media| {
                let ml = media.trim().to_ascii_lowercase();
                !ml.is_empty() && ml != "all"
            });
            let css_text = dom.text(st);
            parse_stylesheet::<D>(
                &css_text,
                &mut rules,
                &mut conditional_rules,
                in_conditional,
                &mut unresolved_media,
                &mut unresolved_css,
                &mut order,
            );
        }

        StaticStyleContext {
            rules,
            conditional_rules,
            has_external_css,
            unresolved_css,
            unresolved_media,
            has_executable_js,
        }
    }
}

fn strip_css_comments(s: &str) -> String {
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0usize;
    let mut in_str: Option<u8> = None;
    while i < b.len() {
        let c = b[i];
        if let Some(q) = in_str {
            out.push(c);
            if c == b'\\' {
                if let Some(&nxt) = b.get(i + 1) {
                    out.push(nxt);
                }
                i += 2;
                continue;
            }
            if c == q {
                in_str = None;
            }
            i += 1;
            continue;
        }
        if c == b'"' || c == b'\'' {
            in_str = Some(c);
            out.push(c);
            i += 1;
        } else if c == b'/' && b.get(i + 1) == Some(&b'*') {
            i += 2;
            while i + 1 < b.len() && !(b[i] == b'*' && b[i + 1] == b'/') {
                i += 1;
            }
            i = (i + 2).min(b.len());
        } else {
            out.push(c);
            i += 1;
        }
    }
    String::from_utf8(out).unwrap_or_default()
}

fn split_selector_list(s: &str) -> Vec<String> {
    let b = s.as_bytes();
    let mut out = Vec::new();
    let mut start = 0usize;
    let mut i = 0usize;
    let mut paren = 0i32;
    let mut bracket = 0i32;
    let mut in_str: Option<u8> = None;
    while i < b.len() {
        let c = b[i];
        if let Some(q) = in_str {
            if c == b'\\' {
                i += 2;
                continue;
            }
            if c == q {
                in_str = None;
            }
        } else {
            match c {
                b'\'' | b'"' => in_str = Some(c),
                b'(' => paren += 1,
                b')' => paren -= 1,
                b'[' => bracket += 1,
                b']' => bracket -= 1,
                b',' if paren == 0 && bracket == 0 => {
                    let seg = s[start..i].trim();
                    if !seg.is_empty() {
                        out.push(seg.to_string());
                    }
                    start = i + 1;
                }
                _ => {}
            }
        }
        i += 1;
    }
    let tail = s[start..].trim();
    if !tail.is_empty() {
        out.push(tail.to_string());
    }
    out
}

fn compute_specificity(sel: &str) -> Specificity {
    let mut spec = Specificity::default();
    let b = sel.as_bytes();
    let mut i = 0usize;
    let mut in_str: Option<u8> = None;
    while i < b.len() {
        let c = b[i];
        if let Some(q) = in_str {
            if c == b'\\' {
                i += 2;
                continue;
            }
            if c == q {
                in_str = None;
            }
            i += 1;
            continue;
        }
        match c {
            b'"' | b'\'' => {
                in_str = Some(c);
                i += 1;
            }
            b'#' => {
                spec.ids = spec.ids.saturating_add(1);
                i += 1;
                while i < b.len() && (b[i].is_ascii_alphanumeric() || b[i] == b'-' || b[i] == b'_') {
                    i += 1;
                }
            }
            b'.' => {
                spec.attrs_classes_pseudos = spec.attrs_classes_pseudos.saturating_add(1);
                i += 1;
                while i < b.len() && (b[i].is_ascii_alphanumeric() || b[i] == b'-' || b[i] == b'_') {
                    i += 1;
                }
            }
            b'[' => {
                spec.attrs_classes_pseudos = spec.attrs_classes_pseudos.saturating_add(1);
                i += 1;
                while i < b.len() && b[i] != b']' {
                    i += 1;
                }
                if i < b.len() {
                    i += 1;
                }
            }
            b':' => {
                let is_double = b.get(i + 1) == Some(&b':');
                if is_double {
                    spec.tags = spec.tags.saturating_add(1);
                    i += 2;
                } else {
                    spec.attrs_classes_pseudos = spec.attrs_classes_pseudos.saturating_add(1);
                    i += 1;
                }
                while i < b.len() && (b[i].is_ascii_alphanumeric() || b[i] == b'-' || b[i] == b'_') {
                    i += 1;
                }
            }
            c if c.is_ascii_alphabetic() => {
                spec.tags = spec.tags.saturating_add(1);
                while i < b.len() && (b[i].is_ascii_alphanumeric() || b[i] == b'-' || b[i] == b'_') {
                    i += 1;
                }
            }
            _ => i += 1,
        }
    }
    spec
}

fn split_css_decls(body: &str) -> Vec<&str> {
    let b = body.as_bytes();
    let mut out = Vec::new();
    let mut start = 0usize;
    let mut i = 0usize;
    let mut paren = 0i32;
    let mut in_str: Option<u8> = None;
    while i < b.len() {
        let c = b[i];
        if let Some(q) = in_str {
            if c == b'\\' {
                i += 2;
                continue;
            }
            if c == q {
                in_str = None;
            }
        } else {
            match c {
                b'\'' | b'"' => in_str = Some(c),
                b'(' => paren += 1,
                b')' => paren = (paren - 1).max(0),
                b';' if paren == 0 => {
                    out.push(&body[start..i]);
                    start = i + 1;
                }
                _ => {}
            }
        }
        i += 1;
    }
    if start < body.len() {
        out.push(&body[start..]);
    }
    out
}

fn find_top_level_colon(decl: &str) -> Option<usize> {
    let b = decl.as_bytes();
    let mut i = 0usize;
    let mut paren = 0i32;
    let mut in_str: Option<u8> = None;
    while i < b.len() {
        let c = b[i];
        if let Some(q) = in_str {
            if c == b'\\' {
                i += 2;
                continue;
            }
            if c == q {
                in_str = None;
            }
        } else {
            match c {
                b'\'' | b'"' => in_str = Some(c),
                b'(' => paren += 1,
                b')' => paren = (paren - 1).max(0),
                b':' if paren == 0 => return Some(i),
                _ => {}
            }
        }
        i += 1;
    }
    None
}

fn parse_css_decl_entries(body: &str) -> Vec<(String, String, bool)> {
    let stripped;
    let effective = if body.contains("/*") {
        stripped = strip_css_comments(body);
        stripped.as_str()
    } else {
        body
    };
    let mut out = Vec::new();
    for raw in split_css_decls(effective) {
        let Some(colon) = find_top_level_colon(raw) else {
            continue;
        };
        let k = raw[..colon].trim();
        if k.is_empty() {
            continue;
        }
        let mut val_s = raw[colon + 1..].trim();
        let mut important = false;
        if val_s.len() >= 10 && val_s[val_s.len() - 9..].eq_ignore_ascii_case("important") {
            let before = val_s[..val_s.len() - 9].trim_end();
            if let Some(stripped_bang) = before.strip_suffix('!') {
                important = true;
                val_s = stripped_bang.trim();
            }
        }
        if val_s.is_empty() {
            continue;
        }
        out.push((k.to_string(), val_s.to_string(), important));
    }
    out
}

pub(crate) fn normalize_css_prop_name(raw: &str) -> String {
    let t = raw.trim();
    if t.starts_with("--") {
        t.to_string()
    } else {
        t.to_ascii_lowercase()
    }
}

fn parse_decls(body: &str) -> StyleDecls {
    let mut decls = StyleDecls::default();
    for (k_raw, val_s, important) in parse_css_decl_entries(body) {
        let prop = k_raw.to_ascii_lowercase();
        let vl = val_s.to_ascii_lowercase();
        match prop.as_str() {
            "display" => {
                let next = DeclVal::Val(vl == "none", important);
                if should_replace(decls.display_none, important) {
                    decls.display_none = Some(next);
                }
            }
            "visibility" => {
                let st = match vl.as_str() {
                    "visible" => Some(0),
                    "hidden" => Some(1),
                    "collapse" => Some(2),
                    _ => None,
                };
                if let Some(code) = st {
                    if should_replace(decls.vis_state, important) {
                        decls.vis_state = Some(DeclVal::Val(code, important));
                    }
                }
            }
            "pointer-events" if matches!(vl.as_str(), "none" | "auto" | "initial") => {
                if should_replace(decls.pointer_none, important) {
                    decls.pointer_none = Some(DeclVal::Val(vl == "none", important));
                }
            }
            "opacity" => {
                if let Ok(op) = vl.parse::<f64>() {
                    if should_replace(decls.opacity_zero, important) {
                        decls.opacity_zero = Some(DeclVal::Val(op <= 0.0, important));
                    }
                }
            }
            _ => {}
        }
    }
    decls
}

fn should_replace<T>(existing: Option<DeclVal<T>>, new_important: bool) -> bool {
    match existing {
        None => true,
        Some(DeclVal::Val(_, prev_imp)) => !prev_imp || new_important,
    }
}

fn should_replace_imp(prev_imp: Option<bool>, new_important: bool) -> bool {
    match prev_imp {
        None => true,
        Some(p) => !p || new_important,
    }
}

struct CssPropRule<S> {
    sel: S,
    spec: Specificity,
    order: usize,
    props: IndexMap<String, DeclVal<String>>,
}

/// Per-document compiled `<style>` declarations for `T.style()`, built lazily on first `style` call.
pub(crate) struct StylePropContext<S> {
    rules: Vec<CssPropRule<S>>,
}

fn parse_prop_map(body: &str) -> IndexMap<String, DeclVal<String>> {
    let mut map: IndexMap<String, DeclVal<String>> = IndexMap::new();
    for (k_raw, val_s, important) in parse_css_decl_entries(body) {
        let key = normalize_css_prop_name(&k_raw);
        let prev = map.get(&key).map(|DeclVal::Val(_, imp)| *imp);
        if should_replace_imp(prev, important) {
            map.insert(key, DeclVal::Val(val_s, important));
        }
    }
    map
}

impl<S> StylePropContext<S> {
    pub(crate) fn build<D: Dom<Sel = S>>(dom: &D, style_sel: &S) -> Self {
        let root = dom.root();
        let mut styles = Vec::new();
        dom.select(&root, style_sel, false, &mut styles);
        let mut rules = Vec::new();
        let mut order = 0usize;
        for st in &styles {
            if let Some(media) = dom.attr(st, "media") {
                let ml = media.trim().to_ascii_lowercase();
                if !ml.is_empty() && ml != "all" {
                    continue;
                }
            }
            let css_text = dom.text(st);
            let cleaned = strip_css_comments(&css_text);
            let b = cleaned.as_bytes();
            let mut i = 0usize;
            while i < b.len() {
                while i < b.len() && b[i].is_ascii_whitespace() {
                    i += 1;
                }
                if i >= b.len() {
                    break;
                }
                let header_start = i;
                while i < b.len() && b[i] != b'{' && b[i] != b';' {
                    i += 1;
                }
                if i >= b.len() {
                    break;
                }
                if b[i] == b';' {
                    i += 1;
                    continue;
                }
                let header = cleaned[header_start..i].trim();
                let Some(close) = find_matching_brace(b, i) else {
                    break;
                };
                let body = &cleaned[i + 1..close];
                i = close + 1;
                if header.starts_with('@') {
                    continue;
                }
                let props = parse_prop_map(body);
                if props.is_empty() {
                    continue;
                }
                for sel_str in split_selector_list(header) {
                    if let Ok(sel) = D::compile_css(&sel_str) {
                        let spec = compute_specificity(&sel_str);
                        rules.push(CssPropRule {
                            sel,
                            spec,
                            order,
                            props: props.clone(),
                        });
                        order += 1;
                    }
                }
            }
        }
        StylePropContext { rules }
    }
}

pub(crate) fn eval_style<D: Dom>(
    dom: &D,
    node: &D::Node,
    ctx: &StylePropContext<D::Sel>,
    prop_name: Option<&str>,
) -> Value {
    let mut matched: Vec<&CssPropRule<D::Sel>> = ctx
        .rules
        .iter()
        .filter(|r| dom.matches_sel(node, &r.sel))
        .collect();
    matched.sort_by_key(|r| (r.spec, r.order));
    let inline = dom.attr(node, "style").map(|s| parse_prop_map(&s));

    if let Some(want_raw) = prop_name {
        let want = normalize_css_prop_name(want_raw);
        let mut best: Option<(&str, bool)> = None;
        for props in matched.iter().map(|r| &r.props).chain(inline.iter()) {
            if let Some(DeclVal::Val(val, imp)) = props.get(&want) {
                if should_replace_imp(best.map(|(_, p)| p), *imp) {
                    best = Some((val.as_str(), *imp));
                }
            }
        }
        return best
            .map(|(v, _)| Value::Str(v.to_string()))
            .unwrap_or(Value::Null);
    }

    let mut out: IndexMap<String, (String, bool)> = IndexMap::new();
    for props in matched.iter().map(|r| &r.props).chain(inline.iter()) {
        for (k, DeclVal::Val(v, imp)) in props {
            let prev = out.get(k).map(|(_, p)| *p);
            if should_replace_imp(prev, *imp) {
                out.insert(k.clone(), (v.clone(), *imp));
            }
        }
    }
    Value::Map(out.into_iter().map(|(k, (v, _))| (k, Value::Str(v))).collect())
}

fn find_matching_brace(b: &[u8], open_pos: usize) -> Option<usize> {
    let mut depth = 0i32;
    let mut i = open_pos;
    let mut in_str: Option<u8> = None;
    while i < b.len() {
        let c = b[i];
        if let Some(q) = in_str {
            if c == b'\\' {
                i += 2;
                continue;
            }
            if c == q {
                in_str = None;
            }
        } else {
            match c {
                b'\'' | b'"' => in_str = Some(c),
                b'{' => depth += 1,
                b'}' => {
                    depth -= 1;
                    if depth == 0 {
                        return Some(i);
                    }
                }
                _ => {}
            }
        }
        i += 1;
    }
    None
}

fn parse_stylesheet<D: Dom>(
    css: &str,
    rules: &mut Vec<CssRule<D::Sel>>,
    conditional_rules: &mut Vec<CssRule<D::Sel>>,
    in_conditional: bool,
    unresolved_media: &mut bool,
    unresolved_css: &mut bool,
    order: &mut usize,
) {
    let cleaned = strip_css_comments(css);
    let b = cleaned.as_bytes();
    let mut i = 0usize;
    while i < b.len() {
        while i < b.len() && b[i].is_ascii_whitespace() {
            i += 1;
        }
        if i >= b.len() {
            break;
        }
        let header_start = i;
        while i < b.len() && b[i] != b'{' && b[i] != b';' {
            i += 1;
        }
        if i >= b.len() {
            break;
        }
        if b[i] == b';' {
            if cleaned[header_start..i].to_ascii_lowercase().starts_with("@import") {
                *unresolved_css = true;
            }
            i += 1;
            continue;
        }
        let header = cleaned[header_start..i].trim();
        let Some(close) = find_matching_brace(b, i) else {
            break;
        };
        let body = &cleaned[i + 1..close];
        i = close + 1;

        if header.starts_with('@') {
            let name = header.split(|c: char| c.is_whitespace() || c == '(').next().unwrap_or_default();
            if name.eq_ignore_ascii_case("@media") {
                parse_stylesheet::<D>(
                    body,
                    rules,
                    conditional_rules,
                    true,
                    unresolved_media,
                    unresolved_css,
                    order,
                );
            } else if name.eq_ignore_ascii_case("@font-face")
                || name.eq_ignore_ascii_case("@page")
                || name.eq_ignore_ascii_case("@counter-style")
                || name.eq_ignore_ascii_case("@property")
                || name.eq_ignore_ascii_case("@view-transition")
            {
                continue;
            } else if name.eq_ignore_ascii_case("@keyframes")
                || name.eq_ignore_ascii_case("@-webkit-keyframes")
                || name.eq_ignore_ascii_case("@-moz-keyframes")
            {
                let kb = body.as_bytes();
                let mut ki = 0usize;
                while ki < kb.len() {
                    while ki < kb.len() && kb[ki] != b'{' {
                        ki += 1;
                    }
                    if ki >= kb.len() {
                        break;
                    }
                    let Some(kclose) = find_matching_brace(kb, ki) else {
                        *unresolved_css = true;
                        break;
                    };
                    let decls = parse_decls(&body[ki + 1..kclose]);
                    if has_visibility_decls(&decls) {
                        *unresolved_css = true;
                        break;
                    }
                    ki = kclose + 1;
                }
            } else if name.eq_ignore_ascii_case("@layer")
                || name.eq_ignore_ascii_case("@supports")
                || name.eq_ignore_ascii_case("@container")
            {
                let mut nested_rules = Vec::new();
                let mut nested_cond = Vec::new();
                let mut nested_media = false;
                let mut nested_unres = false;
                parse_stylesheet::<D>(
                    body,
                    &mut nested_rules,
                    &mut nested_cond,
                    in_conditional,
                    &mut nested_media,
                    &mut nested_unres,
                    order,
                );
                if !nested_rules.is_empty() || !nested_cond.is_empty() || nested_media || nested_unres {
                    *unresolved_css = true;
                }
            } else {
                *unresolved_css = true;
            }
            continue;
        }
        let decls = parse_decls(body);
        if !has_visibility_decls(&decls) {
            continue;
        }
        for sel_str in split_selector_list(header) {
            if let Ok(sel) = D::compile_css(&sel_str) {
                let spec = compute_specificity(&sel_str);
                let target = if in_conditional { &mut *conditional_rules } else { &mut *rules };
                target.push(CssRule {
                    sel,
                    spec,
                    order: *order,
                    decls: decls.clone(),
                });
                *order += 1;
            } else if in_conditional {
                *unresolved_media = true;
            } else {
                *unresolved_css = true;
            }
        }
    }
}

/// Canonical zero-based per-tag path: `"html[0]/body[0]/section[0]/button[0]"`.
pub(crate) fn node_dom_path<D: Dom>(dom: &D, node: &D::Node) -> String {
    let mut chain: Vec<String> = Vec::new();
    let mut cur = Some(node.clone());
    let root_node = dom.root();
    let root_key = dom.node_key(&root_node);
    while let Some(n) = cur {
        let tag = dom.name(&n).as_deref().unwrap_or("el").to_ascii_lowercase();
        let idx = match dom.parent(&n) {
            Some(p) => {
                let my_key = dom.node_key(&n);
                let mut sibs = Vec::new();
                dom.children(&p, &mut sibs);
                let mut cnt = 0usize;
                for sib in &sibs {
                    if dom.node_key(sib) == my_key {
                        break;
                    }
                    if dom
                        .name(sib)
                        .as_deref()
                        .map_or(false, |sn| sn.eq_ignore_ascii_case(&tag))
                    {
                        cnt += 1;
                    }
                }
                cnt
            }
            None if dom.node_key(&n) != root_key => {
                let my_key = dom.node_key(&n);
                let mut sibs = Vec::new();
                dom.children(&root_node, &mut sibs);
                let mut cnt = 0usize;
                for sib in &sibs {
                    if dom.node_key(sib) == my_key {
                        break;
                    }
                    if dom
                        .name(sib)
                        .as_deref()
                        .map_or(false, |sn| sn.eq_ignore_ascii_case(&tag))
                    {
                        cnt += 1;
                    }
                }
                cnt
            }
            None => 0,
        };
        chain.push(format!("{tag}[{idx}]"));
        cur = dom.parent(&n);
    }
    chain.reverse();
    chain.join("/")
}

fn eval_element_style<D: Dom>(dom: &D, node: &D::Node, ctx: &StaticStyleContext<D::Sel>) -> StyleDecls {
    let mut eff = StyleDecls::default();
    if dom.attr(node, "hidden").is_some() {
        eff.display_none = Some(DeclVal::Val(true, false));
    }

    let mut matched: Vec<&CssRule<D::Sel>> = ctx
        .rules
        .iter()
        .filter(|r| dom.matches_sel(node, &r.sel))
        .collect();
    matched.sort_by_key(|r| (r.spec, r.order));

    // Apply rules in specificity order, then inline declarations. Importance wins.
    fn merge<T: Copy>(slot: &mut Option<DeclVal<T>>, next: Option<DeclVal<T>>) {
        if let Some(DeclVal::Val(_, important)) = next {
            if should_replace(*slot, important) {
                *slot = next;
            }
        }
    }
    let inline = dom.attr(node, "style").map(|s| parse_decls(&s));
    for decl in matched.iter().map(|rule| &rule.decls).chain(inline.iter()) {
        merge(&mut eff.display_none, decl.display_none);
        merge(&mut eff.vis_state, decl.vis_state);
        merge(&mut eff.opacity_zero, decl.opacity_zero);
        merge(&mut eff.pointer_none, decl.pointer_none);
    }
    eff
}

pub(crate) fn eval_visibility<D: Dom>(
    dom: &D,
    node: &D::Node,
    ctx: &StaticStyleContext<D::Sel>,
    meta: &Value,
    mode: &str,
) -> Value {
    let mut map = IndexMap::new();
    if mode == "browser" {
        let vis_meta = match meta {
            Value::Map(m) => m.get("visibility"),
            _ => None,
        };
        let (viewport, captured_at, nodes_map) = match vis_meta {
            Some(Value::Map(vm)) => (
                vm.get("viewport").cloned().unwrap_or(Value::Null),
                vm.get("captured_at").cloned().unwrap_or(Value::Null),
                vm.get("nodes").and_then(|v| match v {
                    Value::Map(nm) => Some(nm),
                    _ => None,
                }),
            ),
            _ => (Value::Null, Value::Null, None),
        };
        let path = node_dom_path(dom, node);
        let frag_body_path = format!("html[0]/body[0]/{path}");
        let id_key = dom.attr(node, "id").map(|id| format!("#{id}"));
        let vid_key = dom.attr(node, "data-oxide-vid");
        let rec = nodes_map.and_then(|nm| {
            nm.get(&path)
                .or_else(|| nm.get(&frag_body_path))
                .or_else(|| id_key.as_ref().and_then(|k| nm.get(k)))
                .or_else(|| vid_key.as_ref().and_then(|k| nm.get(k)))
        });
        if let Some(Value::Map(rm)) = rec {
            map.insert(
                "state".to_string(),
                rm.get("state").cloned().unwrap_or_else(|| Value::Str("unknown".to_string())),
            );
            map.insert("in_dom".to_string(), Value::Bool(true));
            map.insert("in_layout".to_string(), rm.get("in_layout").cloned().unwrap_or(Value::Null));
            map.insert("interactive".to_string(), rm.get("interactive").cloned().unwrap_or(Value::Null));
            map.insert("in_viewport".to_string(), rm.get("in_viewport").cloned().unwrap_or(Value::Null));
            map.insert("source".to_string(), Value::Str("browser".to_string()));
            map.insert("viewport".to_string(), viewport);
            map.insert("captured_at".to_string(), captured_at);
            map.insert(
                "reasons".to_string(),
                rm.get("reasons").cloned().unwrap_or_else(|| Value::List(Vec::new())),
            );
            return Value::Map(map);
        }
        map.insert("state".to_string(), Value::Str("unknown".to_string()));
        map.insert("in_dom".to_string(), Value::Bool(true));
        map.insert("in_layout".to_string(), Value::Null);
        map.insert("interactive".to_string(), Value::Null);
        map.insert("in_viewport".to_string(), Value::Null);
        map.insert("source".to_string(), Value::Str("browser".to_string()));
        map.insert("viewport".to_string(), viewport);
        map.insert("captured_at".to_string(), captured_at);
        map.insert(
            "reasons".to_string(),
            Value::List(vec![Value::Str("missing_browser_snapshot".to_string())]),
        );
        return Value::Map(map);
    }

    // mode == "static"
    let mut ancestors: Vec<D::Node> = Vec::new();
    let mut cur = Some(node.clone());
    while let Some(n) = cur {
        ancestors.push(n.clone());
        cur = dom.parent(&n);
    }
    ancestors.reverse();

    let media_uncertain = ctx.unresolved_media
        || (!ctx.conditional_rules.is_empty()
            && ancestors.iter().any(|anc| {
                ctx.conditional_rules.iter().any(|r| dom.matches_sel(anc, &r.sel))
            }));

    let mut uncertain: Vec<Value> = Vec::new();
    if ctx.unresolved_css {
        uncertain.push(Value::Str("unresolved_css".into()));
    }
    if ctx.has_external_css {
        uncertain.push(Value::Str("external_stylesheet".to_string()));
    }
    if media_uncertain {
        uncertain.push(Value::Str("media_query_unresolved".to_string()));
    }
    if ctx.has_executable_js {
        uncertain.push(Value::Str("script_may_mutate_styles".to_string()));
    }
    if !uncertain.is_empty() {
        map.insert("state".to_string(), Value::Str("unknown".to_string()));
        map.insert("in_dom".to_string(), Value::Bool(true));
        map.insert("in_layout".to_string(), Value::Null);
        map.insert("interactive".to_string(), Value::Null);
        map.insert("source".to_string(), Value::Str("static".to_string()));
        map.insert("reasons".to_string(), Value::List(uncertain));
        return Value::Map(map);
    }

    let mut display_hidden = false;
    let mut vis_code = 0u8; // 0 visible, 1 hidden, 2 collapse
    let mut opacity_hidden = false;
    let mut pointer_none = false;
    let mut inert_disabled = false;
    let mut reasons: Vec<Value> = Vec::new();

    for anc in &ancestors {
        let st = eval_element_style(dom, anc, ctx);
        if matches!(st.display_none, Some(DeclVal::Val(true, _))) {
            display_hidden = true;
            reasons.push(Value::Str("display_none".to_string()));
        }
        if let Some(DeclVal::Val(code, _)) = st.vis_state {
            vis_code = code;
        }
        if matches!(st.opacity_zero, Some(DeclVal::Val(true, _))) {
            opacity_hidden = true;
            reasons.push(Value::Str("opacity_zero".to_string()));
        }
        if let Some(DeclVal::Val(none, _)) = st.pointer_none {
            pointer_none = none;
        }
        if dom.attr(anc, "inert").is_some() || dom.attr(anc, "disabled").is_some() {
            inert_disabled = true;
        }
    }

    if vis_code == 1 {
        reasons.push(Value::Str("visibility_hidden".to_string()));
    } else if vis_code == 2 {
        reasons.push(Value::Str("visibility_collapse".to_string()));
    }

    let in_layout = !display_hidden && vis_code != 2;
    let is_visible = !display_hidden && vis_code == 0 && !opacity_hidden;
    if pointer_none {
        reasons.push(Value::Str("pointer_events_none".into()));
    }
    let interactive = is_visible && !inert_disabled && !pointer_none;

    map.insert(
        "state".to_string(),
        Value::Str(if is_visible { "visible" } else { "hidden" }.to_string()),
    );
    map.insert("in_dom".to_string(), Value::Bool(true));
    map.insert("in_layout".to_string(), Value::Bool(in_layout));
    map.insert("interactive".to_string(), Value::Bool(interactive));
    map.insert("source".to_string(), Value::Str("static".to_string()));
    map.insert("reasons".to_string(), Value::List(reasons));
    Value::Map(map)
}
