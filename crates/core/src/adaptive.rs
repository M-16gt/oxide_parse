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

fn classes_of(attrs: &[(String, String)]) -> Vec<String> {
    attrs
        .iter()
        .find(|(k, _)| k == "class")
        .map(|(_, v)| v.split_whitespace().map(str::to_string).collect())
        .unwrap_or_default()
}

fn tag_of<D: Dom>(dom: &D, n: &D::Node) -> String {
    dom.name(n).map(|c| c.to_ascii_lowercase()).unwrap_or_default()
}

/// Describe `n`. `with_text = false` skips the (potentially large) text: used for the cheap first pass.
pub fn fingerprint<D: Dom>(dom: &D, n: &D::Node, with_text: bool) -> Fingerprint {
    let mut attrs: Vec<(String, String)> = Vec::new();
    dom.attrs(n, &mut attrs);
    attrs.sort();
    for a in attrs.iter_mut() {
        a.1 = clip(&a.1, 120);
    }

    let text = if with_text { clip(&dom.text(n).split_whitespace().collect::<Vec<_>>().join(" "), 200) } else { String::new() };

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
        ParentFp { tag: tag_of(dom, &p), classes: classes_of(&pa), id }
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
    let inter = a.intersection(b).count() as f64;
    let union = a.union(b).count() as f64;
    inter / union
}

fn lcs(a: &[String], b: &[String]) -> usize {
    let mut dp = vec![vec![0usize; b.len() + 1]; a.len() + 1];
    for i in 1..=a.len() {
        for j in 1..=b.len() {
            dp[i][j] = if a[i - 1] == b[j - 1] { dp[i - 1][j - 1] + 1 } else { dp[i - 1][j].max(dp[i][j - 1]) };
        }
    }
    dp[a.len()][b.len()]
}

const W_TAG: f64 = 0.15;
const W_ATTRS: f64 = 0.25;
const W_TEXT: f64 = 0.20;
const W_PATH: f64 = 0.15;
const W_PARENT: f64 = 0.10;
const W_SIBLINGS: f64 = 0.05;
const W_CHILDREN: f64 = 0.10;

fn attrs_score(a: &Fingerprint, b: &Fingerprint) -> f64 {
    let pa: HashSet<String> = a.attrs.iter().map(|(k, v)| format!("{k}={v}")).collect();
    let pb: HashSet<String> = b.attrs.iter().map(|(k, v)| format!("{k}={v}")).collect();
    let pairs = jaccard(&pa, &pb);
    let ca: HashSet<String> = classes_of(&a.attrs).into_iter().collect();
    let cb: HashSet<String> = classes_of(&b.attrs).into_iter().collect();
    if ca.is_empty() && cb.is_empty() {
        pairs
    } else {
        0.5 * pairs + 0.5 * jaccard(&ca, &cb)
    }
}

fn text_score(a: &Fingerprint, b: &Fingerprint) -> f64 {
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
            let cx: HashSet<&String> = x.classes.iter().collect();
            let cy: HashSet<&String> = y.classes.iter().collect();
            let tag_m = (x.tag == y.tag) as u8 as f64;
            let cls_m = jaccard(&cx, &cy);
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
    let ca: HashSet<&String> = a.children.iter().collect();
    let cb: HashSet<&String> = b.children.iter().collect();
    jaccard(&ca, &cb)
}

/// Everything except the text, rescaled to 0..1 (used to rank many candidates cheaply).
fn light_similarity(a: &Fingerprint, b: &Fingerprint) -> f64 {
    let sum = W_TAG * (a.tag == b.tag) as u8 as f64
        + W_ATTRS * attrs_score(a, b)
        + W_PATH * path_score(a, b)
        + W_PARENT * parent_score(a, b)
        + W_SIBLINGS * siblings_score(a, b)
        + W_CHILDREN * children_score(a, b);
    sum / (1.0 - W_TEXT)
}

fn light_best(fps: &[&Fingerprint], cand: &Fingerprint) -> f64 {
    fps.iter().map(|r| light_similarity(r, cand)).fold(0.0, f64::max)
}

/// Weighted similarity in 0..=1 (1 = identical description).
pub fn similarity(a: &Fingerprint, b: &Fingerprint) -> f64 {
    W_TAG * (a.tag == b.tag) as u8 as f64
        + W_ATTRS * attrs_score(a, b)
        + W_TEXT * text_score(a, b)
        + W_PATH * path_score(a, b)
        + W_PARENT * parent_score(a, b)
        + W_SIBLINGS * siblings_score(a, b)
        + W_CHILDREN * children_score(a, b)
}

/// Store key of the last healed fingerprint of `key` (the baseline stays under `key`).
pub fn healed_key(key: &str) -> String {
    format!("{key}#healed")
}

/// Find the element most similar to any of the reference fingerprints `fps` (the first one is the
/// baseline) below any of `roots`. `all_sel` must be a compiled `*` selector.
/// Returns the node and its fresh fingerprint if the best score reaches `threshold`.
pub fn relocate<D: Dom>(dom: &D, roots: &[D::Node], all_sel: &D::Sel, fps: &[&Fingerprint], threshold: f64) -> Option<(D::Node, Fingerprint)> {
    let mut cands: Vec<D::Node> = Vec::new();
    for r in roots {
        dom.select(r, all_sel, false, &mut cands);
    }
    let mut seen: HashSet<usize> = HashSet::new();
    cands.retain(|n| seen.insert(dom.node_key(n)));
    // an element rarely changes its tag: prefer same-tag candidates, fall back to everything
    let same: Vec<D::Node> = cands.iter().filter(|n| fps.iter().any(|f| tag_of(dom, n) == f.tag)).cloned().collect();
    let pool = if same.is_empty() { cands } else { same };

    let mut ranked: Vec<(f64, D::Node)> = pool.into_iter().map(|n| (light_best(fps, &fingerprint(dom, &n, false)), n)).collect();
    ranked.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));
    let keep_n = if ranked.len() <= 8 {
        ranked.len()
    } else {
        let cutoff = ranked[7].0;
        let mut end = 8usize;
        while end < ranked.len() && end < 64 && ranked[end].0 + 1e-6 >= cutoff {
            end += 1;
        }
        end
    };
    ranked.truncate(keep_n);

    let mut best: Option<(f64, f64, D::Node, Fingerprint)> = None;
    for (_, n) in ranked {
        let f = fingerprint(dom, &n, true);
        let s = fps.iter().map(|r| similarity(r, &f)).fold(0.0, f64::max);
        let tb = sample_tiebreak(fps, &f);
        let better = match &best {
            None => true,
            Some((bs, bt, _, _)) => s > *bs + 1e-6 || ((s - *bs).abs() <= 1e-6 && tb > *bt + 1e-6),
        };
        if better {
            best = Some((s, tb, n, f));
        }
    }
    match best {
        Some((s, _, n, f)) if s >= threshold => Some((n, f)),
        _ => None,
    }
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
