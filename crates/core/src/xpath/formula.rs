//! Numeric formulas compile once to forward-only instructions. Locals occupy the
//! bottom of the same fixed-size stack used by the operand evaluator.
pub(crate) mod functions;
use super::parser::{self, Axis, BinOp, Expr, Start, Step, Test};
use crate::dom::Dom;
use crate::value::Value;
use std::borrow::Cow;

#[derive(Debug, Clone)]
pub(crate) struct Formula {
    pub(crate) source: String,
    pub(crate) calc: bool,
    code: Vec<Instr>,
}

#[derive(Debug, Clone)]
enum Instr {
    Constant(f64),
    Read(Input),
    Local(usize),
    Unary(fn(f64) -> f64),
    Binary(fn(f64, f64) -> f64),
    Clamp,
    ParseInt(Input),
    Aggregate(Reduction, Input),
    BranchFalse(usize),
    Jump(usize),
}

#[derive(Debug, Clone)]
enum Input {
    Current,
    Field(String),
    Slot(usize),
    Literal(Value),
}

#[derive(Debug, Clone, Copy)]
enum Reduction {
    Sum,
    Count,
    Min,
    Max,
    Mean,
    Stddev,
}

fn number(value: &Value) -> Option<f64> {
    match value {
        Value::Int(i) => Some(*i as f64),
        Value::Float(f) if f.is_finite() => Some(*f),
        _ => None,
    }
}

// Restrict bitwise math to exact integer operands representable by f64.
fn integer(n: f64) -> Option<i64> {
    (n.fract() == 0.0 && n.abs() < 9007199254740992.0).then_some(n as i64)
}

fn bits(a: f64, b: f64, op: fn(i64, i64) -> Option<i64>) -> f64 {
    let result = integer(a).zip(integer(b)).and_then(|(a, b)| op(a, b));
    result.map_or(f64::NAN, |v| v as f64)
}

fn parse_int(value: &Value, base: f64) -> Option<f64> {
    let Value::Str(s) = value else { return None };
    let radix = u32::try_from(integer(base)?).ok()?;
    if !(2..=36).contains(&radix) {
        return None;
    }
    let mut s = s.trim();
    let negative = s.starts_with('-');
    if negative || s.starts_with('+') {
        s = &s[1..];
        if s.starts_with('#') {
            return None;
        }
    }
    if radix == 16 {
        s = s
            .strip_prefix('#')
            .or_else(|| s.strip_prefix("0x"))
            .or_else(|| s.strip_prefix("0X"))
            .unwrap_or(s);
    }
    if s.starts_with(['+', '-']) {
        return None;
    }
    let value = i64::from_str_radix(s, radix).ok()?;
    let value = if negative { -value } else { value };
    (value.unsigned_abs() < (1 << 53)).then_some(value as f64)
}

impl Formula {
    pub(crate) fn compile(source: &str, slots: &[String], calc: bool) -> Result<Self, String> {
        let (assignments, result) = parser::parse_formula(source, calc)?;
        let mut compiler = Compiler {
            slots,
            locals: Vec::new(),
            code: Vec::new(),
        };
        for (name, expr) in assignments {
            if compiler.locals.contains(&name) {
                return Err(format!("duplicate local {name:?}"));
            }
            compiler.emit(&expr)?;
            compiler.locals.push(name);
        }
        compiler.emit(&result)?;
        Ok(Self {
            source: source.to_owned(),
            calc,
            code: compiler.code,
        })
    }

    pub(crate) fn evaluate(&self, value: &Value, slots: &[Value]) -> Value {
        if !self.calc && value.is_null() {
            return Value::Null;
        }
        self.run(slots, |key| {
            let v = match (key, value) {
                (None, _) => value,
                (Some(name), Value::Map(row)) => row.get(name)?,
                _ => return None,
            };
            Some(Cow::Borrowed(v))
        })
        .map_or(Value::Null, Value::Float)
    }

    pub(crate) fn evaluate_node<D: Dom>(&self, dom: &D, node: &D::Node, slots: &[Value]) -> Value {
        if !self.calc && dom.node_is_null(node) {
            return Value::Null;
        }
        self.run(slots, |key| {
            if dom.node_is_null(node) {
                return None;
            }
            let v = match key {
                None => dom.to_value(node),
                Some(name) => dom.to_value(&dom.key(node, name).ok()??),
            };
            Some(Cow::Owned(v))
        })
        .map_or(Value::Null, Value::Float)
    }

    fn run<'a>(
        &'a self,
        slots: &'a [Value],
        read: impl Fn(Option<&str>) -> Option<Cow<'a, Value>>,
    ) -> Option<f64> {
        let input = |arg: &'a Input| match arg {
            Input::Current => read(None),
            Input::Field(name) => read(Some(name)),
            Input::Slot(slot) => slots.get(*slot).map(Cow::Borrowed),
            Input::Literal(value) => Some(Cow::Borrowed(value)),
        };
        // 32 locals + at most 125 tokens per expression, guarded by the parser.
        let mut stack = [0.0; 160];
        let mut sp = 0usize;
        let mut pc = 0usize;
        while let Some(instr) = self.code.get(pc) {
            pc += 1;
            let value = match instr {
                Instr::Read(arg) => number(input(arg)?.as_ref())?,
                Instr::Constant(n) => *n,
                Instr::Local(i) => stack[*i],
                Instr::ParseInt(arg) => {
                    sp -= 1;
                    parse_int(input(arg)?.as_ref(), stack[sp])?
                }
                Instr::Aggregate(op, arg) => {
                    let v = input(arg)?;
                    let Value::List(items) = v.as_ref() else {
                        return None;
                    };
                    op.reduce(items)?
                }
                Instr::Unary(f) => {
                    sp -= 1;
                    f(stack[sp])
                }
                Instr::Binary(f) => {
                    sp -= 2;
                    f(stack[sp], stack[sp + 1])
                }
                Instr::Clamp => {
                    sp -= 3;
                    let (lo, hi) = (stack[sp + 1], stack[sp + 2]);
                    if lo > hi {
                        return None;
                    }
                    stack[sp].clamp(lo, hi)
                }
                Instr::BranchFalse(dest) => {
                    sp -= 1;
                    if stack[sp] == 0.0 {
                        pc = *dest;
                    }
                    continue;
                }
                Instr::Jump(dest) => {
                    pc = *dest;
                    continue;
                }
            };
            if !value.is_finite() {
                return None;
            }
            stack[sp] = value;
            sp += 1;
        }
        stack.get(sp.checked_sub(1)?).copied()
    }
}

struct Compiler<'a> {
    slots: &'a [String],
    locals: Vec<String>,
    code: Vec<Instr>,
}

impl Compiler<'_> {
    fn input(&self, expr: &Expr) -> Result<Input, String> {
        if let Expr::Path {
            start: Start::Context,
            steps,
        } = expr
        {
            if let [Step { axis, test, preds }] = steps.as_slice() {
                if preds.is_empty() {
                    match (axis, test) {
                        (Axis::SelfAxis, Test::Node) => return Ok(Input::Current),
                        (Axis::Child, Test::Name(key)) => {
                            if let Some(name) = key.strip_prefix('$') {
                                let slot = self
                                    .slots
                                    .iter()
                                    .rposition(|v| v == name)
                                    .ok_or_else(|| format!("unbound variable ${name}"))?;
                                return Ok(Input::Slot(slot));
                            }
                            return Ok(Input::Field(key.clone()));
                        }
                        _ => {}
                    }
                }
            }
        }
        Err("expected '.', a field or $variable".into())
    }

    fn emit(&mut self, expr: &Expr) -> Result<(), String> {
        let op = match expr {
            Expr::Number(n) if n.is_finite() => Instr::Constant(*n),
            Expr::Path { .. } => match self.input(expr)? {
                Input::Field(key) => match self.locals.iter().position(|k| k == &key) {
                    Some(i) => Instr::Local(i),
                    None => Instr::Read(Input::Field(key)),
                },
                input => Instr::Read(input),
            },
            Expr::Neg(x) => {
                self.emit(x)?;
                Instr::Unary(|x| -x)
            }
            Expr::Binary(op @ (BinOp::And | BinOp::Or), a, b) => {
                self.emit(a)?;
                let branch = self.code.len();
                self.code.push(Instr::BranchFalse(0));
                let and = matches!(op, BinOp::And);
                if and {
                    self.emit(b)?;
                } else {
                    self.code.push(Instr::Constant(1.0));
                }
                let jump = self.code.len();
                self.code.push(Instr::Jump(0));
                self.code[branch] = Instr::BranchFalse(jump + 1);
                if and {
                    self.code.push(Instr::Constant(0.0));
                } else {
                    self.emit(b)?;
                }
                self.code[jump] = Instr::Jump(self.code.len());
                Instr::Unary(|n| f64::from(n != 0.0))
            }
            Expr::Binary(op, a, b) => {
                self.emit(a)?;
                self.emit(b)?;
                Instr::Binary(match op {
                    BinOp::Add => |a, b| a + b,
                    BinOp::Sub => |a, b| a - b,
                    BinOp::Mul => |a, b| a * b,
                    BinOp::Div => |a, b| a / b,
                    BinOp::Mod => |a, b| a % b,
                    BinOp::Eq => |a, b| f64::from(a == b),
                    BinOp::Ne => |a, b| f64::from(a != b),
                    BinOp::Lt => |a, b| f64::from(a < b),
                    BinOp::Le => |a, b| f64::from(a <= b),
                    BinOp::Gt => |a, b| f64::from(a > b),
                    BinOp::Ge => |a, b| f64::from(a >= b),
                    _ => return Err("unsupported formula operator".into()),
                })
            }
            Expr::Func(name, args) => match (name.as_str(), args.as_slice()) {
                ("if", [cond, yes, no]) => {
                    self.emit(cond)?;
                    let branch = self.code.len();
                    self.code.push(Instr::BranchFalse(0));
                    self.emit(yes)?;
                    let jump = self.code.len();
                    self.code.push(Instr::Jump(0));
                    self.code[branch] = Instr::BranchFalse(jump + 1);
                    self.emit(no)?;
                    self.code[jump] = Instr::Jump(self.code.len());
                    return Ok(());
                }
                ("parse_int", [arg, radix]) => {
                    let input = match arg {
                        Expr::Literal(s) => Input::Literal(Value::Str(s.clone())),
                        _ => self.input(arg)?,
                    };
                    self.emit(radix)?;
                    Instr::ParseInt(input)
                }
                ("clamp", [x, lo, hi]) => {
                    self.emit(x)?;
                    self.emit(lo)?;
                    self.emit(hi)?;
                    Instr::Clamp
                }
                (name, [x]) => {
                    let reduction = match name {
                        "sum" => Some(Reduction::Sum),
                        "mean" => Some(Reduction::Mean),
                        "count" => Some(Reduction::Count),
                        "stddev" => Some(Reduction::Stddev),
                        "min" => Some(Reduction::Min),
                        "max" => Some(Reduction::Max),
                        _ => None,
                    };
                    if let Some(op) = reduction {
                        Instr::Aggregate(op, self.input(x)?)
                    } else {
                        self.emit(x)?;
                        Instr::Unary(match name {
                            "abs" => f64::abs,
                            "sqrt" => f64::sqrt,
                            "cbrt" => f64::cbrt,
                            "floor" => f64::floor,
                            "ceiling" | "ceil" => f64::ceil,
                            "round" => super::xpath_round,
                            "ln" => f64::ln,
                            "exp" => f64::exp,
                            "sin" => f64::sin,
                            "cos" => f64::cos,
                            "tan" => f64::tan,
                            "asin" => f64::asin,
                            "acos" => f64::acos,
                            "atan" => f64::atan,
                            _ => return Err(format!("unsupported function or arity: {name}/1")),
                        })
                    }
                }
                (name, [x, y]) => {
                    self.emit(x)?;
                    self.emit(y)?;
                    Instr::Binary(match name {
                        "pow" => f64::powf,
                        "hypot" => f64::hypot,
                        "atan2" => f64::atan2,
                        "min" => f64::min,
                        "max" => f64::max,
                        "idiv" => |a, b| (a / b).floor(),
                        "mod" => |a, b| a % b,
                        "bitand" => |a, b| bits(a, b, |x, y| Some(x & y)),
                        "bitor" => |a, b| bits(a, b, |x, y| Some(x | y)),
                        "bitxor" => |a, b| bits(a, b, |x, y| Some(x ^ y)),
                        "shr" => |a, b| bits(a, b, |x, y| x.checked_shr(u32::try_from(y).ok()?)),
                        "shl" => |a, b| {
                            bits(a, b, |x, y| {
                                let shift = u32::try_from(y).ok()?;
                                let v = x.checked_shl(shift)?;
                                ((v >> shift) == x && v.unsigned_abs() < (1 << 53)).then_some(v)
                            })
                        },
                        _ => return Err(format!("unsupported function or arity: {name}/2")),
                    })
                }
                _ => {
                    return Err(format!(
                        "unsupported function or arity: {name}/{}",
                        args.len()
                    ))
                }
            },
            _ => return Err("expected a finite number, field or calculation".into()),
        };
        self.code.push(op);
        Ok(())
    }
}

impl Reduction {
    fn reduce(self, items: &[Value]) -> Option<f64> {
        let mut numbers = items.iter().map(number);
        match self {
            Self::Count => Some(items.len() as f64),
            Self::Sum => numbers.try_fold(0.0, |sum, x| Some(sum + x?)),
            Self::Min | Self::Max => {
                let first = numbers.next()??;
                let combine = if matches!(self, Self::Min) {
                    f64::min
                } else {
                    f64::max
                };
                numbers.try_fold(first, |value, x| Some(combine(value, x?)))
            }
            Self::Mean | Self::Stddev => {
                let mut mean = numbers.next()??;
                let mut m2 = 0.0;
                for (i, next) in numbers.enumerate() {
                    // Welford's update avoids subtracting two large, nearly equal sums.
                    let x = next?;
                    let delta = x - mean;
                    mean += delta / (i + 2) as f64;
                    if matches!(self, Self::Stddev) {
                        m2 += delta * (x - mean);
                    }
                }
                Some(if matches!(self, Self::Stddev) {
                    (m2 / items.len() as f64).sqrt()
                } else {
                    mean
                })
            }
        }
    }
}
