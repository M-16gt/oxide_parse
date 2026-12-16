//! Typed adapters for Rust plugins. CPython is used only at module initialization.
use super::{self as abi, Emit, OxideAbiValue as View, OxideFnEntry, OxidePluginV1, Utf8};
use core::ffi::{c_char, c_int, c_void};
use core::ptr::{null, null_mut};
use std::{panic, string::String};

/// Only the trampoline constructs this wrapper from trusted, borrowed ABI values.
#[derive(Clone, Copy)]
pub struct Input<'a>(&'a View);

pub trait FromAbi<'a>: Sized {
    fn from_abi(value: Input<'a>) -> Result<Self, &'static str>;
}

impl<'a> FromAbi<'a> for &'a str {
    fn from_abi(Input(v): Input<'a>) -> Result<Self, &'static str> {
        if v.tag != abi::STRING {
            return Err("expected string");
        }
        if v.text.len == 0 {
            return Ok("");
        }
        if v.text.ptr.is_null() || v.text.len > isize::MAX as usize {
            return Err("invalid string");
        }
        // SAFETY: the caller keeps the input and its children live through emit.
        let bytes = unsafe { core::slice::from_raw_parts(v.text.ptr, v.text.len) };
        core::str::from_utf8(bytes).map_err(|_| "invalid UTF-8")
    }
}

impl<'a> FromAbi<'a> for i64 {
    fn from_abi(Input(v): Input<'a>) -> Result<Self, &'static str> {
        (v.tag == abi::INT)
            .then_some(v.integer)
            .ok_or("expected integer")
    }
}
impl<'a> FromAbi<'a> for f64 {
    fn from_abi(Input(v): Input<'a>) -> Result<Self, &'static str> {
        match v.tag {
            abi::INT => Ok(v.integer as f64),
            abi::FLOAT if v.real.is_finite() => Ok(v.real),
            _ => Err("expected finite number"),
        }
    }
}
impl<'a> FromAbi<'a> for bool {
    fn from_abi(Input(v): Input<'a>) -> Result<Self, &'static str> {
        (v.tag == abi::BOOL && v.integer <= 1 && v.integer >= 0)
            .then_some(v.integer != 0)
            .ok_or("expected bool")
    }
}
impl<'a, T: FromAbi<'a>> FromAbi<'a> for Option<T> {
    fn from_abi(value: Input<'a>) -> Result<Self, &'static str> {
        if value.0.tag == abi::NULL {
            Ok(None)
        } else {
            T::from_abi(value).map(Some)
        }
    }
}

/// Storage remains alive until the receiver has copied the result.
pub struct Output(View, Option<String>);
impl Output {
    fn text(tag: u32, text: String) -> Self {
        Self(View::new(tag), Some(text))
    }
}
pub trait IntoAbi {
    fn into_abi(self) -> Output;
}
impl IntoAbi for i64 {
    fn into_abi(self) -> Output {
        Output(
            View {
                integer: self,
                ..View::new(abi::INT)
            },
            None,
        )
    }
}
impl IntoAbi for bool {
    fn into_abi(self) -> Output {
        Output(
            View {
                integer: self.into(),
                ..View::new(abi::BOOL)
            },
            None,
        )
    }
}
impl IntoAbi for f64 {
    fn into_abi(self) -> Output {
        if !self.is_finite() {
            return Output::text(abi::ERROR, "non-finite plugin result".into());
        }
        Output(
            View {
                real: self,
                ..View::new(abi::FLOAT)
            },
            None,
        )
    }
}
impl IntoAbi for String {
    fn into_abi(self) -> Output {
        Output::text(abi::STRING, self)
    }
}
impl IntoAbi for &str {
    fn into_abi(self) -> Output {
        String::from(self).into_abi()
    }
}
impl<T: IntoAbi> IntoAbi for Option<T> {
    fn into_abi(self) -> Output {
        self.map_or_else(|| Output(View::new(abi::NULL), None), IntoAbi::into_abi)
    }
}
impl<T: IntoAbi> IntoAbi for Result<T, String> {
    fn into_abi(self) -> Output {
        self.map_or_else(|error| Output::text(abi::ERROR, error), IntoAbi::into_abi)
    }
}

pub trait Invoke<'a, Args> {
    fn invoke(self, args: &'a [View]) -> Result<Output, &'static str>;
}
macro_rules! functions {
    ($first:ident $(, $rest:ident)*) => {
        impl<'a,F,R,$first,$($rest,)*> Invoke<'a,($first,$($rest,)*)> for F
        where F: FnOnce($first,$($rest),*) -> R,
              R: IntoAbi, $first: FromAbi<'a>, $($rest:FromAbi<'a>,)*
        {
            fn invoke(self, args: &'a [View]) -> Result<Output,&'static str> {
                let mut it = args.iter();
                let mut next = || it.next().map(Input).ok_or("too few plugin arguments");
                let values = ($first::from_abi(next()?)?, $($rest::from_abi(next()?)?,)*);
                if it.next().is_some() {return Err("too many plugin arguments");}
                #[allow(non_snake_case)]
                let ($first,$($rest,)*) = values;
                Ok(self($first,$($rest),*).into_abi())
            }
        }
        functions!($($rest),*);
    };
    () => {};
}
functions!(
    A1, A2, A3, A4, A5, A6, A7, A8, A9, A10, A11, A12, A13, A14, A15, A16, A17, A18, A19, A20, A21,
    A22, A23, A24, A25, A26, A27, A28, A29, A30, A31, A32
);

/// # Safety
/// The ABI host supplies valid arguments and a synchronous non-unwinding receiver.
pub unsafe fn dispatch(
    function: impl FnOnce(&[View]) -> Result<Output, &'static str>,
    ptr: *const View,
    len: usize,
    emit: Emit,
    ctx: *mut c_void,
) {
    let result = panic::catch_unwind(panic::AssertUnwindSafe(|| {
        if ptr.is_null() || !(1..=32).contains(&len) {
            return Err("invalid plugin arguments");
        }
        function(unsafe { core::slice::from_raw_parts(ptr, len) })
    }));
    let mut out = match result {
        Ok(Ok(value)) => value,
        Ok(Err(error)) => Output::text(abi::ERROR, error.into()),
        Err(_) => Output::text(abi::ERROR, "plugin panicked".into()),
    };
    if let Some(s) = &out.1 {
        out.0.text = Utf8::new(s);
    }
    unsafe { emit(ctx, &out.0) }
}

// PyModuleDef_HEAD_INIT, followed by the stable PyModuleDef fields.
// These layouts target the regular CPython abi3 (not free-threaded abi3t).
#[repr(C)]
pub struct ModuleDef {
    refcnt: isize,
    ty: *mut c_void,
    init: *mut c_void,
    index: isize,
    copy: *mut c_void,
    name: *const c_char,
    doc: *const c_char,
    size: isize,
    methods: *mut c_void,
    slots: *mut c_void,
    traverse: *mut c_void,
    clear: *mut c_void,
    free: *mut c_void,
}
impl ModuleDef {
    pub const fn new(name: *const c_char) -> Self {
        Self {
            refcnt: 1,
            ty: null_mut(),
            init: null_mut(),
            index: 0,
            copy: null_mut(),
            name,
            doc: null(),
            size: -1,
            methods: null_mut(),
            slots: null_mut(),
            traverse: null_mut(),
            clear: null_mut(),
            free: null_mut(),
        }
    }
}

#[cfg_attr(windows, link(name = "python3", kind = "raw-dylib"))]
extern "C" {
    fn PyModule_Create2(def: *mut ModuleDef, version: c_int) -> *mut c_void;
    fn PyModule_AddObject(module: *mut c_void, name: *const c_char, obj: *mut c_void) -> c_int;
    fn PyCapsule_New(
        ptr: *mut c_void,
        name: *const c_char,
        destructor: Option<unsafe extern "C" fn(*mut c_void)>,
    ) -> *mut c_void;
    fn Py_DecRef(ptr: *mut c_void);
}

pub struct Table(OxidePluginV1);
// SAFETY: constructed only from immutable static entries with static names.
unsafe impl Sync for Table {}
impl Table {
    /// # Safety
    /// All embedded pointers must be immutable for the lifetime of the process.
    pub const unsafe fn new(entries: &'static [OxideFnEntry]) -> Self {
        Self(OxidePluginV1 {
            abi_version: abi::VERSION,
            functions: entries.as_ptr(),
            count: entries.len(),
        })
    }
    /// # Safety
    /// Called from CPython's module initializer under the GIL with a static module definition.
    pub unsafe fn init(&'static self, def: *mut ModuleDef) -> *mut c_void {
        unsafe {
            let module = PyModule_Create2(def, 3);
            if module.is_null() {
                return module;
            }
            let capsule = PyCapsule_New(
                core::ptr::addr_of!(self.0).cast_mut().cast(),
                abi::CAPSULE.as_ptr(),
                None,
            );
            if capsule.is_null()
                || PyModule_AddObject(module, c"_oxide_plugin".as_ptr(), capsule) != 0
            {
                if !capsule.is_null() {
                    Py_DecRef(capsule);
                }
                Py_DecRef(module);
                return null_mut();
            }
            module
        }
    }
}

/// Export Rust functions as a CPython abi3 plugin. The first argument is the current value.
#[macro_export]
macro_rules! export_plugin {
    ($module:ident, { $($name:literal => $func:path),+ $(,)? }) => {
        const _: () = {
            #[unsafe(export_name = concat!("PyInit_", stringify!($module)))]
            pub unsafe extern "C" fn init() -> *mut ::core::ffi::c_void {
                static mut DEF: $crate::export::ModuleDef = $crate::export::ModuleDef::new(
                    concat!(stringify!($module), "\0").as_ptr().cast());
                static TABLE: $crate::export::Table = unsafe {
                    $crate::export::Table::new(&[$({
                        unsafe extern "C" fn call(ptr:*const $crate::OxideAbiValue, len:usize, emit:$crate::Emit, ctx:*mut ::core::ffi::c_void) {
                            // The host lends strings only for this call. Infer their lifetimes
                            // inside the closure so a function requiring &'static str is rejected.
                            let invoke = $func;
                            unsafe {
                                $crate::export::dispatch(
                                    |values| $crate::export::Invoke::invoke(invoke, values),
                                    ptr, len, emit, ctx,
                                )
                            }
                        }
                        $crate::OxideFnEntry { name:$crate::Utf8::new($name),call:Some(call) }
                    }),+])
                };
                unsafe { TABLE.init(::core::ptr::addr_of_mut!(DEF)) }
            }
        };
    }
}
