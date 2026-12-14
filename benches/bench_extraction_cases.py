"""Independent stage benchmark for OP-03 / OP-04 / OP-05 / OP-01 (correctness-gated, paired 95% CI).

Run:
    python benches/bench_extraction_cases.py --quick
    python benches/bench_extraction_cases.py --out bench_9_1_6.json
"""
from __future__ import annotations

import argparse
import base64
import json
import pathlib
import platform
import random
import statistics
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from oxide_parse import T, compile
from oxide_parse.resilience import DataContract, FieldSpec, SmartPlan


def paired_delta_ci(
    baseline: Sequence[float],
    candidate: Sequence[float],
    *,
    n_boot: int = 1000,
    seed: int = 42,
) -> Tuple[float, float, float, str]:
    """Return `(median_delta, ci_low, ci_high, verdict)` on paired differences `baseline - candidate`."""
    if len(baseline) != len(candidate) or not baseline:
        raise ValueError("paired series must be equal length and non-empty")
    deltas = [float(b) - float(c) for b, c in zip(baseline, candidate)]
    med = float(statistics.median(deltas))
    rng = random.Random(seed)
    n = len(deltas)
    boot_meds = sorted(statistics.median(deltas[rng.randrange(n)] for _ in range(n)) for _ in range(n_boot))
    lo = float(boot_meds[max(0, int(0.025 * (n_boot - 1)))])
    hi = float(boot_meds[min(n_boot - 1, int(0.975 * (n_boot - 1)))])
    if lo <= 0.0 <= hi:
        verdict = "tie"
    elif lo > 0.0:
        verdict = "faster"
    else:
        verdict = "slower"
    return med, lo, hi, verdict


def make_cards_html(total: int, *, hidden_pct: int = 0) -> Tuple[str, List[str]]:
    parts = ["<style>.hidden { display: none; }</style>"]
    expected_visible: List[str] = []
    for i in range(total):
        code = f"BK-{i:05d}"
        is_hidden = hidden_pct > 0 and (i % 2 == 1)
        cls = ' class="hidden"' if is_hidden else ""
        parts.append(f'<button{cls} onclick="openBook(\'{code}\')">{code}</button>')
        if not is_hidden:
            expected_visible.append(code)
    return "".join(parts), expected_visible


def make_b64_html(target_bytes: int) -> Tuple[str, str]:
    item = "<p>Item</p>"
    reps = max(1, (target_bytes - 32) // len(item))
    inner = "<h2>Title</h2>" + (item * reps)
    encoded = base64.b64encode(inner.encode("utf-8")).decode("ascii")
    return f'<div data-html="{encoded}"></div>', "Title"


def measure_group(
    stages: Sequence[Tuple[str, Callable[[], Any]]],
    expected: Any,
    *,
    repeats: int,
    iters: int,
) -> List[Dict[str, Any]]:
    """Validate before timing, then alternate AB/BA order within matched rounds."""
    results: List[Dict[str, Any]] = []
    active: List[Tuple[Callable[[], Any], List[float]]] = []
    for name, fn in stages:
        if fn() != expected:
            results.append({"stage": name, "correct": False, "error": "output mismatch", "median_us": None})
            continue
        series: List[float] = []
        active.append((fn, series))
        results.append({"stage": name, "correct": True, "repeats": repeats, "iters": iters, "series_us": series})
    for index in range(repeats):
        for fn, series in (active if index % 2 == 0 else reversed(active)):
            t0 = time.perf_counter()
            for _ in range(iters):
                fn()
            series.append((time.perf_counter() - t0) * 1e6 / iters)
    for result in results:
        if result["correct"]:
            result["median_us"] = round(float(statistics.median(result["series_us"])), 3)
    return results


def measure_stage(
    name: str, fn: Callable[[], Any], expected: Any, *, repeats: int, iters: int
) -> Dict[str, Any]:
    return measure_group([(name, fn)], expected, repeats=repeats, iters=iters)[0]


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Oxide Parse 9.1.6 correctness-gated stage benchmark")
    ap.add_argument("--quick", action="store_true", help="Run reduced matrix for fast verification")
    ap.add_argument("--out", type=str, default=None, help="Optional output JSON report path")
    args = ap.parse_args(argv)

    card_sizes = (4, 100) if args.quick else (4, 100, 1000, 10000)
    decode_kibs = (1, 32) if args.quick else (1, 32, 256)
    repeats = 6 if args.quick else 8

    results: List[Dict[str, Any]] = []
    for n_cards in card_sizes:
        iters = max(20, 3000 // max(1, n_cards // 4))
        for hidden_pct in (0, 50):
            html, exp_vis = make_cards_html(n_cards, hidden_pct=hidden_pct)
            exp_all = [f"BK-{i:05d}" for i in range(n_cards)]

            p_regex = compile(T.css("button").map(T.attr("onclick").regex(r"openBook\('([^']+)'\)", 1)), backend="lite")
            p_jscall = compile(T.css("button").map(T.attr("onclick").js_call().arg(0)), backend="lite")
            p_vis = compile(T.css("button").visible().map(T.attr("onclick").js_call().arg(0)), backend="lite")

            r_reg, r_jsc = measure_group(
                [
                    (f"lite_regex_n{n_cards}_h{hidden_pct}", lambda: p_regex.extract(html)),
                    (f"lite_jscall_n{n_cards}_h{hidden_pct}", lambda: p_jscall.extract(html)),
                ],
                exp_all, repeats=repeats, iters=iters,
            )
            r_vis = measure_stage(f"lite_visible_n{n_cards}_h{hidden_pct}", lambda: p_vis.extract(html), exp_vis, repeats=repeats, iters=iters)
            if r_reg["correct"] and r_jsc["correct"]:
                med, lo, hi, verdict = paired_delta_ci(r_reg["series_us"], r_jsc["series_us"])
                r_jsc["delta_vs_regex_us"] = {"median": round(med, 3), "ci95": [round(lo, 3), round(hi, 3)], "verdict": verdict}
            results.extend([r_reg, r_jsc, r_vis])

    for kib in decode_kibs:
        iters = 200 if args.quick else 1000
        doc, exp_h2 = make_b64_html(kib * 1024)
        p_b64 = compile(T.css("div").attr("data-html").base64_decode().parse_html(T.css("h2").text()), backend="lite")
        results.append(measure_stage(f"base64_parse_html_{kib}k", lambda: p_b64.extract(doc), exp_h2, repeats=repeats, iters=iters))

    sp_diag = SmartPlan({"title": T.css("h1").text()}, contract=DataContract(kind="object", fields={"title": FieldSpec(type="string", required=True)}))
    stub = '<html lang="en"><title>Gate</title><body><div id="__next"></div>Loading...</body></html>'
    diag_rep = measure_stage("smartplan_diagnose", lambda: sp_diag.diagnose(stub).diagnostic_data["title"], "Gate", repeats=repeats, iters=200)
    results.append(diag_rep)

    try:
        git_rev = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        git_rev = "unknown"

    report = {
        "revision": git_rev,
        "pair_order": "AB/BA",
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "stages": results,
    }
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    for r in results:
        print(f"{r['stage']}: ok={r['correct']} median_us={r['median_us']}")
    return 0 if all(r["correct"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
