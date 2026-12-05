"""Report Criterion confidence intervals and optionally enforce a regression threshold."""

from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path


def render_report(criterion_dir: Path, max_regression: float | None, lang: str = "en") -> tuple[str, list[str]]:
    measurements = sorted(criterion_dir.glob("**/new/estimates.json"))
    if not measurements:
        raise ValueError("no Criterion measurements found")

    if lang == "ru":
        lines = [
            "# Бенчмарк Criterion для Oxide Parse",
            "",
            f"Платформа {platform.system()} {platform.release()} ({platform.machine()}).",
            "",
            "Время одной итерации. Строки внутри каждой группы отсортированы по алфавиту.",
            "Для групп с пересекающимися интервалами порядок не выводится.",
            "",
        ]
        early_exit_label = "Ранний выход (режим без полного разбора)"
        table_header = "| Сценарий | Медиана (мкс) | 95% ДИ (мкс) | Изменение среднего [95% ДИ] |"
        gate_heading = "## Порог регрессии"
    else:
        lines = [
            "# Oxide Parse Criterion benchmark",
            "",
            f"Platform {platform.system()} {platform.release()} ({platform.machine()}).",
            "",
            "Time per iteration. Rows are alphabetical within each group.",
            "Groups with overlapping intervals have no inferred ordering.",
            "",
        ]
        early_exit_label = "Early exit (mode without full parsing)"
        table_header = "| Scenario | Median (µs) | 95% CI (µs) | Mean change [95% CI] |"
        gate_heading = "## Regression gate"

    failures = []
    group = None
    for file in measurements:
        name = file.parent.parent.relative_to(criterion_dir).as_posix()
        category, _, scenario = name.partition("/")
        if category != group:
            if group is not None:
                lines.append("")
            group = category
            label = early_exit_label if group == "early_exit_without_full_parse" else group
            lines.extend([f"## {label}", "", table_header, "| --- | ---: | ---: | ---: |"])
        median = json.loads(file.read_text(encoding="utf-8"))["median"]
        interval = median["confidence_interval"]
        change = "—"
        if max_regression is not None:
            change_path = file.parent.parent / "change" / "estimates.json"
            if change_path.is_file():
                mean = json.loads(change_path.read_text(encoding="utf-8"))["mean"]
                relative = mean["confidence_interval"]
                low, high = relative["lower_bound"], relative["upper_bound"]
                change = f"{mean['point_estimate']:+.1%} [{low:+.1%}, {high:+.1%}]"
                if low > max_regression:
                    failures.append(
                        f"{name}: нижняя граница {low:+.1%} превышает {max_regression:+.1%}"
                        if lang == "ru"
                        else f"{name}: lower bound {low:+.1%} exceeds {max_regression:+.1%}"
                    )
            else:
                failures.append(
                    f"{name}: отсутствует сравнение с базовой версией"
                    if lang == "ru"
                    else f"{name}: missing baseline comparison"
                )
        lines.append(
            f"| {scenario} | {median['point_estimate'] / 1000:.3f} | "
            f"[{interval['lower_bound'] / 1000:.3f}, {interval['upper_bound'] / 1000:.3f}] | {change} |"
        )
    if failures:
        lines.extend(["", gate_heading, "", *[f"- {failure}" for failure in failures]])
    return "\n".join(lines) + "\n", failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("criterion_dir", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--output-ru", type=Path, help="Optional path for Russian Markdown report")
    parser.add_argument("--no-ru", action="store_true", help="Skip generating the Russian .ru.md mirror")
    parser.add_argument("--max-regression", type=float, help="Maximum slowdown fraction allowed in CI")
    args = parser.parse_args()
    try:
        en_text, failures = render_report(args.criterion_dir, args.max_regression, lang="en")
    except ValueError as exc:
        parser.error(str(exc))

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(en_text, encoding="utf-8")
    if not args.no_ru:
        ru_path = args.output_ru or args.output.with_name(f"{args.output.stem}.ru{args.output.suffix}")
        ru_text, _ = render_report(args.criterion_dir, args.max_regression, lang="ru")
        ru_path.parent.mkdir(parents=True, exist_ok=True)
        ru_path.write_text(ru_text, encoding="utf-8")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
