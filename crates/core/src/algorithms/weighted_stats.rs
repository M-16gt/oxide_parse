use crate::value::Value;

fn number(field: Option<&Value>) -> Option<f64> {
    match field? {
        Value::Int(i) => Some(*i as f64),
        Value::Float(x) if x.is_finite() => Some(*x),
        _ => None,
    }
}

// Error-free TwoSum for a finite result. The residual matters when the mean
// lies between adjacent floats and the next observation is very close to it.
fn add_with_residual(a: f64, b: f64) -> (f64, f64) {
    let sum = a + b;
    let rounded_b = sum - a;
    (sum, (a - (sum - rounded_b)) + (b - rounded_b))
}

/// Weighted population statistics in one pass, with constant auxiliary space.
pub(super) fn run(input: &Value) -> Value {
    let Value::List(rows) = input else {
        return Value::Null;
    };
    let (mut mean, mut stddev, mut total) = (0.0_f64, 0.0_f64, 0.0_f64);
    let mut residual = 0.0;
    for row in rows {
        let Value::Map(fields) = row else {
            return Value::Null;
        };
        let Some(x) = number(fields.get("value")) else {
            return Value::Null;
        };
        let Some(w) = number(fields.get("weight")) else {
            return Value::Null;
        };
        if w < 0.0 {
            return Value::Null;
        }
        if w == 0.0 {
            continue;
        }
        if total == 0.0 {
            mean = x;
            total = w;
            continue;
        }

        let next = total + w;
        if !next.is_finite() {
            return Value::Null;
        }
        let (p, q) = (total / next, w / next);
        let delta = (x - mean) - residual;
        // Weighted Welford update: variance' = p * variance + p * q * delta².
        // Keep its square root to avoid squaring large or tiny observations.
        let cross = if p * q < f64::MIN_POSITIVE {
            // The smaller fraction can underflow before its square root is taken.
            total.min(w).sqrt() / next.sqrt()
        } else {
            (p * q).sqrt()
        };
        let shift = if delta.is_finite() {
            delta * cross
        } else {
            x * cross - mean * cross
        };
        let scale = if p < f64::MIN_POSITIVE { cross } else { p.sqrt() };
        stddev = (scale * stddev).hypot(shift);
        // Anchor the update at the larger weight to retain small corrections.
        (mean, residual) = if p < f64::MIN_POSITIVE {
            add_with_residual(x, -shift * cross)
        } else if q < f64::MIN_POSITIVE {
            add_with_residual(mean, residual + shift * cross)
        } else if !delta.is_finite() {
            add_with_residual(mean * p, x * q)
        } else if total >= w {
            add_with_residual(mean, residual + delta * q)
        } else {
            add_with_residual(x, -delta * p)
        };
        total = next;
    }
    if total == 0.0 || !mean.is_finite() || !stddev.is_finite() {
        return Value::Null;
    }
    Value::Map(indexmap::indexmap! {
        "mean".to_owned() => Value::Float(mean),
        "stddev".to_owned() => Value::Float(stddev),
        "weight".to_owned() => Value::Float(total),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn row(x: f64, w: f64) -> Value {
        Value::Map(indexmap::indexmap! {
            "value".to_owned() => Value::Float(x),
            "weight".to_owned() => Value::Float(w),
        })
    }

    #[test]
    fn uses_population_variance_and_skips_zero_weight() {
        let input = Value::from_json(json!([
            {"value": 1, "weight": 1}, {"value": 3.0, "weight": 3}, {"value": 999, "weight": 0}
        ]));
        assert_eq!(
            run(&input).to_json(),
            json!({"mean": 2.5, "stddev": 0.75_f64.sqrt(), "weight": 4.0})
        );
        let single = Value::List(vec![row(2.0, 0.25)]);
        assert_eq!(
            run(&single).to_json(),
            json!({"mean": 2.0, "stddev": 0.0, "weight": 0.25})
        );
        let three = Value::List(vec![row(1.0, 0.5), row(5.0, 0.5), row(3.0, 1.0)]);
        let result = run(&three).to_json();
        assert_eq!(result["mean"], 3.0);
        assert!((result["stddev"].as_f64().unwrap() - 2.0_f64.sqrt()).abs() < 1e-14);
    }

    #[test]
    fn stable_with_a_large_offset_and_extreme_values() {
        let big = 2.0_f64.powi(53);
        let close = Value::List(vec![row(big, 1.0), row(big + 2.0, 1.0), row(big + 4.0, 1.0)]);
        let stats = run(&close).to_json();
        assert_eq!(stats["mean"], big + 2.0);
        assert!((stats["stddev"].as_f64().unwrap() - (8.0_f64 / 3.0).sqrt()).abs() < 1e-14);
        let base = 1.0e12;
        let input = Value::List(vec![row(base, 1.0), row(base + 4.0, 1.0)]);
        assert_eq!(
            run(&input).to_json(),
            json!({"mean": base + 2.0, "stddev": 2.0, "weight": 2.0})
        );
        let opposite = Value::List(vec![row(-f64::MAX, 1.0), row(f64::MAX, 1.0)]);
        assert_eq!(
            run(&opposite).to_json(),
            json!({"mean": 0.0, "stddev": f64::MAX, "weight": 2.0})
        );
        let extreme = Value::List(vec![row(1.0e300, 1.0e-300), row(0.0, 1.0e300)]);
        let result = run(&extreme).to_json();
        assert!((result["stddev"].as_f64().unwrap() - 1.0).abs() < 1e-14);
        assert!((result["mean"].as_f64().unwrap() / 1e-300 - 1.0).abs() < 1e-14);
    }

    #[test]
    fn rejects_invalid_rows_and_invalid_total_weight() {
        for bad in [
            Value::Null,
            Value::List(vec![]),
            Value::List(vec![row(1.0, 0.0)]),
            Value::List(vec![row(1.0, f64::MAX), row(1.0, f64::MAX)]),
            Value::from_json(json!([{"weight": 1}])),
            Value::from_json(json!([{"value": 1}])),
            Value::from_json(json!([{"value": "1", "weight": 1}])),
            Value::from_json(json!([{"value": 1, "weight": true}])),
        ] {
            assert_eq!(run(&bad), Value::Null);
        }
        for bad_row in [
            Value::Null,
            row(f64::NAN, 0.0),
            row(1.0, f64::INFINITY),
            row(1.0, -1.0),
        ] {
            assert_eq!(run(&Value::List(vec![row(4.0, 3.0), bad_row])), Value::Null);
        }
    }
}
