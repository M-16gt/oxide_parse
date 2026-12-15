"""Runs the Python examples of README.md and docs/guide/*.md, so that the documentation cannot drift from the API.

Rules (also in docs/index.md):
* every ```python block of a file runs in order, in one namespace per file (a later block may use `html`, `plan`...);
* a block that contains `# skip-doctest` is not run (async code, real network, pseudo-code);
* if a ```text block follows a python block directly (only blank lines between them), it is the expected stdout of
  that block and is compared line by line (trailing spaces ignored).
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
FILES = [
    ROOT / "README.md",
    ROOT / "README.ru.md",
    ROOT / "docs" / "index.md",
    ROOT / "docs" / "ru" / "index.md",
    ROOT / "docs" / "reference" / "boundaries.md",
    ROOT / "docs" / "ru" / "reference" / "boundaries.md",
    *sorted((ROOT / "docs" / "guide").glob("*.md")),
    *sorted((ROOT / "docs" / "ru" / "guide").glob("*.md")),
    *sorted(p for p in (ROOT / "docs" / "tutorial").glob("*.md") if p.name != "index.md"),
    *sorted(p for p in (ROOT / "docs" / "ru" / "tutorial").glob("*.md") if p.name != "index.md"),
    *sorted(p for p in (ROOT / "docs" / "recipes").glob("*.md") if p.name != "index.md"),
    *sorted(p for p in (ROOT / "docs" / "ru" / "recipes").glob("*.md") if p.name != "index.md"),
]
FENCE = re.compile(r"^```([\w-]*)[^\n]*\n(.*?)^```[ \t]*$", re.S | re.M)
SNIPPET_LINE = re.compile(r'^[ \t]*--8<--\s+"([^"]+)"[ \t]*$', re.M)
MD_LINK = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
CYRILLIC = re.compile(r"[\u0400-\u04FF]")

STANDALONE_RU_PAIRS = [
    ("README.md", "README.ru.md"),
    ("CONTRIBUTING.md", "CONTRIBUTING.ru.md"),
    ("CHANGELOG.md", "CHANGELOG.ru.md"),
    ("SECURITY.md", "SECURITY.ru.md"),
    ("CODE_OF_CONDUCT.md", "CODE_OF_CONDUCT.ru.md"),
    ("CLAUDE.md", "CLAUDE.ru.md"),
    ("fuzz/README.md", "fuzz/README.ru.md"),
    ("crates/core/benches/corpus/README.md", "crates/core/benches/corpus/README.ru.md"),
    ("benches/suite_v7/README_BENCHMARKS.md", "benches/suite_v7/README_BENCHMARKS.ru.md"),
]

EXPECTED_DOC_FILES = [
    "README.md",
    "CONTRIBUTING.md",
    "CHANGELOG.md",
    "CLAUDE.md",
    "llms.txt",
    "llms-full.txt",
    "docs/index.md",
    "docs/tutorial/index.md",
    "docs/tutorial/01_catalog_cards.md",
    "docs/tutorial/02_category_pagination.md",
    "docs/tutorial/03_book_details.md",
    "docs/tutorial/04_real_world_errors.md",
    "docs/tutorial/05_complete_parser.md",
    "docs/recipes/index.md",
    "docs/recipes/01_cards_tables_and_prices.md",
    "docs/recipes/02_json_apis_and_xml.md",
    "docs/recipes/03_javascript_and_browser.md",
    "docs/recipes/04_rag_adaptive_pdf_and_resilience.md",
    "docs/guide/01_quickstart.md",
    "docs/guide/02_dsl_cheatsheet.md",
    "docs/guide/03_choosing_engine.md",
    "docs/guide/04_hybrid_html_json.md",
    "docs/guide/05_adaptive_and_repair.md",
    "docs/guide/06_follow_and_crawling.md",
    "docs/guide/07_llm_rag_markdown.md",
    "docs/ai/prompt_generate_schema.md",
    "docs/ai/prompt_migrate.md",
    "docs/ai/prompt_self_healing.md",
    "docs/reference/python_api.md",
    "docs/reference/ir_spec.md",
    "docs/reference/selectors_and_xpath.md",
    "docs/reference/boundaries.md",
    "docs/reference/cli.md",
    "docs/architecture/overview.md",
    "docs/architecture/conformance.md",
    "docs/architecture/benchmarks.md",
    "docs/architecture/publishing.md",
    "docs/architecture/commit_standard.md",
    "docs/archive/audit_v7_v8.md",
]


def _expand_snippets(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        rel = match.group(1)
        snippet_path = ROOT / "docs" / rel
        assert snippet_path.is_file(), f"missing docs snippet: docs/{rel}"
        return snippet_path.read_text(encoding="utf-8").rstrip("\n")

    return SNIPPET_LINE.sub(repl, text)


def blocks(text: str):
    """(lang, code, gap_before) for every fenced block; `gap_before` is the text since the previous block."""
    out, pos = [], 0
    for m in FENCE.finditer(text):
        out.append((m.group(1).lower(), _expand_snippets(m.group(2)), text[pos:m.start()]))
        pos = m.end()
    return out


def norm(s: str) -> list:
    return [line.rstrip() for line in s.strip("\n").splitlines()]


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(ROOT)).replace("\\", "/"))
def test_examples_run(path: pathlib.Path):
    pytest.importorskip("oxide_parse._core")
    items = blocks(path.read_text(encoding="utf-8"))
    ns: dict = {"__name__": "__docs__"}
    ran = 0
    for i, (lang, code, _gap) in enumerate(items):
        if lang != "python" or "# skip-doctest" in code:
            continue
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                exec(compile(code, f"{path.name}[block {i}]", "exec"), ns)
        except Exception as e:  # pragma: no cover - the message is the point
            pytest.fail(f"{path.name}, block {i} failed: {type(e).__name__}: {e}\n---\n{code}")
        ran += 1
        if i + 1 < len(items):
            nlang, ncode, ngap = items[i + 1]
            if nlang == "text" and not ngap.strip():
                assert norm(out.getvalue()) == norm(ncode), f"{path.name}, block {i}: output differs from the text block"
    assert ran, f"{path.name}: no runnable python blocks"


def _strip_fences(text: str) -> str:
    return FENCE.sub("", text)


def _heading_levels(text: str) -> list[int]:
    return [len(m.group(1)) for m in re.finditer(r"^(#{1,6})\s+", _strip_fences(text), re.M)]


def _fence_langs(text: str) -> list[str]:
    return [lang for lang, _, _ in blocks(text)]


def _table_line_count(text: str) -> int:
    return sum(1 for line in _strip_fences(text).splitlines() if re.match(r"^\s*\|.*\|\s*$", line))


def _assert_structural_parity(en_path: pathlib.Path, ru_path: pathlib.Path) -> None:
    en_txt = en_path.read_text(encoding="utf-8")
    ru_txt = ru_path.read_text(encoding="utf-8")
    rel_en = en_path.relative_to(ROOT).as_posix()
    rel_ru = ru_path.relative_to(ROOT).as_posix()
    assert CYRILLIC.search(ru_txt), f"{rel_ru}: expected Russian Cyrillic text"
    assert _heading_levels(en_txt) == _heading_levels(ru_txt), f"heading mismatch: {rel_en} vs {rel_ru}"
    assert _fence_langs(en_txt) == _fence_langs(ru_txt), f"fenced block mismatch: {rel_en} vs {rel_ru}"
    assert _table_line_count(en_txt) == _table_line_count(ru_txt), f"table line count mismatch: {rel_en} vs {rel_ru}"
    assert SNIPPET_LINE.findall(en_txt) == SNIPPET_LINE.findall(ru_txt), f"snippet mismatch: {rel_en} vs {rel_ru}"


def test_readme_length_limit():
    for rel in ("README.md", "README.ru.md"):
        lines = (ROOT / rel).read_text(encoding="utf-8").splitlines()
        assert len(lines) <= 280, f"{rel} has {len(lines)} lines (limit: 280)"


def test_docs_tree_complete():
    missing = [rel for rel in EXPECTED_DOC_FILES if not (ROOT / rel).is_file()]
    assert not missing, f"missing documentation files: {missing}"


def test_relative_markdown_links():
    doc_files = [
        ROOT / "README.md",
        ROOT / "README.ru.md",
        ROOT / "CONTRIBUTING.md",
        ROOT / "CONTRIBUTING.ru.md",
        ROOT / "SECURITY.md",
        ROOT / "SECURITY.ru.md",
        ROOT / "CODE_OF_CONDUCT.md",
        ROOT / "CODE_OF_CONDUCT.ru.md",
        ROOT / "CLAUDE.md",
        ROOT / "CLAUDE.ru.md",
        ROOT / "fuzz" / "README.md",
        ROOT / "fuzz" / "README.ru.md",
        ROOT / "crates" / "core" / "benches" / "corpus" / "README.md",
        ROOT / "crates" / "core" / "benches" / "corpus" / "README.ru.md",
        ROOT / "benches" / "suite_v7" / "README_BENCHMARKS.md",
        ROOT / "benches" / "suite_v7" / "README_BENCHMARKS.ru.md",
        *sorted((ROOT / "docs").rglob("*.md")),
        *sorted((ROOT / "benchmarks").rglob("*.md")),
    ]
    broken = []
    for doc in doc_files:
        text = FENCE.sub("", doc.read_text(encoding="utf-8"))
        text = re.sub(r"`[^`\n]+`", "", text)
        for target in MD_LINK.findall(text):
            target = target.strip().split("#", 1)[0]
            if not target or target.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (doc.parent / target).resolve()
            if not resolved.exists():
                broken.append(f"{doc.relative_to(ROOT)} -> {target}")
    assert not broken, f"broken relative markdown links: {broken}"


def test_llms_txt_up_to_date():
    llms = ROOT / "llms.txt"
    assert llms.exists()
    assert len(llms.read_bytes()) <= 4096, "llms.txt exceeds 4096 bytes"
    res = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "build_llms_txt.py"), "--check"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert res.returncode == 0, res.stderr or res.stdout


def test_docs_and_llms_are_english_only():
    targets = [
        ROOT / "README.md",
        ROOT / "CONTRIBUTING.md",
        ROOT / "SECURITY.md",
        ROOT / "CODE_OF_CONDUCT.md",
        ROOT / "CHANGELOG.md",
        ROOT / "CLAUDE.md",
        ROOT / "llms.txt",
        ROOT / "llms-full.txt",
        ROOT / "fuzz" / "README.md",
        ROOT / "crates" / "core" / "benches" / "corpus" / "README.md",
        ROOT / "benches" / "suite_v7" / "README_BENCHMARKS.md",
        *sorted(p for p in (ROOT / "docs").rglob("*.md") if "archive" not in p.parts and "ru" not in p.parts),
        *sorted(p for p in (ROOT / "benchmarks").rglob("*.md") if not p.name.endswith(".ru.md")),
    ]
    hits = []
    for path in targets:
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if CYRILLIC.search(line):
                hits.append(f"{path.relative_to(ROOT)}:{lineno}: {line.strip()}")
                break
    assert not hits, f"non-English Cyrillic text found in docs: {hits}"


@pytest.mark.parametrize("directory", ["docs", "docs/ru"])
def test_ir_reference_covers_operation_tables(directory):
    from oxide_parse import ir_spec

    text = (ROOT / directory / "reference" / "ir_spec.md").read_text(encoding="utf-8")
    units, scalars, expressions, structs = text.split("### ")[1:5]
    for name in ir_spec.UNIT_OPS:
        assert f'`"{name}"`' in units
    for name in (*ir_spec.STR_OPS, *ir_spec.UINT_OPS):
        assert f"| `{name}` |" in scalars
    for name in (*ir_spec.EXPR_OPS, *ir_spec.EXPRLIST_OPS):
        assert f"`{name}`" in expressions
    rows = dict(re.findall(r"^\| `(\w+)` \| (.*) \|$", structs, re.MULTILINE))
    for name, fields in ir_spec.STRUCT_OPS.items():
        assert name in rows
        documented = dict(re.findall(r"`(\w+)([?*]):", rows[name]))
        assert documented == {key: "*" if required else "?" for key, (_, required) in fields.items()}, name


def test_ru_docs_mirror_and_structural_parity():
    docs_root = ROOT / "docs"
    ru_root = docs_root / "ru"
    en_docs = {p.relative_to(docs_root): p for p in docs_root.rglob("*.md") if "ru" not in p.parts}
    ru_docs = {p.relative_to(ru_root): p for p in ru_root.rglob("*.md")}

    missing_ru = sorted(rel.as_posix() for rel in en_docs.keys() - ru_docs.keys())
    extra_ru = sorted(rel.as_posix() for rel in ru_docs.keys() - en_docs.keys())
    assert not missing_ru, f"missing Russian doc mirrors: {missing_ru}"
    assert not extra_ru, f"unexpected orphan files in docs/ru/: {extra_ru}"

    for rel in sorted(en_docs):
        _assert_structural_parity(en_docs[rel], ru_docs[rel])
    for en_rel, ru_rel in STANDALONE_RU_PAIRS:
        en_p, ru_p = ROOT / en_rel, ROOT / ru_rel
        assert en_p.is_file() and ru_p.is_file(), f"missing pair: {en_rel} / {ru_rel}"
        _assert_structural_parity(en_p, ru_p)


def test_benchmarks_bilingual_parity():
    bench_root = ROOT / "benchmarks"
    en_reports = sorted(p for p in bench_root.rglob("*.md") if not p.name.endswith(".ru.md"))
    ru_reports = {p for p in bench_root.rglob("*.ru.md")}
    assert (bench_root / "README.md").is_file()
    assert (bench_root / "2026-11-28-author-windows" / "REPORT.md").is_file()

    expected_ru = set()
    for en_path in en_reports:
        ru_path = en_path.with_name(f"{en_path.stem}.ru.md")
        assert ru_path.is_file(), f"missing Russian benchmark report: {ru_path.relative_to(ROOT)}"
        expected_ru.add(ru_path)
        assert not CYRILLIC.search(en_path.read_text(encoding="utf-8")), f"Cyrillic in EN report: {en_path}"
        _assert_structural_parity(en_path, ru_path)

    orphan_ru = sorted(p.relative_to(ROOT).as_posix() for p in ru_reports - expected_ru)
    assert not orphan_ru, f"orphan .ru.md files in benchmarks/: {orphan_ru}"


def test_bilingual_benchmark_report_generators(tmp_path: pathlib.Path):
    # 1. Criterion report script outputs both REPORT.md (EN) and REPORT.ru.md (RU)
    crit_dir = tmp_path / "criterion"
    for rel in ("early_exit_without_full_parse/iterators", "full_saved_html/lite/iterators"):
        est = crit_dir / rel / "new" / "estimates.json"
        est.parent.mkdir(parents=True, exist_ok=True)
        est.write_text(
            json.dumps({"median": {"point_estimate": 4200.0, "confidence_interval": {"lower_bound": 4000.0, "upper_bound": 4400.0}}}),
            encoding="utf-8",
        )
    out_en = tmp_path / "out" / "REPORT.md"
    res = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "benchmark_report.py"), str(crit_dir), "--output", str(out_en)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert res.returncode == 0, res.stderr or res.stdout
    out_ru = out_en.with_name("REPORT.ru.md")
    assert out_en.is_file() and out_ru.is_file()
    en_txt = out_en.read_text(encoding="utf-8")
    ru_txt = out_ru.read_text(encoding="utf-8")
    assert not CYRILLIC.search(en_txt)
    assert CYRILLIC.search(ru_txt)
    assert _table_line_count(en_txt) == _table_line_count(ru_txt)

    # 2. suite_v7 report formatter generates matching EN and RU reports
    spec = importlib.util.spec_from_file_location("run_all_benchmarks", ROOT / "benches" / "suite_v7" / "run_all_benchmarks.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    suite_dir = str((ROOT / "benches" / "suite_v7").resolve())
    added = suite_dir not in sys.path
    if added:
        sys.path.insert(0, suite_dir)
    try:
        spec.loader.exec_module(mod)
    finally:
        if added and suite_dir in sys.path:
            sys.path.remove(suite_dir)

    meta = {
        "started_utc": "2026-12-05T00:00:00+00:00",
        "platform": "TestOS",
        "processor": "TestCPU",
        "cpu_count": 4,
        "python": "3.13.0",
        "repeat": 3,
        "cooldown_sec": 0.0,
        "libraries": {"oxide_parse": "9.1.2"},
        "skipped": {"selectolax [modest]": "Modest backend is deprecated since selectolax 1.0."},
        "errors": {},
    }
    sections = [
        {
            "scenario": "01_catalog_scaling",
            "n_products": 100,
            "noise": False,
            "bytes": 10240,
            "timings": {"oxide_parse [stream]": {"median_ms": 0.5}},
            "native_breakdown": {"stream": {"total_ms": 0.5, "rust_native_ms": 0.4, "difference_ms": 0.1}},
        },
        {
            "scenario": "02_early_exit",
            "label": "Early-Exit Test",
            "timings": {"oxide_parse [stream]": {"median_ms": 0.08, "min_ms": 0.07, "iqr_ms": 0.01, "max_ms": 0.09}},
        },
    ]
    suite_en = mod.format_markdown_report(meta, sections, lang="en")
    suite_ru = mod.format_markdown_report(meta, sections, lang="ru")
    assert not CYRILLIC.search(suite_en)
    assert CYRILLIC.search(suite_ru)
    assert _heading_levels(suite_en) == _heading_levels(suite_ru)
    assert _table_line_count(suite_en) == _table_line_count(suite_ru)


def test_public_docstrings_have_examples_and_doctests_pass():
    import doctest
    import importlib
    import inspect

    from oxide_parse import Expr, Plan, Session

    modules = [
        "oxide_parse",
        "oxide_parse.expr",
        "oxide_parse.formats",
        "oxide_parse.plan",
        "oxide_parse.crawl",
        "oxide_parse.decompile",
        "oxide_parse.migrate",
        "oxide_parse.resilience",
        "oxide_parse.routing",
        "oxide_parse.prompts",
        "oxide_parse.ir_spec",
        "oxide_parse.__main__",
    ]
    missing_doc = []
    missing_example = []
    for mod_name in modules:
        mod = importlib.import_module(mod_name)
        if not (mod.__doc__ and mod.__doc__.strip()):
            missing_doc.append(mod_name)
        for name, obj in inspect.getmembers(mod):
            if name.startswith("_") or getattr(obj, "__module__", None) != mod_name:
                continue
            doc = getattr(obj, "__doc__", None) or ""
            if not doc.strip():
                missing_doc.append(f"{mod_name}.{name}")
            elif inspect.isfunction(obj) and ("Examples:" not in doc or ">>>" not in doc):
                missing_example.append(f"{mod_name}.{name}")
    for cls in (Expr, Plan, Session):
        for name, member in vars(cls).items():
            if name.startswith("_") and name not in ("__init__", "__getitem__"):
                continue
            if isinstance(member, property):
                doc = member.__doc__ or ""
                target: object = member.fget
            elif isinstance(member, (classmethod, staticmethod)):
                fn = member.__func__
                doc = fn.__doc__ or ""
                target = fn
            elif callable(member):
                doc = member.__doc__ or ""
                target = member
            else:
                continue
            if not doc.strip():
                missing_doc.append(f"{cls.__name__}.{name}")
            elif callable(target) and not isinstance(member, property) and ("Examples:" not in doc or ">>>" not in doc):
                missing_example.append(f"{cls.__name__}.{name}")

    assert not missing_doc, f"missing docstrings: {missing_doc}"
    assert not missing_example, f"missing `Examples:` / `>>>` in docstrings: {missing_example}"

    pytest.importorskip("oxide_parse._core")
    for mod_name in modules[:-1]:
        mod = importlib.import_module(mod_name)
        res = doctest.testmod(mod, optionflags=doctest.ELLIPSIS | doctest.NORMALIZE_WHITESPACE)
        assert res.attempted > 0, f"{mod_name}: no doctests executed"
        assert res.failed == 0, f"{mod_name}: {res.failed} doctest(s) failed"


def test_books_to_scrape_complete_parser_offline(tmp_path: pathlib.Path):
    pytest.importorskip("oxide_parse._core")
    from oxide_parse import validate_ir

    bts_dir = ROOT / "docs" / "examples" / "books_to_scrape"
    schema = json.loads((bts_dir / "schema.json").read_text(encoding="utf-8"))
    assert validate_ir(schema, backend="lite") == []

    res = subprocess.run(
        [sys.executable, str(bts_dir / "parser.py"), "--offline"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert res.returncode == 0, res.stderr or res.stdout
    expected = json.loads((bts_dir / "expected.json").read_text(encoding="utf-8"))
    assert json.loads(res.stdout) == expected

    expected_downloads = {
        "parser.py",
        "schema.json",
        "expected.json",
        "category_page1.html",
        "category_page2.html",
        "book_1000.html",
        "book_999.html",
        "book_998.html",
    }
    for md_path in (
        ROOT / "docs" / "tutorial" / "05_complete_parser.md",
        ROOT / "docs" / "ru" / "tutorial" / "05_complete_parser.md",
    ):
        body = FENCE.sub("", md_path.read_text(encoding="utf-8"))
        targets = {
            (md_path.parent / target.split("#", 1)[0]).resolve()
            for target in MD_LINK.findall(body)
            if not target.startswith(("http://", "https://", "mailto:", "#"))
        }
        assert {p.name for p in targets} == expected_downloads, md_path
        assert all(p.is_file() for p in targets), md_path

    standalone = tmp_path / "standalone_bts"
    standalone.mkdir()
    for name in expected_downloads:
        shutil.copy2(bts_dir / name, standalone / name)
    isolated = subprocess.run(
        [sys.executable, "parser.py", "--offline"],
        cwd=str(standalone),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert isolated.returncode == 0, isolated.stderr or isolated.stdout
    assert json.loads(isolated.stdout) == expected


def test_recipes_catalog_completeness():
    import oxide_parse

    pkg_ver = tuple(int(p) for p in oxide_parse.__version__.split("."))
    for tut_index in (ROOT / "docs" / "tutorial" / "index.md", ROOT / "docs" / "ru" / "tutorial" / "index.md"):
        assert "oxide-parse >= 9.1.5" in tut_index.read_text(encoding="utf-8"), tut_index

    require_915 = {6, 7, 9, 12, 19, 20}
    for lang_root, engine_lbl, ver_lbl, deps_lbl in (
        (ROOT / "docs" / "recipes", "Engine", "Min version", "External deps"),
        (ROOT / "docs" / "ru" / "recipes", "Движок", "Мин. версия", "Внешние зависимости"),
    ):
        pages = sorted(p for p in lang_root.glob("*.md") if p.name != "index.md")
        combined = "\n".join(p.read_text(encoding="utf-8") for p in pages)
        index_txt = (lang_root / "index.md").read_text(encoding="utf-8")
        for idx in range(1, 21):
            exp_ver = "9.1.5" if idx in require_915 else "9.1.4"
            sec = re.search(rf"^##\s+{idx}\.\s+[^\n]+\n+\-\s+[^\n]+", combined, re.M)
            assert sec, f"{lang_root}: missing recipe ## {idx}. metadata"
            assert f"oxide-parse >= {exp_ver}" in sec.group(0), f"{lang_root}: recipe {idx} min version != {exp_ver}"
            row = re.search(rf"^\|\s*{idx}\s*\|[^\n]*\|\s*`(\d+\.\d+\.\d+)`\s*\|", index_txt, re.M)
            assert row, f"{lang_root}/index.md: missing catalog row for recipe {idx}"
            assert row.group(1) == exp_ver, f"{lang_root}/index.md: recipe {idx} version {row.group(1)} != {exp_ver}"
            assert tuple(int(p) for p in exp_ver.split(".")) <= pkg_ver
        assert combined.count(f"**{engine_lbl}:**") >= 20, f"{lang_root}: missing {engine_lbl} metadata"
        assert combined.count(f"**{ver_lbl}:**") >= 20, f"{lang_root}: missing {ver_lbl} metadata"
        assert combined.count(f"**{deps_lbl}:**") >= 20, f"{lang_root}: missing {deps_lbl} metadata"


def test_mkdocs_strict_site_build(tmp_path: pathlib.Path):
    pytest.importorskip("mkdocs")
    out_site = tmp_path / "site"
    res = subprocess.run(
        [sys.executable, "-m", "mkdocs", "build", "--strict", "-d", str(out_site)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert res.returncode == 0, res.stderr or res.stdout

    expected_downloads = (
        "parser.py",
        "schema.json",
        "expected.json",
        "category_page1.html",
        "category_page2.html",
        "book_1000.html",
        "book_999.html",
        "book_998.html",
    )
    expected_pages = [
        "index.html",
        "ru/index.html",
        "tutorial/03_book_details/index.html",
        "ru/tutorial/03_book_details/index.html",
        "tutorial/05_complete_parser/index.html",
        "ru/tutorial/05_complete_parser/index.html",
        "recipes/02_json_apis_and_xml/index.html",
        "ru/recipes/02_json_apis_and_xml/index.html",
        "reference/boundaries/index.html",
        "ru/reference/boundaries/index.html",
        "changelog/index.html",
        "ru/changelog/index.html",
        *(f"examples/books_to_scrape/{name}" for name in expected_downloads),
        *(f"ru/examples/books_to_scrape/{name}" for name in expected_downloads),
    ]
    missing = [rel for rel in expected_pages if not (out_site / rel).is_file()]
    assert not missing, f"missing built site pages/assets: {missing}"

    en_book = (out_site / "tutorial" / "03_book_details" / "index.html").read_text(encoding="utf-8")
    ru_book = (out_site / "ru" / "tutorial" / "03_book_details" / "index.html").read_text(encoding="utf-8")
    assert 'hreflang="ru"' in en_book and "ru/tutorial/03_book_details/" in en_book
    assert 'hreflang="en"' in ru_book and "tutorial/03_book_details/" in ru_book

    for rel in ("tutorial/05_complete_parser/index.html", "ru/tutorial/05_complete_parser/index.html"):
        html_page = (out_site / rel).read_text(encoding="utf-8")
        assert "download" in html_page and "parser.py" in html_page and "category_page1.html" in html_page
