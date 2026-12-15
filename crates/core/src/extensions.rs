//! Explicit trusted extensions. Resolving a plan never imports or downloads code.
use crate::Value;
use std::sync::Arc;

/// A synchronous, thread-safe calculation over owned parser values.
pub trait ExtensionFn: Send + Sync {
    fn call(&self, input: &Value, args: &[Value]) -> Result<Value, String>;
}

impl std::fmt::Debug for dyn ExtensionFn {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("ExtensionFn")
    }
}

/// Called during compilation only. Names are qualified as namespace:function.
pub trait ExtensionRegistry: Send + Sync {
    fn resolve(&self, name: &str) -> Option<Arc<dyn ExtensionFn>>;
}

pub(crate) type Registry = Option<Arc<dyn ExtensionRegistry>>;

pub(crate) fn qualified(name: &str) -> bool {
    fn part(s: &str) -> bool {
        s.as_bytes().first().is_some_and(u8::is_ascii_alphabetic)
            && s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
    }
    name.split_once(':')
        .is_some_and(|(ns, func)| part(ns) && part(func))
}
