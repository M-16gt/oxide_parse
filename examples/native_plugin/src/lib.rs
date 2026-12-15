//! Minimal native extension. The actual callbacks do not use Python.
use oxide_parse_abi::{
    self as abi, Emit, OxideAbiValue as View, OxideFnEntry, OxidePluginV1, Utf8,
};
use pyo3::{prelude::*, types::PyCapsule};
use std::ffi::c_void;

unsafe extern "C" fn scale(argv: *const View, len: usize, emit: Emit, ctx: *mut c_void) {
    let mut result = View::new(abi::ERROR);
    result.text = Utf8::new("scale expects two integers with an i64 product");
    if len == 2 {
        let a = &*argv;
        let b = &*argv.add(1);
        if a.tag == abi::INT && b.tag == abi::INT {
            if let Some(product) = a.integer.checked_mul(b.integer) {
                result.tag = abi::INT;
                result.integer = product;
            }
        }
    }
    emit(ctx, &result);
}

unsafe extern "C" fn echo(argv: *const View, _: usize, emit: Emit, ctx: *mut c_void) {
    emit(ctx, argv);
}

// repr(C) places the ABI header first. Moving the owner cannot invalidate
// the boxed entries. PyCapsule drops them when the last plan lets go.
#[repr(C)]
struct Owner {
    header: OxidePluginV1,
    _entries: Box<[OxideFnEntry]>,
}
// SAFETY: the table is immutable and refers only to owned entries, static
// UTF-8 literals and thread-safe functions in this module.
unsafe impl Send for Owner {}

#[pymodule]
fn oxide_demo(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let entries = vec![
        OxideFnEntry {
            name: Utf8::new("demo:scale"),
            call: Some(scale),
        },
        OxideFnEntry {
            name: Utf8::new("demo:echo"),
            call: Some(echo),
        },
    ]
    .into_boxed_slice();
    let header = OxidePluginV1 {
        abi_version: abi::VERSION,
        functions: entries.as_ptr(),
        count: entries.len(),
    };
    let owner = Owner {
        header,
        _entries: entries,
    };
    m.add(
        "_oxide_plugin",
        PyCapsule::new(m.py(), owner, Some(abi::CAPSULE.to_owned()))?,
    )
}
