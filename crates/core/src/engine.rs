//! The engine registry: the backend-erased [`Engine`] trait and name-based compilation.
use crate::extensions::Registry;
use crate::adaptive::{AdaptiveMiss, SampleTracker, Store};
use crate::error::{Error, ErrorInfo, Result};
use std::sync::Arc;
use crate::exec::Session;
use crate::ir::Expr;
use crate::value::Value;

/// Result of [`Engine::extract_detailed`]: the data plus what did not make the extraction fail.
#[derive(Debug, Clone)]
pub struct Detailed {
    pub value: Value,
    /// records quarantined by `map(..., on_error="skip" | "null")`
    pub errors: Vec<ErrorInfo>,
    /// adaptive selectors that found nothing and could not be relocated
    pub misses: Vec<AdaptiveMiss>,
}

/// Backend-erased handle: parses source text and runs a plan. Use this from bindings / generic code.
pub trait Engine: Send + Sync {
    /// Parse `src` and run the root schema.
    fn start(&self, src: &str, meta: Value) -> Result<Session>;
    /// Parse the fetched documents and continue a session.
    fn resume(&self, sess: &mut Session, docs: &[(u64, String)]) -> Result<()>;
    /// Parse fetched documents with optional per-response metadata (`headers`, `status`, `base_url`) and continue a session.
    fn resume_with_meta(&self, sess: &mut Session, docs: &[(u64, String, Option<Value>)]) -> Result<()> {
        let plain: Vec<(u64, String)> = docs.iter().map(|(id, s, _)| (*id, s.clone())).collect();
        self.resume(sess, &plain)
    }
    /// Report failed sub-requests `(id, message)` so the session can apply their `on_error` policy.
    fn fail_requests(&self, sess: &mut Session, failures: &[(u64, String)]) -> Result<()> {
        let _ = (sess, failures);
        Err(Error::Session(format!("the `{}` engine cannot handle failed requests", self.backend())))
    }
    fn explain(&self) -> String;
    fn ir(&self) -> &Expr;
    fn backend(&self) -> &'static str;
    /// If compilation fell back (for example, `auto` falling back from `stream` to a DOM engine),
    /// returns the human-readable reason (`None` when running on the primary engine).
    fn fallback_reason(&self) -> Option<&str> {
        None
    }
    /// The fingerprint store of this plan's `adaptive` selectors (an empty one for engines without them).
    /// Answer the session's repair requests: `(repair id, {key: css})`. The affected documents are re-run with the
    /// new selectors (follow requests that the new run repeats keep their ids); an empty map declines a repair.
    fn repair(&self, sess: &mut Session, answers: &[(u64, indexmap::IndexMap<String, String>)]) -> Result<()> {
        let _ = (sess, answers);
        Err(Error::Session(format!("the `{}` engine has no adaptive selectors to repair", self.backend())))
    }
    /// Roll back recently accepted repairs `(repair_id, reason)` that failed post-repair validation.
    fn reject_repairs(&self, sess: &mut Session, rejections: &[(u64, String)]) -> Result<()> {
        let _ = (sess, rejections);
        Err(Error::Session(format!("the `{}` engine has no adaptive selectors to repair", self.backend())))
    }
    fn adaptive_store(&self) -> std::sync::Arc<dyn crate::adaptive::Store> {
        std::sync::Arc::new(crate::adaptive::MemoryStore::default())
    }
    /// Cross-document phase & degradation tracker for `mode="sampled"` adaptive selectors.
    fn sample_tracker(&self) -> Option<&SampleTracker> {
        None
    }

    /// One-shot extraction. Errors if the schema contains `follow` (use `start`/`resume` or `extract_with`).
    fn extract(&self, src: &str, meta: Value) -> Result<Value> {
        let mut s = self.start(src, meta)?;
        if !s.is_done() {
            return Err(Error::Session("schema contains `follow`; use extract_with / start+resume".into()));
        }
        s.take_result()
    }

    /// Like [`Engine::extract`], but also reports quarantined records and adaptive misses.
    fn extract_detailed(&self, src: &str, meta: Value) -> Result<Detailed> {
        let mut s = self.start(src, meta)?;
        if !s.is_done() {
            return Err(Error::Session("schema contains `follow`; use start/resume".into()));
        }
        let (errors, misses) = (s.errors().to_vec(), s.misses().to_vec());
        Ok(Detailed { value: s.take_result()?, errors, misses })
    }

    /// Synchronous driver: calls `fetch(&request)` for every pending request until done.
    fn extract_with<F>(&self, src: &str, meta: Value, mut fetch: F) -> Result<Value>
    where
        Self: Sized,
        F: FnMut(&crate::exec::Request) -> std::result::Result<String, String>,
    {
        let mut s = self.start(src, meta)?;
        while !s.is_done() {
            let mut docs = Vec::new();
            for r in s.pending() {
                let body = fetch(r).map_err(|e| Error::Session(format!("fetch {}: {e}", r.url().unwrap_or("<request>"))))?;
                docs.push((r.id, body));
            }
            self.resume(&mut s, &docs)?;
        }
        s.take_result()
    }
}

/// Description of an engine compiled into this build.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct EngineInfo {
    pub name: &'static str,
    /// `dom`, `stream` or `data`
    pub kind: &'static str,
    pub xpath: bool,
    pub description: &'static str,
}

/// Engines compiled into this build.
pub fn available() -> Vec<EngineInfo> {
    #[allow(unused_mut)]
    let mut v: Vec<EngineInfo> = Vec::new();
    #[cfg(feature = "engine-scraper")]
    v.push(EngineInfo { name: "scraper", kind: "dom", xpath: true, description: "html5ever DOM, spec-correct HTML5, full CSS" });
    #[cfg(feature = "engine-lite")]
    v.push(EngineInfo { name: "lite", kind: "dom", xpath: true, description: "zero-copy arena DOM, small and fast, common HTML rules" });
    #[cfg(feature = "engine-stream")]
    v.push(EngineInfo { name: "stream", kind: "stream", xpath: false, description: "single pass without a DOM for capture-style schemas" });
    #[cfg(feature = "engine-json")]
    v.push(EngineInfo { name: "json", kind: "data", xpath: false, description: "schemas over JSON documents" });
    #[cfg(feature = "engine-lite")]
    v.push(EngineInfo { name: "xml", kind: "dom", xpath: true, description: "zero-copy XML / Sitemap / RSS / Atom DOM with namespaces" });
    v
}

fn enabled() -> String {
    let names: Vec<&str> = available().iter().map(|e| e.name).collect();
    if names.is_empty() {
        "none".to_string()
    } else {
        names.join(", ")
    }
}

fn missing(name: &str, feature: &str) -> Error {
    Error::Ir(format!(
        "engine `{name}` is not compiled into this build (enabled: {}). Rebuild with the cargo feature `{feature}`",
        enabled()
    ))
}

#[allow(unused_variables, unreachable_code)]
fn scraper(ir: &Expr, store: Option<Arc<dyn Store>>, registry: Registry) -> Result<Box<dyn Engine>> {
    #[cfg(feature = "engine-scraper")]
    {
        use crate::engines::scraper::HtmlDom;
        let plan = crate::Plan::compile_with_opts::<HtmlDom<'static>>(ir, store, "scraper", None, registry)?;
        return Ok(Box::new(plan));
    }
    Err(missing("scraper", "engine-scraper"))
}

#[allow(unused_variables, unreachable_code)]
fn lite(ir: &Expr, store: Option<Arc<dyn Store>>, registry: Registry) -> Result<Box<dyn Engine>> {
    #[cfg(feature = "engine-lite")]
    {
        use crate::engines::lite::LiteDom;
        let plan = crate::Plan::compile_with_opts::<LiteDom<'static, 'static>>(ir, store, "lite", Some("lite"), registry)?;
        return Ok(Box::new(plan));
    }
    Err(missing("lite", "engine-lite"))
}

#[allow(unused_variables, unreachable_code)]
fn stream(ir: &Expr, _store: Option<Arc<dyn Store>>, registry: Registry) -> Result<Box<dyn Engine>> {
    #[cfg(feature = "engine-stream")]
    {
        return Ok(Box::new(crate::engines::stream::StreamPlan::with_registry(ir, registry)?));
    }
    Err(missing("stream", "engine-stream"))
}

#[allow(unused_variables, unreachable_code)]
fn json(ir: &Expr, store: Option<Arc<dyn Store>>, registry: Registry) -> Result<Box<dyn Engine>> {
    #[cfg(feature = "engine-json")]
    {
        use crate::engines::json::JsonDom;
        let plan = crate::Plan::compile_with_opts::<JsonDom<'static>>(ir, store, "json", None, registry)?;
        return Ok(Box::new(plan));
    }
    Err(missing("json", "engine-json"))
}

#[allow(unused_variables, unreachable_code)]
fn xml(ir: &Expr, store: Option<Arc<dyn Store>>, registry: Registry) -> Result<Box<dyn Engine>> {
    #[cfg(feature = "engine-lite")]
    {
        use crate::engines::lite::LiteDom;
        let plan = crate::Plan::compile_with_opts::<LiteDom<'static, 'static>>(ir, store, "xml", None, registry)?;
        return Ok(Box::new(crate::engines::lite::XmlPlan(plan)));
    }
    Err(missing("xml", "engine-lite"))
}

/// `html`: the first HTML DOM engine that is compiled in (scraper, then lite).
#[allow(unused_variables, unreachable_code)]
fn html_opts(ir: &Expr, store: Option<Arc<dyn Store>>, strict: bool, registry: Registry) -> Result<Box<dyn Engine>> {
    #[cfg(feature = "engine-scraper")]
    {
        return match scraper(ir, store.clone(), registry.clone()) {
            Ok(e) => Ok(e),
            // `:scope` and selectors handled only by `lite` (`:contains`, `:disabled`, `:enabled`, `:checked`,
            // `:any-link`, etc.) fall back to `lite` on `html` / `auto` unless `strict` is enabled
            #[cfg(feature = "engine-lite")]
            Err(e)
                if !strict
                    && (e.to_string().contains(":scope")
                        || e.to_string().contains("UnsupportedPseudoClassOrElement")) =>
            {
                lite(ir, store, registry)
            }
            Err(e) => Err(e),
        };
    }
    #[cfg(all(not(feature = "engine-scraper"), feature = "engine-lite"))]
    {
        return lite(ir, store, registry);
    }
    Err(missing("html", "engine-scraper or engine-lite"))
}

fn strip_compile_prefix(msg: &str) -> String {
    msg.strip_prefix("compile error at `$`: ")
        .or_else(|| msg.strip_prefix("compile error: "))
        .unwrap_or(msg)
        .to_string()
}

struct FallbackEngine {
    inner: Box<dyn Engine>,
    reason: String,
}

impl Engine for FallbackEngine {
    fn start(&self, src: &str, meta: Value) -> Result<Session> {
        self.inner.start(src, meta)
    }
    fn resume(&self, sess: &mut Session, docs: &[(u64, String)]) -> Result<()> {
        self.inner.resume(sess, docs)
    }
    fn resume_with_meta(&self, sess: &mut Session, docs: &[(u64, String, Option<Value>)]) -> Result<()> {
        self.inner.resume_with_meta(sess, docs)
    }
    fn fail_requests(&self, sess: &mut Session, failures: &[(u64, String)]) -> Result<()> {
        self.inner.fail_requests(sess, failures)
    }
    fn explain(&self) -> String {
        format!(
            "warning: auto fell back to `{}` ({})\n{}",
            self.inner.backend(),
            self.reason,
            self.inner.explain()
        )
    }
    fn ir(&self) -> &Expr {
        self.inner.ir()
    }
    fn backend(&self) -> &'static str {
        self.inner.backend()
    }
    fn fallback_reason(&self) -> Option<&str> {
        Some(&self.reason)
    }
    fn repair(&self, sess: &mut Session, answers: &[(u64, indexmap::IndexMap<String, String>)]) -> Result<()> {
        self.inner.repair(sess, answers)
    }
    fn reject_repairs(&self, sess: &mut Session, rejections: &[(u64, String)]) -> Result<()> {
        self.inner.reject_repairs(sess, rejections)
    }
    fn adaptive_store(&self) -> Arc<dyn Store> {
        self.inner.adaptive_store()
    }
    fn sample_tracker(&self) -> Option<&SampleTracker> {
        self.inner.sample_tracker()
    }
}

#[cfg(feature = "engine-stream")]
struct AutoStreamEngine {
    stream: crate::engines::stream::StreamPlan,
    ir: Expr,
    store: Option<Arc<dyn Store>>,
    registry: Registry,
    dom_fallback: std::sync::OnceLock<Box<dyn Engine>>,
    strict: bool,
}

#[cfg(feature = "engine-stream")]
impl AutoStreamEngine {
    fn fallback(&self) -> Result<&dyn Engine> {
        if let Some(eng) = self.dom_fallback.get() {
            return Ok(eng.as_ref());
        }
        let compiled = html_opts(&self.ir, self.store.clone(), false, self.registry.clone())?;
        Ok(self.dom_fallback.get_or_init(|| compiled).as_ref())
    }
}

#[cfg(feature = "engine-stream")]
impl Engine for AutoStreamEngine {
    fn start(&self, src: &str, meta: Value) -> Result<Session> {
        if crate::dom::meta_doc_opts(&meta).0.is_some() {
            if self.strict {
                return Err(Error::Exec {
                    path: "$".into(),
                    msg: "engine_strict: HTML fragment context requires a DOM engine".into(),
                });
            }
            return self.fallback()?.start(src, meta);
        }
        match self.stream.run_detailed_auto(src, &meta)? {
            crate::engines::stream::StreamOutcome::Done(value, errors) => {
                Ok(Session::from_parts(value, errors))
            }
            crate::engines::stream::StreamOutcome::NeedsDomFallback => {
                if self.strict {
                    return Err(Error::Exec {
                        path: "$".into(),
                        msg: "engine_strict: document triggered HTML5 DOM reparenting (cross-block formatting or stray table content) and cannot run on `stream` without DOM fallback".into(),
                    });
                }
                self.fallback()?.start(src, meta)
            }
        }
    }

    fn resume(&self, sess: &mut Session, docs: &[(u64, String)]) -> Result<()> {
        self.stream.resume(sess, docs)
    }

    fn explain(&self) -> String {
        if self.strict {
            format!("{}\nengine_strict: true (DOM fallback disabled)", self.stream.explain())
        } else {
            format!(
                "{}\nauto fallback: switches to DOM/scraper on cross-block adoption agency or stray table content",
                self.stream.explain()
            )
        }
    }

    fn ir(&self) -> &Expr {
        &self.ir
    }

    fn backend(&self) -> &'static str {
        "stream"
    }
}

/// Compile `ir` for the engine called `name`:
/// `scraper`, `lite`, `stream`, `json`, plus `html` (best compiled-in DOM engine) and
/// `auto` (`stream` when the schema is streamable and the HTML has no DOM-reparenting quirks, otherwise `html`).
///
/// # Examples
///
/// ```rust
/// # #[cfg(feature = "engine-lite")]
/// # {
/// use oxide_parse_core::{compile, Expr, Value};
///
/// let ir = Expr::from_json(r#"{"pipe":[{"css":"b"},"text","int"]}"#).unwrap();
/// let plan = compile(&ir, "lite").unwrap();
/// assert_eq!(plan.extract("<b>42</b>", Value::Null).unwrap(), Value::Int(42));
/// # }
/// ```
pub fn compile(ir: &Expr, name: &str) -> Result<Box<dyn Engine>> {
    compile_with_options(ir, name, None, false)
}

/// [`compile`] with a fingerprint store for `adaptive` selectors (default: in memory, per plan).
pub fn compile_with(ir: &Expr, name: &str, store: Option<Arc<dyn Store>>) -> Result<Box<dyn Engine>> {
    compile_with_options(ir, name, store, false)
}

/// [`compile_with`] with optional `strict` mode: on `auto`, fails at compile time or runtime
/// instead of silently falling back from `stream` to a DOM engine.
#[allow(unreachable_code)]
pub fn compile_with_options(
    ir: &Expr,
    name: &str,
    store: Option<Arc<dyn Store>>,
    strict: bool,
) -> Result<Box<dyn Engine>> {
    compile_with_extensions(ir, name, store, strict, None)
}

/// Compile with an explicit registry of trusted external functions.
pub fn compile_with_extensions(
    ir: &Expr, name: &str, store: Option<Arc<dyn Store>>, strict: bool,
    registry: Option<Arc<dyn crate::ExtensionRegistry>>,
) -> Result<Box<dyn Engine>> {
    match name {
        "scraper" => scraper(ir, store, registry),
        "lite" => lite(ir, store, registry),
        "stream" => stream(ir, store, registry),
        "json" => json(ir, store, registry),
        "xml" => xml(ir, store, registry),
        "html" => html_opts(ir, store, strict, registry),
        "auto" => {
            #[cfg(feature = "engine-stream")]
            {
                match crate::engines::stream::StreamPlan::with_registry(ir, registry.clone()) {
                    Ok(sp) => {
                        return Ok(Box::new(AutoStreamEngine {
                            stream: sp,
                            registry,
                            ir: ir.clone(),
                            store,
                            dom_fallback: std::sync::OnceLock::new(),
                            strict,
                        }));
                    }
                    Err(e) => {
                        if strict {
                            return Err(e);
                        }
                        let reason = strip_compile_prefix(&e.to_string());
                        let inner = html_opts(ir, store, false, registry)?;
                        return Ok(Box::new(FallbackEngine { inner, reason }));
                    }
                }
            }
            #[cfg(not(feature = "engine-stream"))]
            {
                if strict {
                    return Err(missing("stream", "engine-stream"));
                }
                html_opts(ir, store, false, registry)
            }
        }
        other => Err(Error::Ir(format!(
            "unknown engine {other:?}. Known: scraper, lite, stream, json, xml, html, auto (compiled in: {})",
            enabled()
        ))),
    }
}
