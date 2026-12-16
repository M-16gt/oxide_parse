//! Versioned, dependency-free C ABI. Values borrow their publisher's storage.
//! Plugins must be thread-safe, must never unwind across the ABI boundary,
//! and must call the receiver once synchronously before returning.
#![no_std]
use core::ffi::c_void;

pub const VERSION: u32 = 1;
pub const CAPSULE: &core::ffi::CStr = c"oxide_parse.plugin.v1";
pub const NULL: u32 = 0;
pub const BOOL: u32 = 1;
pub const INT: u32 = 2;
pub const FLOAT: u32 = 3;
pub const STRING: u32 = 4;
pub const LIST: u32 = 5;
pub const MAP: u32 = 6;
pub const ERROR: u32 = 7;

#[repr(C)]
#[derive(Clone, Copy)]
pub struct Utf8 {
    pub ptr: *const u8,
    pub len: usize,
}
impl Utf8 {
    pub const fn new(value: &str) -> Self {
        Self {
            ptr: value.as_ptr(),
            len: value.len(),
        }
    }
}

/// For a MAP the key is on each child. BOOL uses integer 0 or 1.
/// STRING and ERROR use text. All other unused fields should be empty.
#[repr(C)]
#[derive(Clone, Copy)]
pub struct OxideAbiValue {
    pub tag: u32,
    pub key: Utf8,
    pub integer: i64,
    pub real: f64,
    pub text: Utf8,
    pub children: *const Self,
    pub count: usize,
}
impl OxideAbiValue {
    pub const fn new(tag: u32) -> Self {
        Self {
            tag,
            key: Utf8::new(""),
            integer: 0,
            real: 0.,
            text: Utf8::new(""),
            children: core::ptr::null(),
            count: 0,
        }
    }
}

pub type Emit = unsafe extern "C" fn(*mut c_void, *const OxideAbiValue);
/// Input is argv[0], followed by positional arguments.
pub type Call = unsafe extern "C" fn(*const OxideAbiValue, usize, Emit, *mut c_void);

#[repr(C)]
pub struct OxideFnEntry {
    pub name: Utf8,
    pub call: Option<Call>,
}

#[repr(C)]
pub struct OxidePluginV1 {
    pub abi_version: u32,
    pub functions: *const OxideFnEntry,
    pub count: usize,
}

#[cfg(feature = "python-capsule")]
extern crate std;
#[cfg(feature = "python-capsule")]
#[doc(hidden)]
pub mod export;
#[cfg(feature = "python-capsule")]
pub use export::{FromAbi, IntoAbi};
