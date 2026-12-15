//! Inline portable function calls into bounded scalar registers. Tuple bindings
//! simply alias registers. The invariant partition runs once in a document Eval.
use super::{bits, number, parse_int, Value};
use crate::ir::FunctionDef;
use indexmap::IndexMap;
use serde_json::Value as Json;
use std::collections::HashMap;

type Defs = IndexMap<String, FunctionDef>;
type Env = HashMap<String, usize>;
type Res<T> = Result<T, String>;

#[derive(Debug, Clone, Copy)]
enum Step {
    Num(f64),
    Arg(usize),
    Int(usize, u32, bool),
    Unary(usize, fn(f64) -> f64),
    Binary(usize, usize, fn(f64, f64) -> f64),
    Choose(usize, usize, usize),
}

#[derive(Debug, Clone)]
pub(crate) struct Program {
    pub name: String,
    code: Vec<Step>,
    once: Vec<usize>,
    each: Vec<usize>,
    results: Vec<usize>,
}

impl Program {
    pub(crate) fn compile(defs: &Defs, name: &str, fixed: &[bool]) -> Res<Self> {
        if fixed.is_empty() || fixed.len() > 32 {
            return Err("expected 1..32 arguments".into());
        }
        let mut c = Builder {
            defs,
            path: Vec::new(),
            code: Vec::new(),
            budget: 2048,
        };
        let args = (0..fixed.len())
            .map(|i| c.push(Step::Arg(i)))
            .collect::<Res<Vec<_>>>()?;
        let results = c.call(name, args, 0)?;
        let mut once = Vec::new();
        let mut each = Vec::new();
        let mut stable: Vec<bool> = Vec::new();
        for (i, step) in c.code.iter().enumerate() {
            let invariant = match *step {
                Step::Num(_) => true,
                Step::Arg(a) | Step::Int(a, _, _) => fixed[a],
                Step::Unary(a, _) => stable[a],
                Step::Binary(a, b, _) => stable[a] && stable[b],
                Step::Choose(a, b, d) => stable[a] && stable[b] && stable[d],
            };
            stable.push(invariant);
            if invariant {
                once.push(i);
            } else {
                each.push(i);
            }
        }
        Ok(Self {
            name: name.into(),
            code: c.code,
            once,
            each,
            results,
        })
    }

    pub(crate) fn hoisted(&self) -> usize {
        self.once.len()
    }

    pub(crate) fn eval(
        &self,
        cache: &mut Option<Vec<f64>>,
        mut read: impl FnMut(usize) -> crate::error::Result<Value>,
    ) -> crate::error::Result<Value> {
        let first = cache.is_none();
        let regs = cache.get_or_insert_with(|| vec![f64::NAN; self.code.len()]);
        let mut args: [Option<Value>; 32] = std::array::from_fn(|_| None);
        let once = if first { self.once.as_slice() } else { &[] };
        for &i in once.iter().chain(&self.each) {
            let value = match self.code[i] {
                Step::Num(x) => Some(x),
                Step::Arg(a) => {
                    let v = match read(a) {
                        Ok(v) => v,
                        Err(err) => {
                            if first {
                                *cache = None;
                            }
                            return Err(err);
                        }
                    };
                    let x = number(&v);
                    args[a] = Some(v);
                    x
                }
                Step::Int(a, radix, strict) => args[a].as_ref().and_then(|v| {
                    if strict && matches!(v, Value::Str(s) if s.trim_start().starts_with('#')) {
                        return None;
                    }
                    parse_int(v, radix as f64)
                }),
                Step::Unary(a, f) => regs[a].is_finite().then(|| f(regs[a])),
                Step::Binary(a, b, f) => {
                    (regs[a].is_finite() && regs[b].is_finite()).then(|| f(regs[a], regs[b]))
                }
                Step::Choose(a, b, d) => {
                    regs[a]
                        .is_finite()
                        .then(|| if regs[a] == 0.0 { regs[d] } else { regs[b] })
                }
            };
            regs[i] = value.filter(|x| x.is_finite()).unwrap_or(f64::NAN);
        }
        let scalar = |i: &usize| {
            if regs[*i].is_finite() {
                Value::Float(regs[*i])
            } else {
                Value::Null
            }
        };
        Ok(match self.results.as_slice() {
            [i] => scalar(i),
            items => Value::List(items.iter().map(scalar).collect()),
        })
    }
}

struct Builder<'a> {
    defs: &'a Defs,
    path: Vec<String>,
    code: Vec<Step>,
    budget: usize,
}

impl Builder<'_> {
    fn push(&mut self, step: Step) -> Res<usize> {
        if self.code.len() >= 512 {
            return Err("function exceeds 512 registers".into());
        }
        self.code.push(step);
        Ok(self.code.len() - 1)
    }

    fn call(&mut self, name: &str, args: Vec<usize>, depth: usize) -> Res<Vec<usize>> {
        if self.path.iter().any(|n| n == name) {
            return Err(format!("recursive function {name}"));
        }
        let def = self
            .defs
            .get(name)
            .ok_or_else(|| format!("undefined function {name}"))?;
        if def.params.len() != args.len() || args.is_empty() || args.len() > 32 {
            return Err(format!("invalid argument count for {name}"));
        }
        let mut env: Env = def.params.iter().cloned().zip(args).collect();
        if env.len() != def.params.len() {
            return Err(format!("duplicate parameter in {name}"));
        }
        self.path.push(name.into());
        for (targets, rhs) in &def.body {
            let items = self.expr(rhs, &env, depth + 1)?;
            if items.len() != targets.len() {
                return Err(format!("unpacking arity mismatch in {name}"));
            }
            for (t, item) in targets.iter().zip(items) {
                env.insert(t.clone(), item);
            }
        }
        let ret = self.expr(&def.result, &env, depth + 1)?;
        self.path.pop();
        Ok(ret)
    }

    fn expr(&mut self, x: &Json, env: &Env, depth: usize) -> Res<Vec<usize>> {
        if depth > 40 || self.budget == 0 {
            return Err("function expansion limit exceeded".into());
        }
        self.budget -= 1;
        if let Some(v) = x.as_f64().filter(|v| v.is_finite()) {
            return Ok(vec![self.push(Step::Num(v))?]);
        }
        if let Some(name) = x.as_str() {
            return Ok(vec![*env
                .get(name)
                .ok_or_else(|| format!("unknown local {name}"))?]);
        }
        let (head, operands) = x
            .as_array()
            .and_then(|v| v.split_first())
            .ok_or("invalid formula expression")?;
        let op = head.as_str().ok_or("invalid operation")?;
        if operands.len() > 32 {
            return Err("too many operands".into());
        }
        let mut args = Vec::new();
        for v in operands {
            let indices = self.expr(v, env, depth + 1)?;
            let [i] = indices.as_slice() else {
                return Err("unpack tuple into scalar variables first".into());
            };
            args.push(*i);
        }
        if let Some(name) = op.strip_prefix('@') {
            return self.call(name, args, depth + 1);
        }
        let step = match (op, args.as_slice()) {
            ("tuple", [_, _, ..]) => return Ok(args),
            ("if", [a, b, d]) => Step::Choose(*a, *b, *d),
            ("and", [a, b]) => Step::Choose(*a, *b, *a),
            ("or", [a, b]) => Step::Choose(*a, *a, *b),
            ("int" | "int_strict", [a, b]) => {
                let (Step::Arg(arg), Step::Num(base)) = (self.code[*a], self.code[*b]) else {
                    return Err("int expects an input string and constant radix".into());
                };
                if base.fract() != 0.0 || !(2.0..=36.0).contains(&base) {
                    return Err("invalid radix".into());
                }
                Step::Int(arg, base as u32, op == "int_strict")
            }
            (_, [a]) => Step::Unary(
                *a,
                match op {
                    "neg" => |n| -n,
                    "pos" => |n| n,
                    "abs" => f64::abs,
                    "sqrt" => f64::sqrt,
                    "cbrt" => f64::cbrt,
                    "floor" => f64::floor,
                    "ceil" => f64::ceil,
                    "log" => f64::ln,
                    "exp" => f64::exp,
                    "sin" => f64::sin,
                    "cos" => f64::cos,
                    "tan" => f64::tan,
                    "asin" => f64::asin,
                    "acos" => f64::acos,
                    "atan" => f64::atan,
                    "round" => f64::round_ties_even,
                    "int" => f64::trunc,
                    _ => return Err(format!("unsupported unary operation {op}")),
                },
            ),
            (_, [a, b]) => Step::Binary(
                *a,
                *b,
                match op {
                    "+" => |a, b| a + b,
                    "-" => |a, b| a - b,
                    "*" => |a, b| a * b,
                    "/" => |a, b| a / b,
                    "//" => |a, b| (a / b).floor(),
                    "%" => |a, b| {
                        let r = a % b;
                        if r != 0.0 && r.is_sign_negative() != b.is_sign_negative() {
                            r + b
                        } else {
                            r
                        }
                    },
                    "**" => f64::powf,
                    "min" => f64::min,
                    "max" => f64::max,
                    "atan2" => f64::atan2,
                    "hypot" => f64::hypot,
                    "<" => |a, b| f64::from(a < b),
                    ">" => |a, b| f64::from(a > b),
                    "<=" => |a, b| f64::from(a <= b),
                    ">=" => |a, b| f64::from(a >= b),
                    "==" => |a, b| f64::from(a == b),
                    "!=" => |a, b| f64::from(a != b),
                    "&" => |a, b| bits(a, b, |x, y| Some(x & y)),
                    "|" => |a, b| bits(a, b, |x, y| Some(x | y)),
                    "^" => |a, b| bits(a, b, |x, y| Some(x ^ y)),
                    ">>" => |a, b| bits(a, b, |x, y| x.checked_shr(u32::try_from(y).ok()?)),
                    "<<" => |a, b| {
                        bits(a, b, |x, y| {
                            let shift = u32::try_from(y).ok()?;
                            let v = x.checked_shl(shift)?;
                            ((v >> shift) == x && v.unsigned_abs() < (1 << 53)).then_some(v)
                        })
                    },
                    _ => return Err(format!("unsupported binary operation {op}")),
                },
            ),
            _ => return Err(format!("unsupported operation or arity for {op}")),
        };
        Ok(vec![self.push(step)?])
    }
}
