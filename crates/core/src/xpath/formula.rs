//! The math:eval extension runs on extracted values, including streamed captures.
//! Reuse XPath precedence and syntax, resolving operators and functions once per plan.
use super::parser::{self, Axis, BinOp, Expr, Start, Step, Test};
use crate::dom::Dom;
use crate::value::Value;
use std::borrow::Cow;

#[derive(Debug, Clone)]
pub(crate) struct Formula {
    pub(crate) source: String,
    body: Term,
}

#[derive(Debug, Clone)]
enum Term {
    Constant(f64),
    Input(Input),
    Unary(fn(f64) -> f64, Box<Term>),
    Binary(fn(f64, f64) -> f64, Box<Term>, Box<Term>),
    Aggregate(Reduction, Input),
}

#[derive(Debug, Clone)]
enum Input {
    Current,
    Field(String),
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

impl Formula {
    pub(crate) fn compile(source: &str) -> Result<Self, String> {
        let parsed = parser::parse_formula(source)?;
        let Expr::Func(name, args) = &parsed.expr else {
            return Err("expected a single math:eval(...) call".into());
        };
        if name != "math:eval" || args.len() != 1 {
            return Err("expected one numeric expression".into());
        }
        Ok(Self {
            source: parsed.src,
            body: Term::compile(&args[0])?,
        })
    }

    pub(crate) fn evaluate(&self, value: &Value) -> Value {
        if value.is_null() {
            return Value::Null;
        }
        self.body
            .eval(&|field| field.read(value).map(Cow::Borrowed))
            .map_or(Value::Null, Value::Float)
    }

    // Read just the requested fields of JSON records, without copying unrelated subtrees.
    pub(crate) fn evaluate_node<D: Dom>(&self, dom: &D, node: &D::Node) -> Value {
        if dom.node_is_null(node) {
            return Value::Null;
        }
        self.body
            .eval(&|field| {
                let value = match field {
                    Input::Current => dom.to_value(node),
                    Input::Field(key) => dom.to_value(&dom.key(node, key).ok()??),
                };
                Some(Cow::Owned(value))
            })
            .map_or(Value::Null, Value::Float)
    }
}

impl Input {
    fn compile(expr: &Expr) -> Result<Self, String> {
        if let Expr::Path {
            start: Start::Context,
            steps,
        } = expr
        {
            if let [Step { axis, test, preds }] = steps.as_slice() {
                match (axis, test) {
                    (Axis::SelfAxis, Test::Node) if preds.is_empty() => return Ok(Self::Current),
                    (Axis::Child, Test::Name(key)) if preds.is_empty() => {
                        return Ok(Self::Field(key.clone()))
                    }
                    _ => {}
                }
            }
        }
        Err("expected '.' or a field name".into())
    }

    fn read<'a>(&self, value: &'a Value) -> Option<&'a Value> {
        match (self, value) {
            (Self::Current, _) => Some(value),
            (Self::Field(key), Value::Map(row)) => row.get(key),
            _ => None,
        }
    }
}

fn number(value: &Value) -> Option<f64> {
    match value {
        Value::Int(i) => Some(*i as f64),
        Value::Float(f) if f.is_finite() => Some(*f),
        _ => None,
    }
}

impl Term {
    fn compile(expr: &Expr) -> Result<Self, String> {
        let nested = |child| Self::compile(child).map(Box::new);
        Ok(match expr {
            Expr::Number(n) if n.is_finite() => Self::Constant(*n),
            Expr::Path { .. } => Self::Input(Input::compile(expr)?),
            Expr::Neg(x) => Self::Unary(|x| -x, nested(x)?),
            Expr::Binary(op, a, b) => {
                let calculate: fn(f64, f64) -> f64 = match op {
                    BinOp::Add => |a, b| a + b,
                    BinOp::Sub => |a, b| a - b,
                    BinOp::Mul => |a, b| a * b,
                    BinOp::Div => |a, b| a / b,
                    BinOp::Mod => |a, b| a % b,
                    _ => return Err("only numeric operators are allowed".into()),
                };
                Self::Binary(calculate, nested(a)?, nested(b)?)
            }
            Expr::Func(name, args) => match (name.as_str(), args.as_slice()) {
                ("abs", [x]) => Self::Unary(f64::abs, nested(x)?),
                ("sqrt", [x]) => Self::Unary(f64::sqrt, nested(x)?),
                ("floor", [x]) => Self::Unary(f64::floor, nested(x)?),
                ("ceiling", [x]) => Self::Unary(f64::ceil, nested(x)?),
                ("round", [x]) => Self::Unary(super::xpath_round, nested(x)?),
                ("pow", [x, y]) => Self::Binary(f64::powf, nested(x)?, nested(y)?),
                ("sum", [x]) => Self::Aggregate(Reduction::Sum, Input::compile(x)?),
                ("count", [x]) => Self::Aggregate(Reduction::Count, Input::compile(x)?),
                ("min", [x]) => Self::Aggregate(Reduction::Min, Input::compile(x)?),
                ("max", [x]) => Self::Aggregate(Reduction::Max, Input::compile(x)?),
                ("mean", [x]) => Self::Aggregate(Reduction::Mean, Input::compile(x)?),
                ("stddev", [x]) => Self::Aggregate(Reduction::Stddev, Input::compile(x)?),
                _ => return Err(format!("unsupported function or arity: {name}/{}", args.len())),
            },
            _ => return Err("expected a finite number, field or calculation".into()),
        })
    }

    fn eval<'a>(&self, input: &impl Fn(&Input) -> Option<Cow<'a, Value>>) -> Option<f64> {
        let n = match self {
            Self::Constant(n) => *n,
            Self::Input(field) => number(input(field)?.as_ref())?,
            Self::Unary(f, x) => f(x.eval(input)?),
            Self::Binary(f, x, y) => f(x.eval(input)?, y.eval(input)?),
            Self::Aggregate(op, field) => {
                let values = input(field)?;
                let Value::List(items) = values.as_ref() else {
                    return None;
                };
                op.reduce(items)?
            }
        };
        n.is_finite().then_some(n)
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
