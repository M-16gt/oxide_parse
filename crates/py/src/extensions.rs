//! Explicit Python and C-ABI adapters. No module loading or path lookup here.
use super::to_py;
use oxide_parse_abi::{self as abi, OxideAbiValue as View};
use oxide_parse_core::{ExtensionFn, ExtensionRegistry, IndexMap, Value};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyList, PyString, PyTuple};
use std::{collections::HashMap, ffi::c_void, sync::Arc};

type Functions = HashMap<String, Arc<dyn ExtensionFn>>;
struct Registry(Functions);
impl ExtensionRegistry for Registry {
    fn resolve(&self, name: &str) -> Option<Arc<dyn ExtensionFn>> {
        self.0.get(name).cloned()
    }
}

pub(super) fn registry(entries: &Bound<'_, PyDict>) -> PyResult<Arc<dyn ExtensionRegistry>> {
    let mut out = Functions::new();
    let mut tables = HashMap::new();
    for (key, value) in entries.iter() {
        let name = key.extract::<String>()?;
        let func: Arc<dyn ExtensionFn> = if value.is_callable() {
            Arc::new(PyUdfFn(value.unbind()))
        } else {
            let table = match tables.entry(value.as_ptr()) {
                std::collections::hash_map::Entry::Occupied(v) => v.into_mut(),
                std::collections::hash_map::Entry::Vacant(v) => v.insert(entries_v1(&value)?),
            };
            let call = *table
                .get(&name)
                .ok_or_else(|| PyValueError::new_err(format!("plugin does not provide {name}")))?;
            Arc::new(NativeAbiFn {
                call,
                _owner: value.unbind(),
            })
        };
        out.insert(name, func);
    }
    Ok(Arc::new(Registry(out)))
}

struct PyUdfFn(Py<PyAny>);
impl ExtensionFn for PyUdfFn {
    fn call(&self, input: &Value, args: &[Value]) -> Result<Value, String> {
        Python::with_gil(|py| -> PyResult<Value> {
            let values = std::iter::once(input)
                .chain(args)
                .map(|v| to_py(py, v))
                .collect::<PyResult<Vec<_>>>()?;
            let result = self.0.bind(py).call1(PyTuple::new(py, values)?)?;
            from_python(&result, 0, &mut 1_000_000)
        })
        .map_err(|err| err.to_string())
    }
}

fn from_python(obj: &Bound<'_, PyAny>, depth: usize, budget: &mut usize) -> PyResult<Value> {
    if depth > 64 || *budget == 0 {
        return Err(PyValueError::new_err(
            "extension output exceeds size or depth limit",
        ));
    }
    *budget -= 1;
    if obj.is_none() {
        return Ok(Value::Null);
    }
    if obj.is_instance_of::<PyBool>() {
        return obj.extract().map(Value::Bool);
    }
    if obj.is_instance_of::<PyInt>() {
        return obj.extract().map(Value::Int);
    }
    if obj.is_instance_of::<PyFloat>() {
        let n: f64 = obj.extract()?;
        if n.is_finite() {
            return Ok(Value::Float(n));
        }
    }
    if obj.is_instance_of::<PyString>() {
        return obj.extract().map(Value::Str);
    }
    if let Ok(d) = obj.downcast::<PyDict>() {
        let mut result = IndexMap::new();
        for (k, v) in d.iter() {
            result.insert(k.extract()?, from_python(&v, depth + 1, budget)?);
        }
        return Ok(Value::Map(result));
    }
    if obj.is_instance_of::<PyList>() || obj.is_instance_of::<PyTuple>() {
        return obj
            .try_iter()?
            .map(|v| from_python(&v?, depth + 1, budget))
            .collect::<PyResult<_>>()
            .map(Value::List);
    }
    Err(PyValueError::new_err(
        "extension must return finite JSON-compatible values",
    ))
}

// SAFETY: callers register trusted native code. All returned slices must be
// valid, immutable and live for the enclosing registration or emit call.
unsafe fn slice<'a, T>(ptr: *const T, len: usize) -> Result<&'a [T], String> {
    if len == 0 {
        return Ok(&[]);
    }
    if ptr.is_null() || !ptr.is_aligned() || len > isize::MAX as usize / std::mem::size_of::<T>() {
        return Err("invalid ABI slice".into());
    }
    Ok(std::slice::from_raw_parts(ptr, len))
}
unsafe fn string(s: abi::Utf8) -> Result<String, String> {
    if s.len > 64 * 1024 * 1024 {
        return Err("ABI string too large".into());
    }
    std::str::from_utf8(slice(s.ptr, s.len)?)
        .map(str::to_owned)
        .map_err(|e| e.to_string())
}

fn entries_v1(capsule: &Bound<'_, PyAny>) -> PyResult<HashMap<String, abi::Call>> {
    let mut entries = HashMap::new();
    // SAFETY: PyCapsule_GetPointer verifies the exact capsule name. The owner
    // must supply an immutable V1 table and keep its code loaded.
    unsafe {
        let ptr = pyo3::ffi::PyCapsule_GetPointer(capsule.as_ptr(), abi::CAPSULE.as_ptr())
            .cast::<abi::OxidePluginV1>();
        if ptr.is_null() {
            return Err(PyErr::fetch(capsule.py()));
        }
        if !ptr.is_aligned() || (*ptr).abi_version != abi::VERSION {
            return Err(PyValueError::new_err("unsupported plugin ABI version"));
        }
        let plugin = &*ptr;
        if !(1..=1024).contains(&plugin.count) {
            return Err(PyValueError::new_err("invalid plugin function count"));
        }
        for item in slice(plugin.functions, plugin.count).map_err(PyValueError::new_err)? {
            let name = string(item.name).map_err(PyValueError::new_err)?;
            let call = item
                .call
                .ok_or_else(|| PyValueError::new_err("missing plugin function pointer"))?;
            if entries.insert(name, call).is_some() {
                return Err(PyValueError::new_err("duplicate plugin function"));
            }
        }
    }
    Ok(entries)
}

#[pyfunction]
pub(super) fn plugin_names(capsule: &Bound<'_, PyAny>) -> PyResult<Vec<String>> {
    Ok(entries_v1(capsule)?.into_keys().collect())
}

struct NativeAbiFn {
    call: abi::Call,
    _owner: Py<PyAny>,
}

impl ExtensionFn for NativeAbiFn {
    fn call(&self, input: &Value, args: &[Value]) -> Result<Value, String> {
        let mut storage = Vec::new();
        let mut argv = [View::new(abi::NULL); 32];
        if args.len() >= argv.len() {
            return Err("too many ABI arguments".into());
        }
        for (slot, value) in argv.iter_mut().zip(std::iter::once(input).chain(args)) {
            *slot = view(value, &mut storage, 0)?;
        }
        let mut result: Option<Result<Value, String>> = None;
        // SAFETY: retained capsule owns code, storage owns the child arrays,
        // input and args own strings. The receiver copies output synchronously.
        unsafe {
            (self.call)(
                argv.as_ptr(),
                args.len() + 1,
                receive,
                std::ptr::addr_of_mut!(result).cast(),
            )
        };
        result.unwrap_or_else(|| Err("plugin did not emit a result".into()))
    }
}

fn view(value: &Value, storage: &mut Vec<Box<[View]>>, depth: usize) -> Result<View, String> {
    if depth > 64 {
        return Err("ABI input too deep".into());
    }
    let mut out = View::new(abi::NULL);
    out.tag = match value {
        Value::Null => abi::NULL,
        Value::Pending(_) => return Err("unresolved input".into()),
        Value::Bool(n) => {
            out.integer = i64::from(*n);
            abi::BOOL
        }
        Value::Int(n) => {
            out.integer = *n;
            abi::INT
        }
        Value::Float(n) => {
            out.real = *n;
            abi::FLOAT
        }
        Value::Str(s) => {
            out.text = abi::Utf8::new(s);
            abi::STRING
        }
        Value::List(_) | Value::Map(_) => {
            let mut children = Vec::new();
            let tag = if let Value::Map(map) = value {
                for (k, v) in map {
                    let mut child = view(v, storage, depth + 1)?;
                    child.key = abi::Utf8::new(k);
                    children.push(child);
                }
                abi::MAP
            } else {
                if let Value::List(list) = value {
                    for v in list {
                        children.push(view(v, storage, depth + 1)?);
                    }
                }
                abi::LIST
            };
            let buf = children.into_boxed_slice();
            out.children = buf.as_ptr();
            out.count = buf.len();
            storage.push(buf);
            tag
        }
    };
    Ok(out)
}

unsafe extern "C" fn receive(ctx: *mut c_void, value: *const View) {
    let slot = ctx.cast::<Option<Result<Value, String>>>();
    if slot.is_null() || !slot.is_aligned() {
        return;
    }
    let slot = &mut *slot;
    *slot = Some(
        if slot.is_some() || value.is_null() || !value.is_aligned() {
            Err("invalid or repeated plugin result".into())
        } else {
            decode(&*value, 0, &mut 1_000_000)
        },
    );
}

unsafe fn decode(v: &View, depth: usize, budget: &mut usize) -> Result<Value, String> {
    if depth > 64 || *budget == 0 {
        return Err("ABI output too large".into());
    }
    *budget -= 1;
    Ok(match v.tag {
        abi::NULL => Value::Null,
        abi::BOOL if matches!(v.integer, 0 | 1) => Value::Bool(v.integer == 1),
        abi::INT => Value::Int(v.integer),
        abi::FLOAT if v.real.is_finite() => Value::Float(v.real),
        abi::STRING => Value::Str(string(v.text)?),
        abi::ERROR => return Err(string(v.text)?),
        abi::LIST | abi::MAP if v.count <= *budget => {
            let children = slice(v.children, v.count)?;
            if v.tag == abi::LIST {
                Value::List(
                    children
                        .iter()
                        .map(|x| decode(x, depth + 1, budget))
                        .collect::<Result<_, _>>()?,
                )
            } else {
                let mut map = IndexMap::new();
                for child in children {
                    if map
                        .insert(string(child.key)?, decode(child, depth + 1, budget)?)
                        .is_some()
                    {
                        return Err("duplicate ABI key".into());
                    }
                }
                Value::Map(map)
            }
        }
        _ => return Err("invalid ABI result".into()),
    })
}
