"""Report Criterion confidence intervals and optionally enforce a regression threshold."""

import argparse
import json
import platform
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("criterion_dir", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-regression", type=float, help="Maximum slowdown fraction allowed in CI")
    args = parser.parse_args()
    measurements = sorted(args.criterion_dir.glob("**/new/estimates.json"))
    if not measurements:
        parser.error("no Criterion measurements found")

    lines = ["# Oxide Parse Criterion benchmark", "",
             f"Platform {platform.system()} {platform.release()} ({platform.machine()}).", "",
             "Time per iteration. Rows are alphabetical within each group.",
             "Groups with overlapping intervals have no inferred ordering.", ""]
    failures = []
    group = None
    for file in measurements:
        name = file.parent.parent.relative_to(args.criterion_dir).as_posix()
        category, _, scenario = name.partition("/")
        if category != group:
            if group is not None:
                lines.append("")
            group = category
            label = "Early exit (режим без полного разбора)" if group == "early_exit_without_full_parse" else group
            lines.extend([f"## {label}", "", "| Scenario | Median (µs) | 95% CI (µs) | Mean change [95% CI] |",
                          "| --- | ---: | ---: | ---: |"])
        median = json.loads(file.read_text(encoding="utf-8"))["median"]
        interval = median["confidence_interval"]
        change = "—"
        if args.max_regression is not None:
            change_path = file.parent.parent / "change" / "estimates.json"
            if change_path.is_file():
                mean = json.loads(change_path.read_text(encoding="utf-8"))["mean"]
                relative = mean["confidence_interval"]
                low, high = relative["lower_bound"], relative["upper_bound"]
                change = f"{mean['point_estimate']:+.1%} [{low:+.1%}, {high:+.1%}]"
                if low > args.max_regression:
                    failures.append(f"{name}: lower bound {low:+.1%} exceeds {args.max_regression:+.1%}")
            else:
                failures.append(f"{name}: missing baseline comparison")
        lines.append(f"| {scenario} | {median['point_estimate'] / 1000:.3f} | "
                     f"[{interval['lower_bound'] / 1000:.3f}, {interval['upper_bound'] / 1000:.3f}] | {change} |")
    if failures:
        lines.extend(["", "## Regression gate", "", *[f"- {failure}" for failure in failures]])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
